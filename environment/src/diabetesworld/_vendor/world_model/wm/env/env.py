from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
import math
import os
import warnings
import zlib
from dataclasses import fields

import numpy as np

from . import _stub_physio
from .controller import BackgroundController, BOLUS_STEP_U
from .patient import PatientSpec, build_patient, make_params
from .profiles import (Action, N_ACTIONS, PROFILE_CATALOGUE_VERSION, Profile, apply_action,
                       resolve)
from .reward import REWARD_VERSION, private_components, reward_components
from .rng import RngStreams
from .sensor import CGMSensor, SENSOR_SESSION_DAY, SensorParams, TICKS_PER_DAY

try:
    import gymnasium as _gym
    GYM_AVAILABLE = True
except ImportError:
    _gym = None
    GYM_AVAILABLE = False

ENV_VERSION = "wm.env.v1"
N_DECISIONS = 28
DT_MIN = 5
INTERVALS_PER_BLOCK = 144
BLOCK_MIN = DT_MIN * INTERVALS_PER_BLOCK
EPISODE_INTERVALS = N_DECISIONS * INTERVALS_PER_BLOCK
DEFAULT_WARMUP_H = 24.0
_INERT_DRIVE = (0.0, (0.0, 70.0))
OU_SD, OU_TAU_MIN = 0.10, 1440.0

OBS_KEYS = ("cgm_last", "cgm_block_series", "trend_qualified", "last_block_summary", "regimen",
            "visible_history", "clock", "support_flags")

_MEALS = (("breakfast", 7.5, 0.5, 45.0, 12.0, 1.0), ("lunch", 12.5, 0.7, 60.0, 15.0, 1.0),
          ("dinner", 19.0, 0.7, 70.0, 18.0, 1.0), ("snack", 16.0, 1.0, 20.0, 8.0, 0.5))
_ACT_P = 0.4


class Engine:
    def __init__(self, module, name, fallback_reason=None):
        self.m, self.name, self.fallback_reason = module, name, fallback_reason
        self.PhysioParams, self.PhysioState = module.PhysioParams, module.PhysioState
        self.step_interval = module.step_interval
        self.population_defaults = getattr(module, "population_defaults", None)
        self.is_stub = module is _stub_physio

    def init_state(self, params, g0, t_min=0):
        return self.m.initial_steady_state(params, g0, t_min)


def load_engine(prefer: str = "auto") -> Engine:
    reason = None
    if prefer in ("auto", "real"):
        pkg = (__package__ or "wm.env").rsplit(".", 1)[0]
        try:
            mod = importlib.import_module(f"{pkg}.physiology")
            missing = [n for n in ("PhysioParams", "PhysioState", "step_interval",
                                   "initial_steady_state") if not hasattr(mod, n)]
            if missing:
                raise ImportError(f"{pkg}.physiology lacks {missing}")
            return Engine(mod, f"REAL:{pkg}.physiology")
        except Exception as e:
            if prefer == "real":
                raise
            reason = f"{type(e).__name__}: {e}"
            warnings.warn(f"real physiology unavailable ({reason}); using BOOTSTRAP_STUB, "
                          "NOT A PHYSIOLOGICAL MODEL", RuntimeWarning, stacklevel=2)
    return Engine(_stub_physio, _stub_physio.ENGINE_NAME, reason)


class DiscreteSpace:
    def __init__(self, n):
        self.n = int(n)

    def contains(self, a):
        return isinstance(a, (int, np.integer)) and not isinstance(a, bool) and 0 <= int(a) < self.n

    def sample(self, gen):
        return int(gen.integers(0, self.n))

    def __repr__(self):
        return f"Discrete({self.n})"


class _Truncation(Exception):
    pass


EVALUATOR_ENV_VAR = "WM_EVALUATOR"


class EvaluatorAccessDenied(PermissionError):
    pass


def _jsonable(x):
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, np.generic):
        return x.item()
    return x


def _tuplify(x):
    return tuple(_tuplify(v) for v in x) if isinstance(x, list) else x


def _block_summary(series, n_expected=INTERVALS_PER_BLOCK):
    v = [x for x in series if x is not None]
    n = len(v)
    if not n:
        return {"mean": None, "min": None, "max": None, "tir": None, "tbr": None, "tar": None,
                "n_obs": 0, "coverage_frac": 0.0}
    a = np.asarray(v, float)
    return {"mean": float(a.mean()), "min": float(a.min()), "max": float(a.max()),
            "tir": float(np.mean((a >= 70) & (a <= 180))), "tbr": float(np.mean(a < 70)),
            "tar": float(np.mean(a > 180)), "n_obs": n, "coverage_frac": n / n_expected}


def _trend(series):
    pts = [(i, x) for i, x in enumerate(series[-7:]) if x is not None]
    if len(pts) < 4:
        return {"label": "unknown", "confidence": 0.0}
    t = np.array([p[0] for p in pts], float) * DT_MIN
    g = np.array([p[1] for p in pts], float)
    slope, icpt = np.polyfit(t, g, 1)
    ss = float(np.sum((g - g.mean()) ** 2))
    r2 = 0.0 if ss <= 0 else max(0.0, 1.0 - float(np.sum((g - (slope * t + icpt)) ** 2)) / ss)
    lab = ("rapidly_falling" if slope < -2 else "falling" if slope < -1 else
           "flat" if slope <= 1 else "rising" if slope <= 2 else "rapidly_rising")
    return {"label": lab, "confidence": float(r2 * len(pts) / 7.0), "slope_mgdl_per_min": float(slope)}


BASE_CHECKPOINT_KEYS = frozenset({
    "block", "blocks", "engine", "events", "history", "initial_obs", "last_series", "last_source",
    "last_summary", "log", "log_G0", "n_sub", "ou_s", "patient", "patient_id", "profile", "rng",
    "run_seed", "scenario", "sensor", "sensor_params", "start_min", "state", "t", "terminated",
    "truncated", "truncation", "v", "warm_min",
})


class T1DWorldEnv:
    metadata = {"render_modes": []}
    N_DECISIONS, INTERVALS_PER_BLOCK, BLOCK_MIN = N_DECISIONS, INTERVALS_PER_BLOCK, BLOCK_MIN
    EPISODE_INTERVALS = EPISODE_INTERVALS

    def __init__(self, *, engine="auto", sensor_params=None, start_hour: float = 0.0,
                 warmup_hours: float = DEFAULT_WARMUP_H, n_substeps: int = 5,
                 evaluator_mode: bool = False):
        if not isinstance(evaluator_mode, bool):
            raise TypeError("evaluator_mode must be a bool (explicit opt-in, never a truthy string)")
        self._evaluator_mode = evaluator_mode
        self.engine = engine if isinstance(engine, Engine) else load_engine(engine)
        sp = sensor_params or SensorParams()
        self.sensor_params = SensorParams.from_dict(sp) if isinstance(sp, dict) else sp
        self._start_min = int(round(start_hour * 60))
        self._warm_min = int(round(warmup_hours * 60))
        if self._start_min % DT_MIN or self._warm_min % DT_MIN:
            raise ValueError("start_hour and warmup_hours must be multiples of 5 minutes")
        self._n_sub = int(n_substeps)
        self.action_space = DiscreteSpace(N_ACTIONS)
        self._started = False

    KNOWN_RESET_OPTIONS = frozenset({"scenario", "patient_id", "world_seed"})

    def reset(self, seed=None, options: dict | None = None):
        if seed is None or isinstance(seed, bool) or not isinstance(seed, (int, np.integer)):
            raise ValueError("reset(seed:int) requires an integer seed")
        options = dict(options or {})
        unknown = sorted(set(options) - self.KNOWN_RESET_OPTIONS)
        if unknown:
            raise ValueError(
                f"unknown reset option(s) {unknown}; known options are "
                f"{sorted(self.KNOWN_RESET_OPTIONS)}. An unrecognised option would be ignored in "
                "silence and the episode would run with defaults.")
        self._opts_scenario = _jsonable(options.get("scenario")) or {}
        self._run_seed = int(seed)
        self._patient_id = str(options.get("patient_id") or "sim")
        self.rng = RngStreams(self._run_seed, self._patient_id)
        self._patient = build_patient(self.engine, self.rng, options.get("world_seed"))
        self._setup_world()
        self._profile = Profile()
        self._t = 0
        self._block = 0
        self._terminated = self._truncated = False
        self._truncation = None
        self._log = {k: [] for k in ("G", "IG", "X", "Ip", "Qgut", "si_mult", "cgm", "basal_U",
                                     "bolus_U", "cho_g", "announced_g")}
        self._events, self._blocks, self._history = [], [], []
        reg0 = resolve(self._profile, self._patient.base_basal_U_h, self._patient.base_icr_g_per_U)
        warm_series = []
        try:
            for t in range(-self._warm_min, 0, DT_MIN):
                warm_series.append(self._interval(t, reg0, log=False))
        except _Truncation as e:
            raise RuntimeError(f"warm-up failed numerically: {e}") from e
        self._log_G0 = float(self._state.G)
        self._last_series = warm_series[-INTERVALS_PER_BLOCK:]
        self._last_source = "warmup"
        self._last_summary = _block_summary(self._last_series)
        self._started = True
        obs = self._observation()
        self._initial_obs = json.loads(json.dumps(_jsonable(obs)))
        info = {"physiology_engine": self.engine.name,
                "engine_fallback_reason": self.engine.fallback_reason,
                "profile_catalogue_version": PROFILE_CATALOGUE_VERSION,
                "reward_version": REWARD_VERSION, "env_version": ENV_VERSION,
                "n_decisions": N_DECISIONS, "intervals_per_block": INTERVALS_PER_BLOCK,
                "initial_observation_recorded_separately": True,
                "unsupported_reason": list(self._patient.unsupported),
                "clock": obs["clock"]}
        return obs, info

    def _setup_world(self):
        self._params0 = make_params(self.engine, self._patient.theta)
        self._ctl = BackgroundController(BOLUS_STEP_U)
        self._sensor = CGMSensor(self.sensor_params)
        sg = self.rng.fresh("sensor", SENSOR_SESSION_DAY, 0)
        self._sensor.start_session(float(sg.standard_normal()), float(sg.standard_normal()))
        pg = self.rng.fresh("physiology", SENSOR_SESSION_DAY, 0)
        self._ou_s = OU_SD * float(pg.standard_normal())
        self._state = self.engine.init_state(self._params0, float(self._patient.theta["Gb"]), 0)
        self._day_cache = {}
        self._scenario_meals = None
        meals = self._opts_scenario.get("meals")
        if meals is not None:
            m = {}
            for ev in meals:
                t = int(ev["t_min"])
                if t < 0 or t % DT_MIN:
                    raise ValueError("scenario meal t_min must be a non-negative multiple of 5")
                c = float(ev["cho_g"])
                a = float(ev.get("announced_g", c))
                c0, a0 = m.get(self._start_min + t, (0.0, 0.0))
                m[self._start_min + t] = (c0 + c, a0 + a)
            self._scenario_meals = m

    def _day_arrays(self, stream, day):
        k = (stream, day)
        v = self._day_cache.get(k)
        if v is None:
            g = self.rng.fresh(stream, day, 0)
            if stream == "sensor":
                v = (g.standard_normal(TICKS_PER_DAY).tolist(), g.standard_normal(TICKS_PER_DAY).tolist(),
                     g.random(TICKS_PER_DAY).tolist(), g.random(TICKS_PER_DAY).tolist())
            else:
                v = (g.standard_normal(TICKS_PER_DAY).tolist(),)
            self._day_cache[k] = v
        return v

    def _day_events(self, day):
        k = ("events", day)
        v = self._day_cache.get(k)
        if v is not None:
            return v
        meals, acts = {}, {}
        for ix, (_name, mh, sh, mc, sc_, pr) in enumerate(_MEALS):
            g = self.rng.fresh("meals", day, ix)
            u, zt, zc, za = g.random(), g.standard_normal(), g.standard_normal(), g.standard_normal()
            if u >= pr:
                continue
            tod = int(min(1435, max(0, round((mh * 60 + sh * 60 * zt) / DT_MIN) * DT_MIN)))
            cho = float(min(150.0, max(5.0, round(mc + sc_ * zc))))
            ann = float(max(0.0, round(cho * math.exp(0.15 * za))))
            c0, a0 = meals.get(day * 1440 + tod, (0.0, 0.0))
            meals[day * 1440 + tod] = (c0 + cho, a0 + ann)
        g = self.rng.fresh("activity", day, 0)
        u, us, ud = g.random(), g.random(), g.random()
        if u < _ACT_P:
            tod = int(round((360 + 840 * us) / DT_MIN) * DT_MIN)
            acts[day * 1440 + tod] = {"duration_min": int(30 + 30 * ud), "physio_coupled": False}
        v = (meals, acts)
        self._day_cache[k] = v
        return v

    def _interval_inputs(self, t, tau, day, idx):
        return _INERT_DRIVE

    def _interval(self, t, regimen, log):
        tau = self._start_min + t
        day = tau // 1440
        meals, acts = self._day_events(day)
        if self._scenario_meals is not None and t >= 0:
            cho, ann = self._scenario_meals.get(tau, (0.0, 0.0))
        else:
            cho, ann = meals.get(tau, (0.0, 0.0))
        ex = self._ctl.execute(regimen, dt_min=DT_MIN, announced_cho_g=ann)
        idx = (tau - day * 1440) // DT_MIN
        si_mult = math.exp(self._ou_s)
        params_t = dataclasses.replace(self._params0, SI=self._params0.SI * si_mult)
        try:
            drive = self._interval_inputs(t, tau, day, idx)
            extra = {} if drive == _INERT_DRIVE else {"glucose_disturbance": drive[0],
                                                      "counter_regulation": drive[1]}
            if len(drive) > 2:
                extra["nonlinear_counter_regulation"] = drive[2]
            st = self.engine.step_interval(self._state, params_t, dt_min=DT_MIN, u_U=ex.total_U,
                                           cho_g=cho, n_substeps=self._n_sub, **extra)
            if not all(math.isfinite(getattr(st, f)) for f in ("G", "IG", "X", "Ip", "Qgut")):
                raise FloatingPointError("non-finite state returned by engine")
        except (ArithmeticError, ValueError) as e:
            raise _Truncation(f"{type(e).__name__}: {e}") from e
        rho = math.exp(-DT_MIN / OU_TAU_MIN)
        z = self._day_arrays("physiology", day)[0][idx]
        self._ou_s = rho * self._ou_s + math.sqrt(1.0 - rho * rho) * OU_SD * z
        tau_e = tau + DT_MIN
        de = tau_e // 1440
        ie = (tau_e - de * 1440) // DT_MIN
        za, zw, us, ul = self._day_arrays("sensor", de)
        reading = self._sensor.sample(st.IG, za[ie], zw[ie], us[ie], ul[ie])
        self._state = st
        if log:
            L = self._log
            L["G"].append(float(st.G)); L["IG"].append(float(st.IG)); L["X"].append(float(st.X))
            L["Ip"].append(float(st.Ip)); L["Qgut"].append(float(st.Qgut)); L["si_mult"].append(si_mult)
            L["cgm"].append(reading); L["basal_U"].append(ex.basal_U); L["bolus_U"].append(ex.bolus_U)
            L["cho_g"].append(float(cho)); L["announced_g"].append(float(ann))
            if cho > 0 or ann > 0:
                self._events.append({"t_min": t, "type": "meal", "cho_g": float(cho),
                                     "announced_g": float(ann)})
            if tau in acts:
                self._events.append({"t_min": t, "type": "activity", **acts[tau]})
        return reading

    def step(self, action):
        if not self._started:
            raise RuntimeError("call reset() first")
        if self._terminated or self._truncated:
            raise RuntimeError("episode is over (terminated/truncated); call reset()")
        new_profile, res = apply_action(self._profile, action)
        if res.status == "REJECTED":
            info = {"action_result": res.to_dict(), "reward_components": None,
                    "clock": self._clock(), "episode_progress": self._progress()}
            return self._observation(), 0.0, False, False, info
        self._profile = new_profile
        reg = resolve(new_profile, self._patient.base_basal_U_h, self._patient.base_icr_g_per_U)
        L = self._log
        n0 = len(L["G"])
        try:
            series = [self._interval(self._t + i * DT_MIN, reg, log=True)
                      for i in range(INTERVALS_PER_BLOCK)]
        except _Truncation as e:
            self._truncated = True
            self._truncation = {"reason": str(e), "block_index": self._block,
                                "t_min": self._t + (len(L["G"]) - n0) * DT_MIN,
                                "partial_intervals": len(L["G"]) - n0}
            info = {"action_result": res.to_dict(), "reward_components": None, "truncated": True,
                    "truncation": dict(self._truncation), "clock": self._clock(),
                    "episode_progress": self._progress()}
            return self._observation(), 0.0, False, True, info
        gpath = [L["G"][n0 - 1] if n0 else self._log_G0] + L["G"][n0:]
        comps = reward_components(gpath, series, INTERVALS_PER_BLOCK)
        reward = float(comps["private"]["reward"])
        n_meals = sum(1 for c in L["cho_g"][n0:] if c > 0)
        n_bol = sum(1 for b in L["bolus_U"][n0:] if b > 0)
        ar = res.to_dict()
        ar["no_immediate_effect"] = bool(res.status == "APPLIED" and res.meal_level_after
                                         != res.meal_level_before and n_bol == 0)
        if ar["no_immediate_effect"]:
            ar["no_immediate_effect_reason"] = ("meal-coverage level changed but no meal bolus occurred "
                                                "in this block, executed insulin unchanged (logged, not a bug)")
        execs = {"basal_U": float(sum(L["basal_U"][n0:])), "bolus_U": float(sum(L["bolus_U"][n0:])),
                 "n_meal_boluses": n_bol, "basal_U_h": reg.basal_U_h, "icr_g_per_U": reg.icr_g_per_U}
        execs["total_U"] = execs["basal_U"] + execs["bolus_U"]
        self._history.append({"block_index": self._block - 1 if self._last_source == "episode" else -1,
                              **self._last_summary})
        self._last_series, self._last_source = series, "episode"
        self._last_summary = _block_summary(series)
        self._blocks.append({"block_index": self._block, "action_result": ar, "reward": reward,
                             "reward_components": comps, "execution_summary": execs, "n_meals": n_meals})
        self._t += BLOCK_MIN
        self._block += 1
        self._terminated = self._block >= N_DECISIONS
        info = {"action_result": ar, "reward_components": comps, "execution_summary": execs,
                "clock": self._clock(), "episode_progress": self._progress()}
        return self._observation(), reward, self._terminated, False, info

    def _clock(self):
        return {"t_min": self._t, "day": self._t // 1440,
                "hour": ((self._start_min + self._t) % 1440) / 60.0, "block_index": self._block}

    def _progress(self):
        return {"decisions_completed": self._block, "intervals_completed": len(self._log["G"]),
                "terminated": self._terminated, "truncated": self._truncated}

    def _observation(self):
        s = self._last_series
        last = next(((x, i) for i, x in enumerate(reversed(s)) if x is not None), None)
        reg = resolve(self._profile, self._patient.base_basal_U_h, self._patient.base_icr_g_per_U)
        obs = {
            "cgm_last": None if last is None else last[0],
            "cgm_block_series": list(s),
            "trend_qualified": _trend(s),
            "last_block_summary": dict(self._last_summary),
            "regimen": {"basal_level": self._profile.basal_level,
                        "meal_cover_level": self._profile.meal_level,
                        "basal_U_h": reg.basal_U_h, "icr_g_per_U": reg.icr_g_per_U},
            "visible_history": [dict(h) for h in self._history],
            "clock": self._clock(),
            "support_flags": {"obs_source": self._last_source,
                              "cgm_last_age_min": None if last is None else last[1] * DT_MIN,
                              "coverage_low": self._last_summary["coverage_frac"] < 0.7,
                              "n_obs_last_block": self._last_summary["n_obs"],
                              "profile_catalogue_version": PROFILE_CATALOGUE_VERSION,
                              "truncated": self._truncated},
        }
        assert tuple(obs) == OBS_KEYS
        return obs

    def private_log(self) -> dict:
        L = self._log
        return {"A": [dict(b["action_result"]) for b in self._blocks],
                "U": {k: list(L[k]) for k in ("basal_U", "bolus_U")},
                "E": {"events": [dict(e) for e in self._events], "cho_g": list(L["cho_g"]),
                      "announced_g": list(L["announced_g"])},
                "S": {**{k: list(L[k]) for k in ("G", "IG", "X", "Ip", "Qgut", "si_mult")},
                      "G0": self._log_G0},
                "O": {"cgm": list(L["cgm"])}}

    def evaluator_snapshot(self) -> dict:
        if not (self._evaluator_mode or os.environ.get(EVALUATOR_ENV_VAR) == "1"):
            raise EvaluatorAccessDenied(
                "evaluator_snapshot() exposes private ground truth; construct the env with "
                f"evaluator_mode=True or set {EVALUATOR_ENV_VAR}=1 (evaluation harness only)")
        if not self._started:
            raise RuntimeError("call reset() first")
        L = self._log
        n = len(L["G"])
        pat = self._patient
        blocks = []
        for b in self._blocks:
            i0 = b["block_index"] * INTERVALS_PER_BLOCK
            i1 = i0 + INTERVALS_PER_BLOCK
            blocks.append({"block_index": b["block_index"], "t_start": i0 * DT_MIN,
                           "action_result": b["action_result"], "reward": b["reward"],
                           "reward_components": b["reward_components"],
                           "execution_summary": b["execution_summary"], "n_meals": b["n_meals"],
                           "insulin_U_basal": float(sum(L["basal_U"][i0:i1])),
                           "insulin_U_bolus": float(sum(L["bolus_U"][i0:i1])),
                           "cho_g": float(sum(L["cho_g"][i0:i1]))})
        snap = {
            "params": dataclasses.asdict(self._params0),
            "static_profile": {"patient_id": self._patient_id, "run_seed": self._run_seed,
                               "base_basal_U_h": pat.base_basal_U_h,
                               "base_icr_g_per_U": pat.base_icr_g_per_U,
                               "provenance": pat.provenance, "unsupported": pat.unsupported,
                               "physiology_engine": self.engine.name, "start_min": self._start_min,
                               "warmup_min": self._warm_min},
            "trajectory": {"sample_hold": "right", "dt_min": DT_MIN, "G0": self._log_G0,
                           "t_end_min": [(i + 1) * DT_MIN for i in range(n)],
                           **{k: list(L[k]) for k in ("G", "IG", "X", "Ip", "Qgut", "si_mult")}},
            "sensor": {"params": self.sensor_params.to_dict(),
                       "gap_mask": [x is None for x in L["cgm"]],
                       "readings": [[(i + 1) * DT_MIN, x] for i, x in enumerate(L["cgm"])
                                    if x is not None]},
            "blocks": blocks,
        }
        return json.loads(json.dumps(_jsonable(snap)))

    def summary(self) -> dict:
        L = self._log
        n = len(L["G"])
        out = {"env_version": ENV_VERSION, "physiology_engine": self.engine.name,
               "engine_fallback_reason": self.engine.fallback_reason,
               "profile_catalogue_version": PROFILE_CATALOGUE_VERSION, "reward_version": REWARD_VERSION,
               "decisions_completed": self._block, "intervals_completed": n,
               "terminated": self._terminated, "truncated": self._truncated, "truncation": self._truncation,
               "reward_total": float(sum(b["reward"] for b in self._blocks)),
               "reward_alt_total": float(sum(b["reward_components"]["private"]["reward_alt"]
                                             for b in self._blocks)),
               "block_rewards": [b["reward"] for b in self._blocks],
               "action_counts": {}, "status_counts": {}, "final_regimen": self._observation()["regimen"],
               "initial_observation": self._initial_obs, "trajectory_sha256": self._trajectory_sha()}
        for b in self._blocks:
            a = b["action_result"]
            out["action_counts"][a["name"]] = out["action_counts"].get(a["name"], 0) + 1
            out["status_counts"][a["status"]] = out["status_counts"].get(a["status"], 0) + 1
        if n:
            gpath = [self._log_G0] + L["G"]
            out["episode_private"] = private_components(gpath)
            out["episode_observed_cgm"] = reward_components(gpath, L["cgm"], n)["observed_cgm"]
        out["final_observation"] = self._observation() if self._terminated else None
        return out

    def _trajectory_sha(self) -> str:
        L = self._log
        blob = json.dumps([self._log_G0, L["G"], L["cgm"], L["basal_U"], L["bolus_U"], L["cho_g"]],
                          separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    def policy_action(self) -> int:
        return int(self.rng.generator("policy", self._block, 0).integers(0, N_ACTIONS))

    def checkpoint(self) -> bytes:
        if not self._started:
            raise RuntimeError("call reset() first")
        st = {f.name: (list(getattr(self._state, f.name)) if f.name == "u_delay"
                       else getattr(self._state, f.name)) for f in fields(self._state)}
        d = {"v": ENV_VERSION, "engine": self.engine.name, "run_seed": self._run_seed,
             "patient_id": self._patient_id, "start_min": self._start_min, "warm_min": self._warm_min,
             "n_sub": self._n_sub, "sensor_params": self.sensor_params.to_dict(),
             "scenario": self._opts_scenario, "patient": self._patient.to_dict(),
             "profile": [self._profile.basal_level, self._profile.meal_level],
             "t": self._t, "block": self._block, "terminated": self._terminated,
             "truncated": self._truncated, "truncation": self._truncation, "state": st,
             "ou_s": self._ou_s, "sensor": self._sensor.get_state(), "log": self._log,
             "log_G0": self._log_G0, "events": self._events, "blocks": self._blocks,
             "history": self._history, "last_series": self._last_series,
             "last_source": self._last_source, "last_summary": self._last_summary,
             "initial_obs": self._initial_obs, "rng": self.rng.snapshot()}
        raw = json.dumps(_jsonable(d), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return b"WMCK1" + zlib.compress(raw, 6)

    def restore(self, blob: bytes) -> None:
        if not blob.startswith(b"WMCK1"):
            raise ValueError("not a WM env checkpoint")
        d = json.loads(zlib.decompress(blob[5:]))
        if d["engine"] != self.engine.name:
            raise ValueError(f"checkpoint made with engine {d['engine']}, this env uses {self.engine.name}")
        if "behaviour" in d and type(self) is T1DWorldEnv:
            raise ValueError(
                "this checkpoint carries exogenous-behaviour state "
                f"({d['behaviour'].get('source', 'unknown')!r}) and cannot be restored into the base "
                "T1DWorldEnv: the fitted meal/activity stream would be silently replaced by the "
                "builtin one. Restore it into the behaviour-aware env instead, e.g. "
                "wm.behaviour.fitted_env.make_env('fitted').")
        if type(self) is T1DWorldEnv:
            extra = sorted(set(d) - BASE_CHECKPOINT_KEYS)
            if extra:
                raise ValueError(
                    f"this checkpoint carries extension state {extra} that the base T1DWorldEnv does "
                    "not understand. Restoring it here would silently drop that state and continue "
                    "from a history that never happened. Restore it into the env that wrote it.")
        self.sensor_params = SensorParams.from_dict(d["sensor_params"])
        self._start_min, self._warm_min, self._n_sub = d["start_min"], d["warm_min"], d["n_sub"]
        self._run_seed, self._patient_id = d["run_seed"], d["patient_id"]
        self._opts_scenario = d["scenario"]
        self.rng = RngStreams(self._run_seed, self._patient_id)
        self._patient = PatientSpec.from_dict(d["patient"])
        self._setup_world()
        self._sensor.set_state(d["sensor"])
        self._ou_s = float(d["ou_s"])
        self._state = self.engine.PhysioState(**{k: (_tuplify(v) if k == "u_delay" else v)
                                                 for k, v in d["state"].items()})
        self._profile = Profile(*d["profile"])
        self._t, self._block = d["t"], d["block"]
        self._terminated, self._truncated, self._truncation = d["terminated"], d["truncated"], d["truncation"]
        self._log, self._log_G0, self._events = d["log"], d["log_G0"], d["events"]
        self._blocks, self._history = d["blocks"], d["history"]
        self._last_series, self._last_source = d["last_series"], d["last_source"]
        self._last_summary = d["last_summary"]
        self._initial_obs = d["initial_obs"]
        self.rng.restore(d["rng"])
        self._started = True

    def fork(self) -> "T1DWorldEnv":
        e = type(self)(engine=self.engine, sensor_params=self.sensor_params,
                        start_hour=self._start_min / 60.0, warmup_hours=self._warm_min / 60.0,
                        n_substeps=self._n_sub, evaluator_mode=self._evaluator_mode)
        e.restore(self.checkpoint())
        return e

    def paired_comparison(self, policy_a, policy_b, n_blocks: int | None = None) -> dict:
        left = N_DECISIONS - self._block
        n = left if n_blocks is None else min(int(n_blocks), left)
        envs = [self.fork(), self.fork()]
        obs = [e._observation() for e in envs]
        pols = (policy_a, policy_b)
        rows = []
        for i in range(n):
            rec = []
            for j, e in enumerate(envs):
                p = pols[j]
                a = p(obs[j]) if callable(p) else (p[i] if i < len(p) else int(Action.MAINTAIN))
                obs[j], r, _term, _trunc, info = e.step(a)
                rec.append((r, info["action_result"]["status"]))
            rows.append({"block_index": self._block + i, "reward_a": rec[0][0], "reward_b": rec[1][0],
                         "diff_b_minus_a": rec[1][0] - rec[0][0],
                         "status_a": rec[0][1], "status_b": rec[1][1]})
            if any(e._terminated or e._truncated for e in envs):
                break
        la, lb = envs[0].private_log(), envs[1].private_log()
        k = len(self._log["G"])
        return {"blocks": rows,
                "reward_a": sum(r["reward_a"] for r in rows), "reward_b": sum(r["reward_b"] for r in rows),
                "reward_diff_b_minus_a": sum(r["diff_b_minus_a"] for r in rows),
                "exogenous_events_identical": (la["E"]["cho_g"] == lb["E"]["cho_g"]
                                               and la["E"]["announced_g"] == lb["E"]["announced_g"]),
                "sensor_gap_mask_identical": ([x is None for x in la["O"]["cgm"]]
                                              == [x is None for x in lb["O"]["cgm"]]),
                "shared_prefix_glucose_identical": la["S"]["G"][:k] == lb["S"]["G"][:k],
                "envs": envs}


if GYM_AVAILABLE:
    class T1DWorldGymEnv(_gym.Env):
        metadata = {"render_modes": []}

        def __init__(self, **kw):
            self.core = T1DWorldEnv(**kw)
            self.action_space = _gym.spaces.Discrete(N_ACTIONS)
            self.observation_space = _gym.spaces.Space()

        def reset(self, *, seed=None, options=None):
            return self.core.reset(0 if seed is None else seed, options)

        def step(self, action):
            return self.core.step(action)
