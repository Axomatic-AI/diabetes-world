from __future__ import annotations
import math

from wm.candidate_b.drive import FLUX_V6_ARTIFACT, CounterRegulation, FluxDisturbance

DEFAULT_WRAPPER = {"offset_mgdl": 0.0, "recovery_factor": 1.0, "meal_jitter_sd_min": 0.0,
                   "window_start_min": 720, "window_end_min": 1440, "edge_min": 120}
_WRAPPER_KEYS = frozenset(DEFAULT_WRAPPER)


def _validate(w: dict) -> dict:
    bad = set(w) - _WRAPPER_KEYS
    if bad:
        raise ValueError(f"unknown dynamics wrapper keys {sorted(bad)}")
    out = {**DEFAULT_WRAPPER, **w}
    for k, v in out.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"dynamics wrapper {k}={v!r} is not a finite number")
    if not 0.0 <= out["offset_mgdl"] <= 15.0:
        raise ValueError("offset_mgdl must be in [0, 15] mg/dL")
    if not 1.0 <= out["recovery_factor"] <= 1.25:
        raise ValueError("recovery_factor must be in [1.0, 1.25]")
    if not 0.0 <= out["meal_jitter_sd_min"] <= 90.0:
        raise ValueError("meal_jitter_sd_min must be in [0, 90] minutes")
    if not (0 <= out["window_start_min"] < out["window_end_min"] <= 1440) or out["edge_min"] < 0:
        raise ValueError("invalid offset window")
    return out


def window_weight(tod_min: float, w: dict) -> float:
    a, b, e = w["window_start_min"], w["window_end_min"], w["edge_min"]
    if tod_min < a - 0.0 or tod_min >= b:
        return 0.0
    if e <= 0:
        return 1.0
    up = min(1.0, (tod_min - a) / e)
    dn = min(1.0, (b - tod_min) / e) if b < 1440 else 1.0
    s = min(up, dn)
    return 0.5 - 0.5 * math.cos(math.pi * s)


class V7FluxDisturbance(FluxDisturbance):
    def __init__(self, artifact=None, *, overrides: dict | None = None, nonlinear: bool = False,
                 wrapper: dict | None = None):
        super().__init__(artifact, overrides=overrides, nonlinear=nonlinear)
        self.wrapper = _validate(dict(wrapper or {}))

    def identity(self) -> dict:
        d = super().identity()
        d["v7_wrapper"] = dict(self.wrapper)
        return d

    def describe(self) -> dict:
        d = super().describe()
        d["v7_wrapper"] = dict(self.wrapper)
        return d

    def drive_interval(self, env, state, t, tau, day, idx) -> dict:
        out = super().drive_interval(env, state, t, tau, day, idx)
        w = self.wrapper
        if (w["offset_mgdl"] == 0.0 and w["recovery_factor"] == 1.0) or t < 0:
            return out
        add = 0.0
        p0 = env._params0
        if w["offset_mgdl"]:
            add += w["offset_mgdl"] * p0.SG * window_weight(tau % 1440, w)
        if w["recovery_factor"] > 1.0:
            r = 1.0 - 1.0 / w["recovery_factor"]
            st = env._state
            add += r * (p0.SG + st.X) * max(st.G - p0.Gb, 0.0)
        out = dict(out)
        out["glucose_disturbance"] = out.get("glucose_disturbance", 0.0) + add
        return out


def build_env(overrides: dict | None = None, wrapper: dict | None = None, *, t0q: bool = True,
              nonlinear: bool = True, dose_range: str | None = None, **kw):
    from wm.candidate_b.meal import AbsorptionRateRevision, MealAbsorptionScale
    from wm.candidate_b.unified import _instantiate, discover
    ov = dict(overrides or {})
    meal_ov = {k: ov.pop(k) for k in list(ov) if k == "stomach_rate_scale"}
    abs_ov = {k: ov.pop(k) for k in list(ov) if k == "kabs_scale"}
    comps = discover() + [MealAbsorptionScale(FLUX_V6_ARTIFACT, overrides=meal_ov),
                          AbsorptionRateRevision(FLUX_V6_ARTIFACT, overrides=abs_ov),
                          V7FluxDisturbance(FLUX_V6_ARTIFACT, overrides=ov, nonlinear=nonlinear, wrapper=wrapper),
                          CounterRegulation(FLUX_V6_ARTIFACT, nonlinear=nonlinear,
                                            overrides={k: ov[k] for k in ("gain", "threshold_mgdl") if k in ov})]
    wv = _validate(dict(wrapper or {}))
    if wv["meal_jitter_sd_min"] > 0.0:
        if not t0q or dose_range is not None:
            raise ValueError("meal_jitter_sd_min is supported for t0q=True and the default dose range only")
        return jittered_t0q_class(wv["meal_jitter_sd_min"])(components=comps, **kw)
    return _instantiate(t0q, comps, dose_range, kw)


_JITTER_CLASSES: dict = {}


def jittered_t0q_class(sd_min: float):
    key = float(sd_min)
    if key not in _JITTER_CLASSES:
        from wm.candidate_b.unified import UnifiedT0QEnv

        class V7JitteredT0QEnv(UnifiedT0QEnv):
            _V7_MEAL_JITTER_SD_MIN = key

            def _day_events(self, day):
                k = ("events_v7j", day)
                v = self._day_cache.get(k)
                if v is not None:
                    return v
                meals, acts = super()._day_events(day)
                new = {}
                for j, (tt, (cho, ann)) in enumerate(sorted(meals.items())):
                    z = float(self.rng.fresh("meals", day, 100 + j).standard_normal())
                    tod = tt - day * 1440
                    tod = int(min(1435, max(0, round((tod + self._V7_MEAL_JITTER_SD_MIN * z) / 5.0) * 5)))
                    c0, a0 = new.get(day * 1440 + tod, (0.0, 0.0))
                    new[day * 1440 + tod] = (c0 + cho, a0 + ann)
                v = (new, acts)
                self._day_cache[k] = v
                return v
        _JITTER_CLASSES[key] = V7JitteredT0QEnv
    return _JITTER_CLASSES[key]


_VARIANTS = {
    "V7D": {"offset_mgdl": 10.0, "recovery_factor": 1.15},
    "L1": {"offset_mgdl": 10.0, "recovery_factor": 1.05},
    "D3": {"offset_mgdl": 10.0, "recovery_factor": 1.15},
}


def v7_dynamics_overrides(variant: str = "V7D", *, preset: str | None = None) -> dict:
    if preset is not None:
        variant = preset.upper()
    if variant not in _VARIANTS:
        raise KeyError(f"unknown dynamics variant {variant!r}; known {sorted(_VARIANTS)}")
    return {"overrides": {}, "wrapper": _validate(dict(_VARIANTS[variant])),
            "provenance": {"lane": "V7-D", "variant": variant, "status": "DEVELOPMENT_ONLY_NOT_ACCEPTED",
                           "verdict": "RETAIN_V6_NONLINEAR", "evidence": "reports/D_DYNAMICS.csv, lanes/D_REPORT.md",
                           "base": "experimental_b_v6(t0q=True, nonlinear=True)",
                           "mechanism": "deterministic afternoon/evening flux offset + above-baseline recovery slowing; no new RNG"}}
