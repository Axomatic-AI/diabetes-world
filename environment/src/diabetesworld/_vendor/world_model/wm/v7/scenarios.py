from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

REGISTRY_PATH = Path(__file__).resolve().parent / "SCENARIOS.json"
STATUSES = ("CONFIRMED", "PROVISIONAL", "DISABLED", "active", "defined_unsupported")
TIERS = ("observationally supported", "model-derived", "designed stress")
RNG_STREAMS = ("event_schedule", "disturbances")
_REQUIRED = ("id", "name", "kind", "version", "evidence_tier", "status", "missing_mechanism", "mechanism",
             "prerequisites", "parameter_support", "onset_distribution", "duration", "visible_information",
             "comparator", "observable_outcome", "primary_measurement", "severity_ranges", "eligibility")
_BUILDER_KEYS = {"kabs_scale": "kabs_scale", "stomach_rate_scale": "stomach_rate_scale", "sd_mgdl_min": "sd_mgdl_min", "slow_sd_mgdl_min": "slow_sd_mgdl_min",
                 "counter_regulation_gain": "gain"}


class ScenarioError(ValueError):
    def __init__(self, code: str, reason: str):
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason

    def __reduce__(self):
        return (self.__class__, (self.code, self.reason))


@dataclass(frozen=True)
class ScenarioRecipe:
    id: str
    version: str
    status: str
    difficulty: str
    severity: float
    profile: str
    kind: str
    evidence_tier: str
    prerequisites: tuple
    param_overrides: dict = field(default_factory=dict)
    event_modifiers: dict = field(default_factory=dict)
    eligibility: dict | None = None
    neutral: bool = False
    recipe_version: str = "v1"

    def __post_init__(self):
        pass


def load_registry(path: Path | None = None) -> dict:
    d = json.loads(Path(path or REGISTRY_PATH).read_text(encoding="utf-8"))
    validate_registry(d)
    return d


def validate_registry(d: dict) -> None:
    levels = d.get("difficulty_levels")
    if not isinstance(levels, dict) or not levels or not all(0 < v <= 1 for v in levels.values()):
        raise ScenarioError("REGISTRY_INVALID", "difficulty_levels missing or out of (0,1]")
    ids = [s.get("id") for s in d.get("scenarios", [])]
    if ids != [f"S{i:02d}" for i in range(1, 13)]:
        raise ScenarioError("REGISTRY_INVALID", f"expected S01..S12 in order, got {ids}")
    for s in d["scenarios"]:
        miss = [k for k in _REQUIRED if k not in s]
        if miss:
            raise ScenarioError("REGISTRY_INVALID", f"{s.get('id')} lacks {miss}")
        if s["status"] not in STATUSES or s["evidence_tier"] not in TIERS:
            raise ScenarioError("REGISTRY_INVALID", f"{s['id']}: bad status or evidence_tier")
        if s["status"] in ("PROVISIONAL", "DISABLED") and not s.get("status_reason"):
            raise ScenarioError("REGISTRY_INVALID", f"{s['id']}: {s['status']} needs a status_reason")
        if s["status"] == "defined_unsupported" and not s["missing_mechanism"]:
            raise ScenarioError("REGISTRY_INVALID", f"{s['id']}: unsupported scenario must name the missing mechanism")
        for k, r in s["severity_ranges"].items():
            if not (isinstance(r, list) and len(r) == 2 and all(isinstance(x, (int, float)) for x in r)):
                raise ScenarioError("REGISTRY_INVALID", f"{s['id']}.{k}: range must be [easy_end, hard_end]")


def _norm_profile(profile: str) -> str:
    p = str(profile).upper()
    if p in ("TRAINING", "STRESS_TEST", "CUSTOM"):
        raise ScenarioError("PROFILE_RESERVED", f"profile {p} is reserved, not implemented")
    if p not in ("REALISTIC", "CHALLENGE"):
        raise ScenarioError("PROFILE_UNKNOWN", f"profile {profile!r}")
    return p


def _lerp(r, sev):
    return float(r[0] + sev * (r[1] - r[0]))


def resolve(scenario_id, difficulty, profile, *, allow_unsupported: bool = False, registry: dict | None = None,
            recipe_version: str | None = None, allow_provisional: bool = False) -> ScenarioRecipe:
    reg = registry or load_registry()
    prof = _norm_profile(profile)
    levels = reg["difficulty_levels"]
    diff = difficulty if difficulty is not None else "moderate"
    if diff not in levels:
        raise ScenarioError("DIFFICULTY_UNKNOWN", f"difficulty {difficulty!r}; expected one of {sorted(levels)}")
    if prof == "REALISTIC":
        if scenario_id not in (None, "S01"):
            raise ScenarioError("SCENARIO_NOT_IN_REALISTIC", f"{scenario_id} modifies the world; REALISTIC samples the reference mix unmodified")
        scenario_id = "S01"
    if scenario_id is None:
        raise ScenarioError("SCENARIO_REQUIRED", "CHALLENGE needs a scenario id; use pick_scenario() for an unnamed challenge")
    ent = next((s for s in reg["scenarios"] if s["id"] == scenario_id), None)
    if ent is None:
        raise ScenarioError("SCENARIO_UNKNOWN", f"{scenario_id!r} is not in the registry")
    neutral = ent["id"] == "S01"
    if ent["status"] == "DISABLED" and not allow_unsupported:
        raise ScenarioError("SCENARIO_DISABLED", f"{scenario_id} ({ent['name']}) is DISABLED: {ent['status_reason']}")
    if ent["status"] == "PROVISIONAL" and not (neutral or allow_provisional or allow_unsupported):
        raise ScenarioError("SCENARIO_PROVISIONAL_NEEDS_OPT_IN", f"{scenario_id} ({ent['name']}) is PROVISIONAL (not confirmed): {ent['status_reason']}; pass allow_provisional=True (experimental opt-in)")
    if ent["status"] not in ("CONFIRMED", "PROVISIONAL", "DISABLED") and not allow_unsupported:
        raise ScenarioError("SCENARIO_UNSUPPORTED", f"{scenario_id} ({ent['name']}) is defined but not active; missing mechanism: {ent['missing_mechanism']}")
    rv = recipe_version or ent.get("default_recipe", "v1")
    rsrc = ent["severity_ranges"] if rv == "v1" else (ent.get("recipes", {}).get(rv) or {}).get("severity_ranges")
    if rsrc is None:
        raise ScenarioError("RECIPE_VERSION_UNKNOWN", f"{scenario_id} has no recipe {rv!r}")
    sev = float(levels[diff])
    r = rsrc
    po, ev = {}, {}
    for k, v in r.items():
        if k in ("onset_h",):
            ev["onset_h"] = list(v)
        else:
            val = _lerp(v, sev)
            (ev if k in ("duration_h", "window_h", "shift_h", "timing_sd_h", "size_logsd", "skip_prob", "amplitude_mgdl_min",
                         "meal_cho_multiplier") else po)[k] = val
    ev["kind_id"] = ent["id"]
    return ScenarioRecipe(id=ent["id"], version=ent["version"], status=ent["status"], difficulty=diff, severity=sev, profile=prof,
                          kind=ent["kind"], evidence_tier=ent["evidence_tier"], prerequisites=tuple(ent["prerequisites"]),
                          param_overrides=po, event_modifiers=ev, eligibility=ent["eligibility"], neutral=(ent["id"] == "S01"), recipe_version=rv)


def pick_scenario(difficulty, seed: int, registry: dict | None = None) -> str:
    reg = registry or load_registry()
    act = [s["id"] for s in reg["scenarios"] if s["status"] == "active" and s["id"] != "S01"]
    if not act:
        raise ScenarioError("NO_ACTIVE_SCENARIO", "no scenario is active")
    return act[int(_gen(seed, "pick", "-", "event_schedule", 0).integers(len(act)))]


def visible_information(recipe: ScenarioRecipe) -> dict:
    return {}


def is_eligible(recipe: ScenarioRecipe, theta: dict, reference_thetas: list[dict]) -> bool:
    e = recipe.eligibility
    if not e:
        return True
    v = float(theta[e["trait"]])
    if "min" in e or "max" in e:
        return float(e.get("min", -math.inf)) <= v <= float(e.get("max", math.inf))
    vals = np.array([float(t[e["trait"]]) for t in reference_thetas])
    lo_q, hi_q = e["quantile_range"]
    lo = -math.inf if lo_q <= 0 else float(np.quantile(vals, lo_q))
    hi = math.inf if hi_q >= 1 else float(np.quantile(vals, hi_q))
    return lo <= v <= hi


def _gen(run_seed, patient_key, sid, stream, ix) -> np.random.Generator:
    if stream not in RNG_STREAMS:
        raise ValueError(f"unknown scenario stream {stream!r}")
    h = hashlib.sha256(f"wm.v7.scenario.v1|{int(run_seed)}|{patient_key}|{sid}|{stream}|{int(ix)}".encode()).digest()
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(int.from_bytes(h, "big"))))


def base_meal_schedule(run_seed: int, *, start_min: int = 0, n_days: int = 14, patient_id: str = "sim") -> list[dict]:
    import types
    from wm.env.env import T1DWorldEnv
    from wm.env.rng import RngStreams
    shim = types.SimpleNamespace(rng=RngStreams(int(run_seed), str(patient_id)), _day_cache={})
    end = start_min + n_days * 1440
    out = []
    for day in range(start_min // 1440, end // 1440 + 1):
        meals, _ = T1DWorldEnv._day_events(shim, day)
        for tau, (cho, ann) in meals.items():
            if start_min <= tau < end:
                out.append({"t_min": int(tau - start_min), "cho_g": float(cho), "announced_g": float(ann)})
    return sorted(out, key=lambda m: (m["t_min"], m["cho_g"]))


def _five(x) -> int:
    return int(round(x / 5.0)) * 5


def _need(seeds: dict, k: str):
    if not isinstance(seeds, dict) or k not in seeds:
        raise ScenarioError("SEEDS_REQUIRED", f"apply() needs seeds[{k!r}]")
    return seeds[k]


def apply(recipe: ScenarioRecipe, overrides: dict | None, seeds: dict, *, patient_theta: dict | None = None,
          start_min: int = 0, n_days: int = 14, patient_id: str = "sim") -> tuple[dict, dict]:
    ov = dict(overrides or {})
    ev = {"patient_attributes": {}, "scenario_meals": None, "private": {"scenario_id": recipe.id, "version": recipe.version}}
    if recipe.neutral:
        return ov, ev
    run_seed, pkey = int(_need(seeds, "run_seed")), str(_need(seeds, "patient_key"))
    for k, v in recipe.param_overrides.items():
        if k == "susceptibility_multiplier":
            ev["patient_attributes"]["scenario_susceptibility_multiplier"] = float(v)
        elif k in _BUILDER_KEYS:
            ov[_BUILDER_KEYS[k]] = float(v)
        else:
            raise ScenarioError("PARAM_UNMAPPED", f"{recipe.id}: no control for parameter {k!r}")
    if "kabs_scale" in ov and patient_theta is not None:
        kv = float(patient_theta["kabs"]) * float(ov["kabs_scale"])
        if not (0.003 <= kv <= 0.05):
            raise ScenarioError("PARAM_OUT_OF_SUPPORT", f"{recipe.id}: kabs {patient_theta['kabs']} x {ov['kabs_scale']} = {kv:.5g} outside 0.003..0.05; patient not eligible")
    em, sid, end = recipe.event_modifiers, recipe.id, n_days * 1440
    g = _gen(run_seed, pkey, sid, "disturbances", 0)
    h = _gen(run_seed, pkey, sid, "event_schedule", 0)
    if "amplitude_mgdl_min" in em and "shift_h" not in em:
        lo, hi = em["onset_h"]
        onset = _five(g.uniform(lo, hi) * 60)
        dur = _five(em["duration_h"] * 60)
        if onset + dur > end:
            onset = max(0, end - dur)
        w = {"start_min": onset, "duration_min": dur, "amplitude_mgdl_min": float(em["amplitude_mgdl_min"]), "ramp_min": 120.0}
        ev["patient_attributes"]["scenario_disturbance_windows"] = [w]
        ev["private"]["window"] = w
    needs_sched = any(k in em for k in ("meal_cho_multiplier", "timing_sd_h", "shift_h"))
    if needs_sched:
        base = base_meal_schedule(run_seed, start_min=start_min, n_days=n_days, patient_id=patient_id)
        if "meal_cho_multiplier" in em:
            m = float(em["meal_cho_multiplier"])
            ms = [{**x, "cho_g": min(150.0, round(x["cho_g"] * m))} for x in base]
        elif "timing_sd_h" in em:
            ms = []
            for i, x in enumerate(base):
                r = _gen(run_seed, pkey, sid, "event_schedule", 1 + i)
                if r.random() < em["skip_prob"]:
                    continue
                dt = _five(r.normal(0.0, em["timing_sd_h"]) * 60)
                sz = float(np.exp(r.normal(0.0, em["size_logsd"])))
                t = min(max(0, x["t_min"] + dt), end - 5)
                ms.append({"t_min": t, "cho_g": float(min(150.0, max(5.0, round(x["cho_g"] * sz)))),
                           "announced_g": float(min(150.0, max(0.0, round(x["announced_g"] * sz))))})
            ms.sort(key=lambda m: (m["t_min"], m["cho_g"]))
        else:
            lo, hi = em["onset_h"]
            onset = _five(h.uniform(lo, hi) * 60)
            win = _five(em["window_h"] * 60)
            sh = _five(em["shift_h"] * 60)
            ms = [{**x, "t_min": min(x["t_min"] + sh, end - 5)} if onset <= x["t_min"] < onset + win else dict(x) for x in base]
            ms.sort(key=lambda m: (m["t_min"], m["cho_g"]))
            ev["private"]["shift"] = {"onset_min": onset, "window_min": win, "shift_min": sh}
            if "amplitude_mgdl_min" in em:
                w = {"start_min": onset, "duration_min": min(win, end - onset), "amplitude_mgdl_min": float(em["amplitude_mgdl_min"]), "ramp_min": 120.0}
                ev["patient_attributes"]["scenario_disturbance_windows"] = [w]
                ev["private"]["window_s08"] = w
        ev["scenario_meals"] = ms
    return ov, ev
