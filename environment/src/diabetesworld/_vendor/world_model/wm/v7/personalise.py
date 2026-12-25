from __future__ import annotations

import math

SIGMA = 0.3
RHO = 1.0
CV_LN_MEAN, CV_LN_SD = -1.0737162093881119, 0.14941166414884643
Z_CLIP = 2.0
VERSION = "wm.v7.personalise.v1"
SUSCEPTIBILITY_ATTR = "flux_susceptibility"


def _h0_cv(history: dict) -> float | None:
    h0 = history.get("H0", history)
    e = h0.get("cgm_cv") if isinstance(h0, dict) else None
    if isinstance(e, dict):
        if e.get("availability") != "available":
            return None
        e = e.get("value")
    return float(e) if isinstance(e, (int, float)) and not isinstance(e, bool) and math.isfinite(e) and e > 0 else None


def _eps(fingerprint: str) -> float:
    from wm.env.rng import RngStreams
    return float(RngStreams(0, "trait:" + str(fingerprint)).fresh("patient", 0, 500).standard_normal())


C4_SUSC_A, C4_SUSC_B = -0.05894661849008782, 0.345240518898265
C4_TAU_SIGMA = 0.9
_TAU_MEAN1 = {0.6: -0.16326505887776896, 0.75: -0.2530300379479026, 0.9: -0.3608221033459407}
PRESETS = ("c4s", "c4", "c5")
C5_TAU_SIGMA = 0.75


def tau_scale_mean1(fingerprint: str, sigma: float) -> float:
    from scipy.stats import norm
    import numpy as np
    a = _TAU_MEAN1.get(sigma)
    if a is None:
        xs = np.linspace(-TAU_Z_CLIP, TAU_Z_CLIP, 40001)
        a = -math.log(float((np.exp(sigma * xs) * norm.pdf(xs)).sum() * (xs[1] - xs[0]) + math.exp(-sigma * TAU_Z_CLIP) * norm.cdf(-TAU_Z_CLIP) + math.exp(sigma * TAU_Z_CLIP) * norm.sf(TAU_Z_CLIP)))
    return tau_scale(fingerprint, sigma) * math.exp(a)


def personal_overrides(history: dict, fingerprint: str, rho: float | None = None, tau_sigma: float | None = None, preset: str | None = None) -> dict:
    if not isinstance(fingerprint, str) or not fingerprint:
        raise ValueError("fingerprint must be a non-empty string")
    r = RHO if rho is None else rho
    if r is None or not 0.0 <= r <= 1.0:
        raise ValueError(f"rho must be in [0,1], got {r!r}")
    cv = _h0_cv(history)
    used = r if cv is not None else 0.0
    z = 0.0 if cv is None else max(-Z_CLIP, min(Z_CLIP, (math.log(cv) - CV_LN_MEAN) / CV_LN_SD))
    if preset is not None and preset != "c5":
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset!r}; choose from {PRESETS}")
        s = math.exp(C4_SUSC_A + C4_SUSC_B * z) if cv is not None else math.exp(-0.5 * SIGMA ** 2 + SIGMA * _eps(fingerprint))
    else:
        s = math.exp(-0.5 * SIGMA ** 2 + SIGMA * (used * z + math.sqrt(1.0 - used ** 2) * _eps(fingerprint)))
    ts = TAU_SIGMA if tau_sigma is None else tau_sigma
    if preset == "c5":
        ts = C5_TAU_SIGMA
    elif preset == "c4s":
        ts = None
    elif preset == "c4" and tau_sigma is None:
        ts = C4_TAU_SIGMA
    attrs = {SUSCEPTIBILITY_ATTR: s}
    if ts:
        attrs[TAU_ATTR] = tau_scale_mean1(fingerprint, ts) if preset == "c4" else tau_scale(fingerprint, ts)
    return {"patient_attributes": attrs,
            "provenance": {"version": VERSION, "control": "flux_susceptibility", "rho_requested": r, "rho_used": used,
                           "anchor": "H0.cgm_cv" if cv is not None else None, "anchor_value": cv, "z": z, "value": s,
                           "bounds": [math.exp(-0.5 * SIGMA ** 2 - 2 * SIGMA), math.exp(-0.5 * SIGMA ** 2 + 2 * SIGMA)],
                           "rng": "RngStreams(0,'trait:'+fingerprint).patient/0/500",
                           "preset": preset, "tau_sigma": ts or None, "tau_scale": attrs.get(TAU_ATTR), "tau_basis": "PRIOR (fingerprint-keyed physiology stream; not fitted, not measured)" if ts else None,
                           "claim": "variability scale linked to the patient's own historical CV; not a measured or identified physiological trait; "
                                    "individual response-shape fidelity unverified"}}


def runtime_overrides(pt: dict, rho: float | None = None):
    o = personal_overrides(pt["seed"], "t0q:" + pt["name"], rho)
    return None, o["patient_attributes"]


TAU_SIGMA = None
TAU_ATTR = "flux_tau_scale"
TAU_Z_CLIP = 2.0


def tau_scale(fingerprint: str, sigma: float) -> float:
    from wm.env.rng import RngStreams
    z = float(RngStreams(0, "phys:" + str(fingerprint)).fresh("physiology", 0, 502).standard_normal())
    return math.exp(sigma * max(-TAU_Z_CLIP, min(TAU_Z_CLIP, z)))


def build_env(overrides: dict | None = None, *, nonlinear: bool = True, dose_range=None, wrapper: dict | None = None, **kw):
    from wm.candidate_b.drive import FLUX_V6_ARTIFACT, CounterRegulation, FluxDisturbance
    from wm.candidate_b.meal import AbsorptionRateRevision, MealAbsorptionScale
    from wm.candidate_b.unified import _instantiate, discover

    base = FluxDisturbance
    if wrapper is not None:
        from wm.v7.dynamics import V7FluxDisturbance, _validate
        if _validate(dict(wrapper))["meal_jitter_sd_min"] > 0.0:
            raise ValueError("meal jitter is not supported in the personalised composition")
        base = V7FluxDisturbance

    class PersonalFluxDisturbance(base):
        def _drive_base(self, env, state, t, tau, day, idx):
            k = env._patient_attributes.get(TAU_ATTR)
            if k is None:
                return super()._drive_base(env, state, t, tau, day, idx)
            k = float(k)
            if not math.isfinite(k) or not (math.exp(-2.5) <= k <= math.exp(2.5)):
                raise ValueError(f"{TAU_ATTR}={k!r} outside the bounded range")
            orig = self._p
            self._p = {**orig, "flux": {**orig["flux"], "tau_min": orig["flux"]["tau_min"] * k}}
            try:
                return super()._drive_base(env, state, t, tau, day, idx)
            finally:
                self._p = orig

    ov = dict(overrides or {})
    meal_ov = {k: ov.pop(k) for k in list(ov) if k == "stomach_rate_scale"}
    abs_ov = {k: ov.pop(k) for k in list(ov) if k == "kabs_scale"}
    comps = discover() + [MealAbsorptionScale(FLUX_V6_ARTIFACT, overrides=meal_ov),
                          AbsorptionRateRevision(FLUX_V6_ARTIFACT, overrides=abs_ov),
                          (PersonalFluxDisturbance(FLUX_V6_ARTIFACT, overrides=ov, nonlinear=nonlinear) if wrapper is None else
                           PersonalFluxDisturbance(FLUX_V6_ARTIFACT, overrides=ov, nonlinear=nonlinear, wrapper=wrapper)),
                          CounterRegulation(FLUX_V6_ARTIFACT, nonlinear=nonlinear,
                                            overrides={k: ov[k] for k in ("gain", "threshold_mgdl") if k in ov})]
    return _instantiate(True, comps, dose_range, {"engine": "real", **kw})
