"""What an agent may see of one simulated person. Allowlist only: every field is written out by name.

An unknown engine field is left out. A private-looking key or value, a wrong type or an unknown label raises: the round
then fails as `engine_error` instead of leaking or guessing.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

from ward_common import ACTIONS, ROUNDS

INTERVALS = 144
WIRE = "dw.wire.v1"
#: key fragments that may appear in nothing the agent receives (lower case, substring)
FORBIDDEN_KEY_PARTS = ("seed", "fingerprint", "hidden", "private", "reward", "scenario", "receipt", "g0", "truth", "sha",
                       "digest", "path", "task_id", "family", "cost", "grade", "fallback", "split", "difficulty", "tier",
                       "verifier", "recipe", "score", "onset")
FORBIDDEN_KEYS = ("g", "window_start_min", "window_end_min", "window_start", "change_window", "hidden_label",
                  "truth_label", "label_value", "labels", "diagnosis_key", "culprit", "culprit_id", "future_glucose",
                  "realised_tir", "realized_tir", "outcome_value", "changepoint", "change_point", "switch_at",
                  "switch_at_min", "regime", "regime_id")
FORBIDDEN_VALUES = tuple(re.compile(p) for p in (
    r"(?<![A-Za-z])[A-Za-z]:[\\/]", r"\\\\[\w.$-]+\\", r"(?<![\w.])/(?:home|etc|usr|var|tmp|mnt|opt|root|Users)\b",
    r"(?<![\w./])/[\w.-]+/[\w.-]+", r"\b[\w-]+\.(?:py|json|jsonl|npz|parquet|sqlite|joblib)\b", r"[0-9a-fA-F]{32,}",
    r"\bS(?:0[1-9]|1[0-2])\b", r"Traceback"))
_TOKEN = re.compile(r"[A-Za-z0-9%][A-Za-z0-9 %/_.,()+-]{0,79}")

APPLIED_STATUSES = ("APPLIED", "MAINTAINED", "NO_EFFECT")
TREND_LABELS = ("rapidly_falling", "falling", "flat", "rising", "rapidly_rising", "unknown")
BASELINE_FIELDS = ("age_years", "bmi_kg_m2", "cgm_active_fraction", "cgm_cv", "cgm_mean_mg_dl", "cgm_sd_mg_dl",
                   "cgm_tar_180", "cgm_tar_250", "cgm_tbr_54", "cgm_tbr_70", "cgm_tir_70_180", "delivery_modality",
                   "gmi_percent", "height_m", "sex", "tdd_u", "tdd_u_per_kg", "weight_kg")
_SUMMARY = ("mean", "min", "max", "tir", "tbr", "tar")
_CHANGE = ("basal_levels", "meal_cover_levels", "basal_U_h", "icr_g_per_U")
_HISTORY = ("start_basal_level", "start_meal_cover_level", "basal_levels_from_start", "meal_cover_levels_from_start",
            "effective_changes_so_far", "clipped_requests_so_far")


class ViewError(ValueError):
    """The engine's output is not what may be shown. Operator-only text."""


# ---- checks -------------------------------------------------------------------------------------------------------

def assert_public_keys(obj: Any, where: str = "message") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            low = str(k).lower()
            if low in FORBIDDEN_KEYS or any(part in low for part in FORBIDDEN_KEY_PARTS):
                raise ViewError(f"private-looking key at {where}")
            assert_public_keys(v, f"{where}.{k}")
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            assert_public_keys(v, where)


def _assert_public_values(obj: Any, key: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_public_values(v, k)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _assert_public_values(v, key)
    elif isinstance(obj, str):
        if any(p.search(obj) for p in FORBIDDEN_VALUES):
            raise ViewError(f"private-looking value in field {key!r}")
    elif isinstance(obj, float):
        if not math.isfinite(obj):
            raise ViewError("non-finite number")
    elif obj is not None and not isinstance(obj, int):
        raise ViewError(f"non-JSON value in field {key!r}")


def _done(doc: dict) -> dict:
    assert_public_keys(doc)
    _assert_public_values(doc)
    return doc


def _pick(raw: Any, where: str, required: Iterable[str]) -> dict:
    if not isinstance(raw, dict):
        raise ViewError(f"{where} is not an object")
    for key in required:
        if key not in raw:
            raise ViewError(f"{where}.{key} is missing")
    return raw


def _num(x: Any, where: str, *, nullable: bool = False) -> "int | float | None":
    if x is None and nullable:
        return None
    if type(x) is bool or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ViewError(f"{where} is not a finite number")
    return int(x) if isinstance(x, int) else float(x)


def _int(x: Any, where: str) -> int:
    if type(x) is bool or not isinstance(x, int):
        raise ViewError(f"{where} is not an integer")
    return int(x)


def _bool(x: Any, where: str) -> bool:
    if type(x) is not bool:
        raise ViewError(f"{where} is not a boolean")
    return x


def _enum(x: Any, allowed: tuple, where: str) -> str:
    if type(x) is not str or x not in allowed:
        raise ViewError(f"{where} has an unexpected value")
    return x


def _token(x: Any, where: str) -> str:
    if type(x) is not str or not _TOKEN.fullmatch(x):
        raise ViewError(f"{where} is not a short public label")
    return x


# ---- parts --------------------------------------------------------------------------------------------------------

def _summary(raw: Any, where: str, *, indexed: bool) -> dict:
    _pick(raw, where, _SUMMARY + ("n_obs", "coverage_frac") + (("block_index",) if indexed else ()))
    out: dict = {k: _num(raw[k], f"{where}.{k}", nullable=True) for k in _SUMMARY}
    out["n_obs"] = _int(raw["n_obs"], f"{where}.n_obs")
    out["coverage_frac"] = _num(raw["coverage_frac"], f"{where}.coverage_frac")
    if indexed:
        out["block_index"] = _int(raw["block_index"], f"{where}.block_index")
    return out


def _level(x: Any, where: str, levels: int) -> int:
    value = _int(x, where)
    if not 0 <= value < levels:
        raise ViewError(f"{where} is outside the {levels}-level ladder")
    return value


def _regimen(raw: Any, where: str, levels: int) -> dict:
    _pick(raw, where, ("basal_level", "meal_cover_level", "basal_U_h", "icr_g_per_U"))
    return {"basal_level": _level(raw["basal_level"], where, levels),
            "meal_cover_level": _level(raw["meal_cover_level"], where, levels),
            "basal_U_h": _num(raw["basal_U_h"], where), "icr_g_per_U": _num(raw["icr_g_per_U"], where)}


# ---- documents ----------------------------------------------------------------------------------------------------

def baseline(report: dict) -> dict:
    """The background chart of one person: {field: {value, unit?, timing?}}."""
    if report["decisions_total"] != ROUNDS or report["decision_interval_hours"] != 12:
        raise ViewError("unexpected course length")
    out = {}
    for name in BASELINE_FIELDS:
        if name not in report["baseline"]:
            continue
        item = _pick(report["baseline"][name], f"baseline.{name}", ("value",))
        value = item["value"]
        value = _token(value, name) if isinstance(value, str) else _num(value, name, nullable=True)
        out[name] = {"value": value, **{k: _token(item[k], f"{name}.{k}") for k in ("unit", "timing") if k in item}}
    return _done(out)


def turn(raw: dict, *, round_index: int, levels: int, prior_applied: "dict | None") -> dict:
    """One person at one decision: {chart, visible_history, prior_applied}."""
    assert_public_keys(raw, "observation")
    _pick(raw, "observation", ("cgm_last", "cgm_block_series", "trend_qualified", "last_block_summary", "regimen",
                               "visible_history", "clock", "support_flags", "available_actions", "treatment_history"))
    series = raw["cgm_block_series"]
    if not isinstance(series, list) or len(series) != INTERVALS:
        raise ViewError(f"cgm_block_series must have exactly {INTERVALS} positions")
    series = [_num(x, "cgm_block_series", nullable=True) for x in series]
    observed = sum(x is not None for x in series)
    flags = _pick(raw["support_flags"], "support_flags", ("cgm_last_age_min", "coverage_low"))
    clock = _pick(raw["clock"], "clock", ("t_min", "day", "hour", "block_index"))
    if clock["block_index"] != round_index:
        raise ViewError("the engine's clock does not match the round")
    history = raw["visible_history"]
    if not isinstance(history, list) or len(history) > ROUNDS + 1:
        raise ViewError("visible_history is not a bounded list")
    treatment = _pick(raw["treatment_history"], "treatment_history", _HISTORY)
    trend = _pick(raw["trend_qualified"], "trend_qualified", ("label", "confidence"))
    actions = _pick(raw["available_actions"], "available_actions", ACTIONS)
    chart = {
        "cgm_last": _num(raw["cgm_last"], "cgm_last", nullable=True),
        "cgm_block_series": series,
        "cgm_coverage": {"intervals": INTERVALS, "observed": observed, "fraction": observed / INTERVALS,
                         "last_reading_age_min": _num(flags["cgm_last_age_min"], "cgm_last_age_min", nullable=True),
                         "low": _bool(flags["coverage_low"], "coverage_low")},
        "trend": {"label": _enum(trend["label"], TREND_LABELS, "trend.label"),
                  "confidence": _num(trend["confidence"], "trend.confidence"),
                  "slope_mgdl_per_min": _num(trend.get("slope_mgdl_per_min"), "trend.slope", nullable=True)},
        "last_block_summary": _summary(raw["last_block_summary"], "last_block_summary", indexed=False),
        "regimen": _regimen(raw["regimen"], "regimen", levels),
        "clock": {"t_min": _int(clock["t_min"], "t_min"), "day": _int(clock["day"], "day"),
                  "hour": _num(clock["hour"], "hour"), "block_index": _int(clock["block_index"], "block_index")},
        "treatment_history": {k: _level(treatment[k], k, levels) if k.startswith("start_") else _int(treatment[k], k)
                              for k in _HISTORY},
        "available_actions": {a: {k: _bool(_pick(actions[a], a, ("valid", "effective"))[k], a)
                                  for k in ("valid", "effective")} for a in ACTIONS},
    }
    return _done({"chart": chart, "visible_history": [_summary(h, "visible_history", indexed=True) for h in history],
                  "prior_applied": prior_applied})


def applied(status: dict, *, levels: int) -> dict:
    """What the engine did with one request."""
    record = _pick(status["action_record"], "action_record",
                   ("applied_setting", "effective_change", "boundary_reached", "no_op"))
    change = _pick(record["effective_change"], "effective_change", _CHANGE)
    return _done({"wire": WIRE, "type": "applied",
                  "requested_action": _enum(status["requested_action"], ACTIONS, "requested_action"),
                  "applied_status": _enum(status["applied_status"], APPLIED_STATUSES, "applied_status"),
                  "cap_hit": _bool(status["cap_hit"], "cap_hit"), "no_op": _bool(record["no_op"], "no_op"),
                  "boundary_reached": _bool(record["boundary_reached"], "boundary_reached"),
                  "applied_setting": _regimen(record["applied_setting"], "applied_setting", levels),
                  "effective_change": {k: _num(change[k], k) for k in _CHANGE}})
