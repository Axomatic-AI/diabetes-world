"""Numeric grading: D (diagnosis), M (management lift), patient/panel J, admission. Pure NumPy, no I/O."""
from __future__ import annotations

import math

import numpy as np
from dw_grader_v2.config import V2Config
from dw_grader_v2.kernel import score_episode

import ward_common as C

V2_OBJECTIVE_ID = "v2-16fb044872a2"         # V2Config(lam_L=0.0, lam_H=0.0), gauss tail, eps 0.00025
MIN_PANEL_GAP = 0.020
FLOAT_TOL = 1e-12

CFG = V2Config(lam_L=0.0, lam_H=0.0)
if CFG.objective_id != V2_OBJECTIVE_ID:
    raise ImportError(f"V2 objective id is {CFG.objective_id}, the frozen contract says {V2_OBJECTIVE_ID}")

BOUNDARIES = C.N_INTERVALS + 1
NEAR_TIE_FRACTION = 0.10      # diagnostic only: greedy beats blind by at most this share of the gap


class Unqualified(ValueError):
    """The panel has no admitted calibration, so no management score exists."""


def patient_J(G0, G) -> float:
    """J of one complete course: G0 then 4,032 five-minute endpoints, true glucose in mg/dL."""
    try:
        boundaries = np.asarray([G0, *G])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"glucose course is not a flat sequence: {exc}") from None
    if boundaries.shape != (BOUNDARIES,):
        raise ValueError(f"need exactly {BOUNDARIES} glucose boundaries, got shape {boundaries.shape}")
    out = score_episode(boundaries, cfg=CFG)          # refuses nonfinite, non-positive and mmol/L-looking input
    J = float(out["J"])
    if len(out["r"]) != CFG.n_blocks or not math.isfinite(J) or abs(math.fsum(out["r"]) / CFG.n_blocks - J) > FLOAT_TOL:
        raise ValueError("episode J does not equal the mean of its block rewards")
    return J


def panel_J(sealed_managed: dict) -> tuple[float, dict]:
    """Unweighted mean of the 20 patient J values. Ratios are never averaged."""
    if len(sealed_managed) != C.MANAGED_SIZE:
        raise ValueError(f"need exactly {C.MANAGED_SIZE} managed patients, got {len(sealed_managed)}")
    per = {k: patient_J(sealed_managed[k]["G0"], sealed_managed[k]["G"]) for k in sorted(sealed_managed)}
    return math.fsum(per.values()) / C.MANAGED_SIZE, per


def diagnosis(submitted: dict, truth: dict) -> dict:
    if not isinstance(submitted, dict) or not isinstance(truth, dict) or len(truth) != C.INTAKE_SIZE:
        raise ValueError(f"truth and submission must map ids to labels, {C.INTAKE_SIZE} of them")
    if set(submitted) != set(truth):
        raise ValueError(f"submitted ids differ: missing {sorted(set(truth) - set(submitted))}, "
                         f"extra {sorted(set(submitted) - set(truth))}")
    index = {label: i for i, label in enumerate(C.LABELS)}
    confusion = [[0] * 4 for _ in C.LABELS]            # rows: truth, columns: submitted, both in LABELS order
    for k in sorted(truth):
        if truth[k] not in index or submitted[k] not in index:
            raise ValueError(f"unknown label for {k}")
        confusion[index[truth[k]]][index[submitted[k]]] += 1
    correct = sum(confusion[i][i] for i in range(4))
    per_class = {label: {"n": sum(confusion[i]), "correct": confusion[i][i],
                         "predicted": sum(row[i] for row in confusion)} for label, i in index.items()}
    t1 = index["type_1"]
    return {"D": correct / C.INTAKE_SIZE, "correct": correct, "confusion": confusion, "per_class": per_class,
            "t1_missed": sum(confusion[t1]) - confusion[t1][t1],
            "t1_false_positive": sum(row[t1] for row in confusion) - confusion[t1][t1]}


def _finite(**values) -> None:
    for name, x in values.items():
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
            raise ValueError(f"{name} must be a finite number, got {x!r}")


def admit(J_N, J_O, J_blind, replay_ok, exogenous_parity, min_gap=MIN_PANEL_GAP, tol=FLOAT_TOL) -> dict:
    _finite(J_N=J_N, J_O=J_O, J_blind=J_blind)
    gap = J_O - J_N
    reasons = []
    if not replay_ok:
        reasons.append("replay_invalid")
    if not exogenous_parity:
        reasons.append("external_events_differ")
    if not gap >= min_gap - tol:
        reasons.append("gap_below_minimum")
    if not J_O - J_blind > tol:
        reasons.append("greedy_not_better_than_blind")
    admitted = not reasons
    return {"admitted": admitted, "status": "ADMITTED" if admitted else "CALIBRATION_BLOCKED", "reasons": reasons,
            "gap": gap, "blind_share": (J_blind - J_N) / gap if gap > tol else None,
            "near_tie": bool(gap > tol and J_O - J_blind <= NEAR_TIE_FRACTION * gap)}


def management(J_A, calibration: dict) -> dict:
    """M = clip((J_A - J_N) / gap, 0, 1) on an admitted calibration only. Rounded to the declared 1e-12."""
    if not isinstance(calibration, dict) or calibration.get("admitted") is not True \
            or calibration.get("status") != "ADMITTED":
        raise Unqualified("calibration is not admitted")
    if calibration.get("objective_id") != CFG.objective_id:
        raise Unqualified("calibration was made with another objective")
    J_N, J_O = calibration.get("J_N"), calibration.get("J_O")
    _finite(J_A=J_A, J_N=J_N, J_O=J_O)
    gap = J_O - J_N
    if not gap >= MIN_PANEL_GAP - FLOAT_TOL or abs(gap - calibration.get("gap", gap)) > FLOAT_TOL:
        raise Unqualified(f"calibration gap {gap!r} is inconsistent or below the minimum")
    lift = J_A - J_N
    raw = round(lift / gap, 12) + 0.0
    return {"M": min(1.0, max(0.0, raw)), "raw_M": raw, "lift": lift, "gap": gap,
            "below_hold": J_A < J_N - FLOAT_TOL, "above_reference": J_A > J_O + FLOAT_TOL}
