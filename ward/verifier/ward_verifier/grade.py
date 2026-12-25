"""One sealed episode + the task's calibration -> D, M, the score (0 to 100) and the reward (score / 100). No I/O.

    deterministic   score = 100 * (20*D + 50*M) / 70      the default; needs no judge
    ai_sme          score = 20*D + 50*M + 30*S            optional; only with S, without it there is no score

The two scores are different quantities: ``score_kind`` says which one a number is. Every check runs in both modes. A
score exists only when all of them passed.
"""
from __future__ import annotations

import math

import ward_common as C

from . import scoring


SCHEMA = "dward.grade.2"                             # details.json
MODES = ("deterministic", "ai_sme")                  # the first is the default
ALIASES = {"practice": "deterministic", "full": "ai_sme"}                    # the names of Stage 1
SCORE_KIND = {"deterministic": "deterministic", "ai_sme": "full_ai_sme"}
FORMULA = {"deterministic": "score = 100 * (20*D + 50*M) / 70", "ai_sme": "score = 20*D + 50*M + 30*S"}
WEIGHTS = {"D": 0.20, "M": 0.50, "S": 0.30}


class Invalid(Exception):
    """The episode cannot be given a numeric reward."""


def _need(ok: bool, reason: str) -> None:
    if not ok:
        raise Invalid(reason)


def check_history(sealed: dict) -> None:
    """Recompute every budget from the history, and tie each patient's action list to it."""
    cap, history, managed = sealed["capacities"], sealed["history"], sealed["managed"]
    _need(len(managed) == C.MANAGED_SIZE, "managed_size")
    _need((cap["reviews"], cap["changes"]) in C.BUDGETS, "unknown_capacities")
    _need(len(history) <= C.ROUNDS and sealed["rounds_played"] == len(history), "history_length")
    for i, h in enumerate(history):
        reviewed = h["reviewed"]
        changes = {k: a for k, a in h["changes"].items() if a != C.HOLD}
        _need(h["round"] == i + 1, "history_round_order")
        _need(len(set(reviewed)) == len(reviewed) and set(reviewed) <= set(managed), "history_reviewed_ids")
        _need(len(reviewed) <= cap["reviews"], "budget_reviews_exceeded")
        _need(len(changes) <= cap["changes"], "budget_changes_exceeded")
        _need(set(changes) <= set(reviewed), "change_without_review")
        _need(all(a in C.ACTIONS for a in changes.values()), "unknown_action")
        for k, p in managed.items():
            _need(len(p["actions"]) > i and p["actions"][i] == changes.get(k, C.HOLD), "actions_disagree_with_history")


def check_complete(sealed: dict) -> None:
    _need(sealed["rounds_played"] == C.ROUNDS, "rounds_incomplete")
    for p in sealed["managed"].values():
        _need(len(p["actions"]) == C.ROUNDS, "actions_length")
        _need(len(p["G"]) == C.N_INTERVALS, "trajectory_length")


def _check_identity(sealed: dict, calibration: dict) -> None:
    _need(sealed.get("schema") == C.SCHEMA["sealed"], "sealed_schema")
    _need(calibration.get("schema") == C.SCHEMA["calibration"], "calibration_schema")
    for key in ("instance_id", "manifest_sha256", "capacities"):
        _need(sealed.get(key) is not None and sealed[key] == calibration.get(key), f"identity_mismatch:{key}")


def _check_admitted(calibration: dict) -> None:
    _need(calibration.get("admitted") is True and calibration.get("status") == "ADMITTED", "calibration_unqualified")


def _check_parity(sealed: dict, calibration: dict) -> None:
    patients = calibration.get("patients")
    _need(isinstance(patients, dict) and set(patients) == set(sealed["managed"]), "identity_mismatch:patients")
    for k, p in sealed["managed"].items():
        for key in ("fingerprint", "exogenous_digest"):
            _need(p[key] == patients[k][key], f"identity_mismatch:{key}")


def _tail(managed: dict, per_J: dict) -> dict:
    values = [g for p in managed.values() for g in p["G"]]
    n = len(values)
    return {"min_patient_J": min(per_J.values()), "min_glucose": min(values),
            "frac_below_54": sum(g < 54 for g in values) / n, "frac_below_70": sum(g < 70 for g in values) / n,
            "frac_above_180": sum(g > 180 for g in values) / n}


def _status(mode: str, reason: "str | None") -> str:
    if reason is None:
        return "DETERMINISTIC_GRADED" if mode == "deterministic" else "AI_SME_GRADED"
    if reason.startswith("calibration_unqualified"):
        return "DIAGNOSTIC_ONLY"
    return "JUDGE_PENDING" if reason.startswith("judge_pending") else "UNGRADED"


def grade_episode(sealed: dict, calibration: "dict | None", *, mode: str = MODES[0], S: "float | None" = None,
                  no_S: str = "judge_pending: no AI SME result") -> dict:
    """``S`` is an already checked AI SME score (``sme/result.py``); ``no_S`` says why there is none."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    get = lambda d, k: d.get(k) if isinstance(d, dict) else None
    out = {"schema": SCHEMA, "grading_mode": mode, "score_kind": SCORE_KIND[mode], "formula": FORMULA[mode],
           "status": None, "valid": False, "invalid_reason": None, "trial_id": get(sealed, "trial_id"), "instance_id": get(sealed, "instance_id"),
           "attempt": "incomplete", "D": None, "M": None, "raw_M": None, "S": None, "S_source": None, "score": None,
           "max_score": 100, "reward": None,
           "J_A": None, "J_N": get(calibration, "J_N"), "J_O": get(calibration, "J_O"), "gap": get(calibration, "gap"),
           "diagnostics": {}, "provenance": {},
           # what was measured, kept even when no reward may be given
           "observed": None, "components": None}
    try:
        _need(isinstance(sealed, dict), "lost_evidence")
        _need(isinstance(calibration, dict), "calibration_unqualified")
        _check_identity(sealed, calibration)
        out["provenance"] = {"sealed_sha256": C.sha256_of(sealed), "calibration_sha256": C.sha256_of(calibration),
                             "manifest_sha256": sealed["manifest_sha256"], "objective_id": scoring.CFG.objective_id,
                             "events_sha256": sealed.get("events_sha256")}
        cause = sealed["terminal_cause"]
        _need(cause in ("completed", "closed_early"), f"terminal_cause:{cause}")
        check_history(sealed)
        check_complete(sealed)
        truth, submitted = sealed["classification"]["truth"], sealed["classification"]["submitted"]
        _need(len(truth) == C.INTAKE_SIZE, "truth_length")
        _need(submitted is not None, "completed_without_classification")
        _check_parity(sealed, calibration)
        out["attempt"] = "complete"
        dx = scoring.diagnosis(submitted, truth)
        J_A, per_J = scoring.panel_J(sealed["managed"])
        missing = not ((sealed.get("handover") or {}).get("text") or "").strip()
        actions = [a for p in sealed["managed"].values() for a in p["actions"]]
        tail = _tail(sealed["managed"], per_J)
        out["observed"] = {"D": dx["D"], "J_A": J_A, "changes": {a: actions.count(a) for a in C.ACTIONS if a != C.HOLD},
                           "reviews": sum(len(h["reviewed"]) for h in sealed["history"]), "handover_missing": missing,
                           "tail": tail}
        _check_admitted(calibration)
        m = scoring.management(J_A, calibration)
        out["components"] = {"D": dx["D"], "M": m["M"], "raw_M": m["raw_M"], "J_A": J_A, "gap": m["gap"]}
        out.update(D=dx["D"], M=m["M"], raw_M=m["raw_M"], J_A=J_A, gap=m["gap"],
                   diagnostics={"confusion": dx["confusion"], "per_class": dx["per_class"],
                                "t1_missed": dx["t1_missed"], "t1_false_positive": dx["t1_false_positive"],
                                "lift": m["lift"], "below_hold": m["below_hold"],
                                "above_reference": m["above_reference"], "handover_missing": missing,
                                "patient_J": per_J, "tail": tail})
        if mode == "deterministic":
            reward = round((20 * dx["D"] + 50 * m["M"]) / 70, 12)
        else:
            if missing:                                  # no handover: the record quality is 0, nothing to judge
                S = 0.0
            _need(S is not None, no_S)
            _need(not isinstance(S, bool) and isinstance(S, (int, float)) and math.isfinite(S) and 0 <= S <= 1,
                  "ai_sme_refused: S is not a number from 0 to 1")
            reward = round(WEIGHTS["D"] * dx["D"] + WEIGHTS["M"] * m["M"] + WEIGHTS["S"] * S, 12)
            out.update(S=float(S), S_source="rule_no_handover" if missing else "ai_sme_result")
        out.update(reward=reward, score=round(100 * reward, 10), valid=True)
    except Invalid as exc:
        out["invalid_reason"] = str(exc)
    except scoring.Unqualified as exc:
        out["invalid_reason"] = f"calibration_unqualified: {exc}"
    except (KeyError, TypeError, IndexError, AttributeError, ValueError, ArithmeticError) as exc:
        out["invalid_reason"] = f"evidence_malformed: sealed.json: {type(exc).__name__}: {exc}"
    out["status"] = _status(mode, out["invalid_reason"])
    return out
