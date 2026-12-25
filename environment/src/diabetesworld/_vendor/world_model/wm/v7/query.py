from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, asdict

QUERY_VERSION = "wm.v7.query.v1"

TASKS = ("diagnosis_then_management", "management_only")
POPULATIONS = ("type_1", "type_2_proxy", "prediabetes", "screen_negative", "mixed_assessment")
SOURCES = ("fresh", "pool")
SUPPORTED_PROFILES = ("REALISTIC", "CHALLENGE")
RESERVED_PROFILES = ("TRAINING", "STRESS_TEST", "CUSTOM")
DIFFICULTIES = ("easy", "medium", "hard")
SUPPORTED_DURATION_DAYS = 14
SUPPORTED_INTERVAL_HOURS = 12
MAX_PATIENT_COUNT = 1000
_KEYS = {"task", "population", "age_range", "source", "profile", "scenario", "difficulty",
         "duration_days", "decision_interval_hours", "patient_count", "seed",
         "allow_experimental_scenarios"}
ADULT_DEFAULT = (18.0, 120.0)
_SCENARIO_RE = re.compile(r"^S\d{1,3}$")


class QueryError(ValueError):
    def __init__(self, code: str, reason: str):
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason

    def __reduce__(self):
        return (self.__class__, (self.code, self.reason))


@dataclass(frozen=True)
class TesterQuery:
    task: str
    population: str
    age_range: tuple | None
    source: str
    profile: str
    scenario: str | None
    difficulty: str
    duration_days: int
    decision_interval_hours: int
    patient_count: int
    seed: int
    allow_experimental_scenarios: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["age_range"] = list(self.age_range) if self.age_range else None
        return d

    def digest(self) -> str:
        return hashlib.sha256(json.dumps([QUERY_VERSION, self.to_dict()], sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()

    def draw_key(self) -> str:
        d = {"population": self.population, "age_range": list(self.age_range) if self.age_range else None,
             "source": self.source}
        return hashlib.sha256(json.dumps([QUERY_VERSION, d], sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def validate_query(raw: dict) -> TesterQuery:
    if not isinstance(raw, dict):
        raise QueryError("INVALID_QUERY", "query must be a JSON object")
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise QueryError("UNKNOWN_KEY", f"unknown key(s) {unknown}; supported keys: {sorted(_KEYS)}")
    for k in ("task", "population", "source", "seed"):
        if k not in raw:
            raise QueryError("MISSING_FIELD", f"'{k}' is required")

    task = raw["task"]
    if task not in TASKS:
        raise QueryError("UNSUPPORTED_TASK", f"task={task!r}; supported: {list(TASKS)}")

    pop = raw["population"]
    if pop == "type_2":
        raise QueryError("STRICT_TYPE2_UNSUPPORTED",
                         "strict type 2 management is refused: clinic_dm.v1 is still development. Ask for "
                         "'type_2_proxy' (survey-proxy label, assessment-only) or 'type_1'")
    if pop == "no_diabetes":
        raise QueryError("UNKNOWN_POPULATION", "use 'screen_negative' (never a confirmed absence of diabetes)")
    if pop not in POPULATIONS:
        raise QueryError("UNKNOWN_POPULATION", f"population={pop!r}; supported: {list(POPULATIONS)}")

    source = raw["source"]
    if source not in SOURCES:
        raise QueryError("UNSUPPORTED_SOURCE", f"source={source!r}; supported: {list(SOURCES)} "
                         "(the legacy world-builder fresh route is not a product route)")

    age = raw.get("age_range")
    if age is not None:
        if not (isinstance(age, (list, tuple)) and len(age) == 2 and all(_num(a) for a in age)):
            raise QueryError("BAD_AGE_RANGE", "age_range must be [min_years, max_years] (numbers)")
        lo, hi = float(age[0]), float(age[1])
        if lo > hi:
            raise QueryError("BAD_AGE_RANGE", f"age_range min {lo} exceeds max {hi}")
        if lo < 0 or hi > 120:
            raise QueryError("BAD_AGE_UNITS", f"age_range {[lo, hi]} is outside 0-120: ages are in YEARS "
                             "(months or days are not accepted)")
        if lo < 18 and pop == "type_1":
            raise QueryError("UNSUPPORTED_AGE", "type_1 management is validated for adults (>=18 y) only; the "
                             "T0Q T1D cohort contains children but paediatric dynamics are not validated. "
                             "Use a minimum age of 18")
        age = (lo, hi)
    elif pop == "type_1":
        age = ADULT_DEFAULT

    profile = raw.get("profile", "REALISTIC")
    if profile in RESERVED_PROFILES:
        raise QueryError("RESERVED_PROFILE", f"profile {profile!r} is reserved and not available in V7; "
                         f"use one of {list(SUPPORTED_PROFILES)}")
    if profile not in SUPPORTED_PROFILES:
        raise QueryError("UNKNOWN_PROFILE", f"profile={profile!r}; supported: {list(SUPPORTED_PROFILES)}")

    difficulty = raw.get("difficulty", "medium")
    if difficulty not in DIFFICULTIES:
        raise QueryError("UNKNOWN_DIFFICULTY", f"difficulty={difficulty!r}; supported: {list(DIFFICULTIES)}")

    scenario = raw.get("scenario")
    if scenario is not None and not (isinstance(scenario, str) and _SCENARIO_RE.match(scenario)):
        raise QueryError("BAD_SCENARIO_ID", f"scenario={scenario!r}; expected an id like 'S12' or null")

    dur = raw.get("duration_days", SUPPORTED_DURATION_DAYS)
    if not _is_int(dur) or dur != SUPPORTED_DURATION_DAYS:
        raise QueryError("UNSUPPORTED_DURATION", f"duration_days={dur!r}; only {SUPPORTED_DURATION_DAYS} is "
                         "supported (28 decisions); longer horizons are not validated")
    iv = raw.get("decision_interval_hours", SUPPORTED_INTERVAL_HOURS)
    if not _is_int(iv) or iv != SUPPORTED_INTERVAL_HOURS:
        raise QueryError("UNSUPPORTED_INTERVAL", f"decision_interval_hours={iv!r}; only "
                         f"{SUPPORTED_INTERVAL_HOURS} is supported")

    n = raw.get("patient_count", 1)
    if not _is_int(n) or n < 1 or n > MAX_PATIENT_COUNT:
        raise QueryError("BAD_PATIENT_COUNT", f"patient_count={n!r}; must be an integer in 1..{MAX_PATIENT_COUNT}")

    seed = raw["seed"]
    if not _is_int(seed) or seed < 0 or seed >= 2 ** 63:
        raise QueryError("BAD_SEED", f"seed={seed!r}; must be a non-negative integer < 2**63")

    exp = raw.get("allow_experimental_scenarios", False)
    if not isinstance(exp, bool):
        raise QueryError("BAD_FLAG", f"allow_experimental_scenarios={exp!r}; must be true or false")

    if task == "management_only" and pop != "type_1":
        raise QueryError("MANAGEMENT_REQUIRES_T1D", f"management_only needs population='type_1' (got {pop!r}); "
                         "non-T1D cases are assessment-only and are never run through T1D physiology")
    if scenario is not None and pop != "type_1":
        raise QueryError("SCENARIO_REQUIRES_T1D", f"scenario {scenario} changes T1D physiology/schedules and "
                         f"cannot apply to population {pop!r}")
    return TesterQuery(task=task, population=pop, age_range=age, source=source, profile=profile,
                       scenario=scenario, difficulty=difficulty, duration_days=dur,
                       decision_interval_hours=iv, patient_count=n, seed=seed,
                       allow_experimental_scenarios=exp)
