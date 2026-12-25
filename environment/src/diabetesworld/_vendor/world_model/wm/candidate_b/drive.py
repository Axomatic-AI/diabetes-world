from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

_REL = Path(__file__).resolve().parents[2]
if str(_REL) not in sys.path:
    sys.path.insert(0, str(_REL))

from wm.candidate_b.unified import ARTIFACTS, Component
from wm.env.rng import STREAMS, RngStreams

FLUX_VERSION = "wm.candidate_b.flux.v2"
FLUX_VERSION_V3 = "wm.candidate_b.flux.v3"
FLUX_VERSION_V4 = "wm.candidate_b.flux.v4"
FLUX_VERSION_V5 = "wm.candidate_b.flux.v5"
FLUX_VERSION_V6 = "wm.candidate_b.flux.v6"
FLUX_VERSIONS_ACCEPTED = ("wm.candidate_b.flux.v1", FLUX_VERSION, FLUX_VERSION_V3, FLUX_VERSION_V4, FLUX_VERSION_V5,
                          FLUX_VERSION_V6)
_SLOW_VERSIONS = (FLUX_VERSION_V4, FLUX_VERSION_V5, FLUX_VERSION_V6)
FLUX_V3_ARTIFACT = Path(__file__).resolve().parent / "flux" / "FLUX_PARAMS_v3_nonlinear.json"
FLUX_EVENT_BASE = 500
FLUX_V4_ARTIFACT = Path(__file__).resolve().parent / "flux" / "FLUX_PARAMS_v4_daily.json"
FLUX_V5_ARTIFACT = Path(__file__).resolve().parent / "flux" / "FLUX_PARAMS_v5_combined.json"
FLUX_V6_ARTIFACT = Path(__file__).resolve().parent / "flux" / "FLUX_PARAMS_v6_integrated.json"
SLOW_EVENT_BASE = 1000
SLOW_INIT_EVENT = 999
SUSCEPTIBILITY_ATTR = "flux_susceptibility"
PATIENT_LABEL_ATTR = "flux_patient_label"
SCENARIO_WINDOWS_ATTR = "scenario_disturbance_windows"
SCENARIO_SUSC_MULT_ATTR = "scenario_susceptibility_multiplier"
SCENARIO_WINDOW_MAX_ABS_MGDL_MIN = 2.0


class ScenarioWindowError(RuntimeError):
    pass


def validate_scenario_windows(ws) -> list:
    out = []
    if not isinstance(ws, (list, tuple)):
        raise ScenarioWindowError(f"{SCENARIO_WINDOWS_ATTR} must be a list")
    for w in ws:
        if not isinstance(w, dict) or not {"start_min", "duration_min", "amplitude_mgdl_min"} <= set(w):
            raise ScenarioWindowError(f"invalid scenario window {w!r}")
        st, du, am = float(w["start_min"]), float(w["duration_min"]), float(w["amplitude_mgdl_min"])
        rp = float(w.get("ramp_min", 120.0))
        if not all(math.isfinite(x) for x in (st, du, am, rp)) or st < 0 or du <= 0 or rp < 0 or 2 * rp > du:
            raise ScenarioWindowError(f"invalid scenario window {w!r}")
        if abs(am) > SCENARIO_WINDOW_MAX_ABS_MGDL_MIN:
            raise ScenarioWindowError(f"scenario window amplitude {am} exceeds the bound {SCENARIO_WINDOW_MAX_ABS_MGDL_MIN} mg/dL/min")
        out.append((st, du, am, rp))
    return out


def scenario_window_flux(windows, t) -> float:
    v = 0.0
    for st, du, am, rp in windows:
        if st <= t < st + du:
            r = 1.0 if rp == 0 else min(1.0, (t - st + 5.0) / rp, (st + du - t) / rp)
            v += am * max(0.0, r)
    return v


class _FluxArtifactComponent(Component):
    hook = "drive_interval"
    artifact_key = "flux"

    def __init__(self, artifact: Path | None = None, *, overrides: dict | None = None, nonlinear: bool = False):
        super().__init__(artifact)
        self._use_nl_v4 = bool(nonlinear)
        if not self.available():
            raise FileNotFoundError(f"{self.name}: artifact {self._artifact} is missing; refusing to "
                                    "fall back to Candidate A")
        d = self.load()
        if d.get("version") not in FLUX_VERSIONS_ACCEPTED:
            raise ValueError(f"{self.name}: artifact version {d.get('version')!r} not in "
                             f"{FLUX_VERSIONS_ACCEPTED!r}")
        required = ("status", "provenance", "flux", "counter_regulation") + (
            ("susceptibility",) if d["version"] in (FLUX_VERSION, FLUX_VERSION_V3, FLUX_VERSION_V4, FLUX_VERSION_V5, FLUX_VERSION_V6) else ()) + (
            ("slow", "known_limitations") if d["version"] in _SLOW_VERSIONS else ()) + (
            ("meal_absorption",) if d["version"] == FLUX_VERSION_V5 else ()) + (
            ("meal_absorption", "absorption_revision") if d["version"] == FLUX_VERSION_V6 else ())
        if d["version"] in (FLUX_VERSION_V3, FLUX_VERSION_V4, FLUX_VERSION_V5, FLUX_VERSION_V6) and "nonlinear" not in d:
            raise ValueError(f"{self.name}: {d['version']} artifact lacks 'nonlinear'")
        for k in required:
            if k not in d:
                raise ValueError(f"{self.name}: artifact lacks {k!r}")
        self.overrides = dict(overrides or {})
        self._p = self._validated()

    def _section(self, sec):
        d = dict(self.load()[sec])
        d.update({k: v for k, v in self.overrides.items() if k in d})
        return d

    def _validated(self) -> dict:
        f, c = self._section("flux"), self._section("counter_regulation")
        for k, v in (("sd_mgdl_min", f["sd_mgdl_min"]), ("tau_min", f["tau_min"]), ("gain", c["gain"]),
                     ("threshold_mgdl", c["threshold_mgdl"]), ("ref_gb_mgdl", f["ref_gb_mgdl"])):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                raise ValueError(f"{self.name}: invalid {k}={v!r}")
        if f["tau_min"] <= 0 or f["ref_gb_mgdl"] <= 0:
            raise ValueError(f"{self.name}: tau_min and ref_gb_mgdl must be > 0")
        for sec, name in ((f, "flux"), (c, "counter_regulation")):
            if not isinstance(sec.get("apply_in_warmup", True), bool):
                raise ValueError(f"{self.name}: {name}.apply_in_warmup must be a bool")
        if f["scaling"] not in ("absolute", "relative", "headroom"):
            raise ValueError(f"{self.name}: scaling must be 'absolute', 'relative' or 'headroom'")
        if f["scaling"] == "headroom":
            for k in ("floor_mgdl", "ref_headroom_mgdl", "min_headroom_mgdl"):
                v = f.get(k)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    raise ValueError(f"{self.name}: invalid {k}={v!r}")
            if f["ref_headroom_mgdl"] <= 0:
                raise ValueError(f"{self.name}: ref_headroom_mgdl must be > 0")
        nl = None
        if self.load()["version"] == FLUX_VERSION_V3 or (
                self.load()["version"] in _SLOW_VERSIONS and self._use_nl_v4):
            nl = dict(self.load()["nonlinear"])
            if nl.get("form") != "quadratic":
                raise ValueError(f"{self.name}: unknown nonlinear form {nl.get('form')!r}")
            for k in ("k2_mgdl_min_per_mgdl2", "threshold_mgdl"):
                v = nl.get(k)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    raise ValueError(f"{self.name}: invalid nonlinear.{k}={v!r}")
            if not isinstance(nl.get("apply_in_warmup", True), bool):
                raise ValueError(f"{self.name}: nonlinear.apply_in_warmup must be a bool")
        sus = None
        if "susceptibility" in self.load():
            sus = dict(self.load()["susceptibility"])
            if "susceptibility_spread" in self.overrides:
                sus["spread"] = self.overrides["susceptibility_spread"]
            if sus.get("distribution") != "lognormal_mean1":
                raise ValueError(f"{self.name}: unknown susceptibility distribution {sus.get('distribution')!r}")
            sp = sus.get("spread")
            if isinstance(sp, bool) or not isinstance(sp, (int, float)) or not math.isfinite(sp) or sp < 0:
                raise ValueError(f"{self.name}: invalid susceptibility spread={sp!r}")
            if sus.get("rng_stream") not in STREAMS:
                raise ValueError(f"{self.name}: susceptibility rng_stream {sus.get('rng_stream')!r} is not a "
                                 f"registered stream {STREAMS}")
            for k in ("rng_day", "rng_event_index", "rng_run_seed"):
                if isinstance(sus.get(k), bool) or not isinstance(sus.get(k), int):
                    raise ValueError(f"{self.name}: susceptibility {k} must be an int")
            if not isinstance(sus.get("rng_patient_key_prefix"), str) or "|" in sus["rng_patient_key_prefix"]:
                raise ValueError(f"{self.name}: invalid susceptibility rng_patient_key_prefix")
        slow = None
        if self.load()["version"] in _SLOW_VERSIONS:
            slow = dict(self.load()["slow"])
            for k in ("sd_mgdl_min", "tau_min", "negative_gain"):
                if "slow_" + k in self.overrides:
                    slow[k] = self.overrides["slow_" + k]
            for k in ("sd_mgdl_min", "tau_min"):
                v = slow.get(k)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    raise ValueError(f"{self.name}: invalid slow.{k}={v!r}")
            if slow["tau_min"] <= 0:
                raise ValueError(f"{self.name}: slow.tau_min must be > 0")
            if self.load()["version"] in (FLUX_VERSION_V5, FLUX_VERSION_V6) or "negative_gain" in slow:
                ng = slow.get("negative_gain")
                if isinstance(ng, bool) or not isinstance(ng, (int, float)) or not (0.0 <= ng <= 1.0):
                    raise ValueError(f"{self.name}: slow.negative_gain must be a number in [0, 1], got {ng!r}")
            if not isinstance(slow.get("apply_in_warmup", True), bool):
                raise ValueError(f"{self.name}: slow.apply_in_warmup must be a bool")
            if self.load()["flux"]["scaling"] != "headroom" and "scaling" in slow:
                raise ValueError(f"{self.name}: slow component shares the flux scaling; slow.scaling not allowed")
        return {"flux": f, "cr": c, "susc": sus, "nl": nl, "slow": slow}

    def identity(self) -> dict:
        return {"digest": self.digest(), "overrides": self.overrides}

    def describe(self) -> dict:
        d = super().describe()
        d["provenance"] = self.load().get("provenance")
        d["overrides"] = self.overrides
        d["version"] = self.load()["version"]
        if self._p["susc"] is not None:
            d["susceptibility_distribution"] = dict(self._p["susc"])
        return d

    def init_state(self) -> dict:
        return {}


class FluxDisturbance(_FluxArtifactComponent):
    name = "glucose_flux_disturbance"

    def enabled_by_default(self) -> bool:
        return False

    def init_state(self) -> dict:
        if self._p["slow"] is not None:
            return {"gd": 0.0, "gs": None, "susc": None}
        return {"gd": 0.0, "susc": None}

    def _patient_label(self, env) -> str:
        attrs = env._patient_attributes
        if attrs.get(PATIENT_LABEL_ATTR) is not None:
            return str(attrs[PATIENT_LABEL_ATTR])
        pid = str(getattr(env, "_patient_id", "sim"))
        if pid != "sim":
            return pid
        th = {k: float(v) for k, v in sorted(env._patient.theta.items())}
        return "theta:" + hashlib.sha256(json.dumps(th, sort_keys=True).encode()).hexdigest()[:16]

    def susceptibility(self, env) -> float:
        if SUSCEPTIBILITY_ATTR in env._patient_attributes:
            susc = float(env._patient_attributes[SUSCEPTIBILITY_ATTR])
        elif self._p["susc"] is not None:
            s = self._p["susc"]
            sp = float(s["spread"])
            if sp <= 0:
                susc = 1.0
            else:
                rs = RngStreams(int(s["rng_run_seed"]), s["rng_patient_key_prefix"] + self._patient_label(env))
                z = float(rs.fresh(s["rng_stream"], int(s["rng_day"]), int(s["rng_event_index"])).standard_normal())
                susc = math.exp(sp * z - 0.5 * sp * sp)
        else:
            susc = 1.0
        if SCENARIO_SUSC_MULT_ATTR in env._patient_attributes:
            susc *= float(env._patient_attributes[SCENARIO_SUSC_MULT_ATTR])
        if not math.isfinite(susc) or susc < 0:
            raise ValueError(f"invalid {SUSCEPTIBILITY_ATTR}={susc!r}")
        return susc

    def drive_interval(self, env, state, t, tau, day, idx) -> dict:
        out = self._drive_base(env, state, t, tau, day, idx)
        ws = env._patient_attributes.get(SCENARIO_WINDOWS_ATTR)
        if not ws or t < 0:
            return out
        extra = scenario_window_flux(validate_scenario_windows(ws), t)
        return {**out, "glucose_disturbance": out["glucose_disturbance"] + extra} if extra else out

    def _drive_base(self, env, state, t, tau, day, idx) -> dict:
        f = self._p["flux"]
        if state.get("susc") is None:
            state["susc"] = self.susceptibility(env)
        susc = state["susc"]
        gb = float(env._patient.theta["Gb"])
        if f["scaling"] == "headroom":
            sd = f["sd_mgdl_min"] * (max(gb - f["floor_mgdl"], f["min_headroom_mgdl"])
                                      / f["ref_headroom_mgdl"]) * susc
        else:
            sd = f["sd_mgdl_min"] * susc
            if f["scaling"] == "relative":
                sd *= gb / f["ref_gb_mgdl"]
        g = env.rng.fresh("physiology", day, FLUX_EVENT_BASE + idx)
        rho = math.exp(-env_dt() / f["tau_min"])
        state["gd"] = rho * state["gd"] + math.sqrt(1.0 - rho * rho) * sd * float(g.standard_normal())
        sl = self._p["slow"]
        if sl is None:
            if t < 0 and not f.get("apply_in_warmup", True):
                return {"glucose_disturbance": 0.0}
            return {"glucose_disturbance": state["gd"]}
        if f["scaling"] == "headroom":
            sd_s = sl["sd_mgdl_min"] * (max(gb - f["floor_mgdl"], f["min_headroom_mgdl"])
                                         / f["ref_headroom_mgdl"]) * susc
        else:
            sd_s = sl["sd_mgdl_min"] * susc
            if f["scaling"] == "relative":
                sd_s *= gb / f["ref_gb_mgdl"]
        if state.get("gs") is None:
            state["gs"] = sd_s * float(env.rng.fresh("physiology", 0, SLOW_INIT_EVENT).standard_normal())
        rho_s = math.exp(-env_dt() / sl["tau_min"])
        zs = float(env.rng.fresh("physiology", day, SLOW_EVENT_BASE + idx).standard_normal())
        state["gs"] = rho_s * state["gs"] + math.sqrt(1.0 - rho_s * rho_s) * sd_s * zs
        fast = 0.0 if (t < 0 and not f.get("apply_in_warmup", True)) else state["gd"]
        gs = state["gs"]
        ng = sl.get("negative_gain", 1.0)
        if ng != 1.0:
            gs = (gs if gs > 0.0 else ng * gs) - sd_s * (1.0 - ng) / math.sqrt(2.0 * math.pi)
        slow_applied = 0.0 if (t < 0 and not sl.get("apply_in_warmup", True)) else gs
        return {"glucose_disturbance": fast + slow_applied}


class CounterRegulation(_FluxArtifactComponent):
    name = "counter_regulation"

    def drive_interval(self, env, state, t, tau, day, idx) -> dict:
        c, nl = self._p["cr"], self._p["nl"]
        out = {}
        if not (t < 0 and not c.get("apply_in_warmup", True)):
            out["counter_regulation"] = (float(c["gain"]), float(c["threshold_mgdl"]))
        if nl is not None and not (t < 0 and not nl.get("apply_in_warmup", True)):
            out["nonlinear_counter_regulation"] = (float(nl["k2_mgdl_min_per_mgdl2"]), float(nl["threshold_mgdl"]))
        return out


def env_dt() -> int:
    from wm.env.env import DT_MIN
    return DT_MIN
