from __future__ import annotations

import copy
import sys

from . import init as _init
from .sim import run_episode
from wm.t0_adapter import adapter as _a

DIRECT, COND, OBS, BEH = "Directly consumed", "Used for conditioning", "Used for observation generation", "Used for behaviour generation"
RESERVED, UNSUP = "Reserved for future work", "Unsupported by the current physiology"
ROLES = (DIRECT, COND, OBS, BEH, RESERVED, UNSUP)

DECLARED = [
    ("C", "weight_kg", DIRECT, "BW (per-kg flux scaling); also caps SI via SI*Ipb<SG"),
    ("R0", "tdd_u", DIRECT, "basal_U_h = 0.5*TDD/24 and ICR = 500/TDD (heuristic rules in adapter.py)"),
    ("H0", "cgm_mean_mg_dl", COND, "Gb prior centre = 0.5*H0mean + 0.5*default, clipped [70,250]"),
    ("R0", "delivery_modality", COND, "eligibility gate only (pump/aid accepted; MDI refused); no parameter value"),
    ("R0", "tdd_u_per_kg", COND, "widens SI log-sd 0.35->0.45 (changes the theta draw, not the centre)"),
    ("C", "bmi_kg_m2", RESERVED, "only used to derive BW if weight_kg is missing (never in the T1D seeds)"),
    ("C", "height_m", RESERVED, "(adapter reads height_cm, which the seeds do not carry) fallback for BW only"),
    ("C", "bsa_m2", UNSUP, "no body-surface term in the physiology"),
    ("C", "age_years", UNSUP, "no age dependence in the physiology"),
    ("C", "sex", UNSUP, "no sex dependence in the physiology"),
    ("C", "hba1c_percent", UNSUP, "unavailable in 100% of T1D seeds; no HbA1c term"),
    ("C", "c_peptide_nmol_l", UNSUP, "unavailable; world has no endogenous insulin secretion"),
    ("C", "duration_years", UNSUP, "unavailable (withheld 100%); no disease-duration term"),
    ("C", "age_at_diagnosis_years", UNSUP, "unavailable; no term"),
    ("H0", "cgm_sd_mg_dl", RESERVED, "recorded for the h0_mismatch diagnostic only; not conditioned on"),
    ("H0", "cgm_cv", RESERVED, "recorded for the h0_mismatch diagnostic only"),
    ("H0", "cgm_tir_70_180", RESERVED, "recorded for the h0_mismatch diagnostic only"),
    ("H0", "cgm_tbr_70", RESERVED, "recorded for the h0_mismatch diagnostic only"),
    ("H0", "cgm_tbr_54", RESERVED, "not read by the adapter"),
    ("H0", "cgm_tar_180", RESERVED, "not read by the adapter"),
    ("H0", "cgm_tar_250", RESERVED, "not read by the adapter"),
    ("H0", "cgm_active_fraction", RESERVED, "sensor coverage is a fixed SensorParams, not the patient's"),
    ("H0", "gmi_percent", RESERVED, "estimated field, excluded_from_conditioning by T0Q envelope"),
]
SLOTS = {
    "S0.glucose_mg_dl": "produced by the env's seeded warm-up (not injected)",
    "S0.insulin_on_board_u": "produced by warm-up", "S0.carbs_on_board_g": "produced by warm-up",
    "S0.plasma_insulin_pmol_l": "produced by warm-up", "S0.basal_rate_u_h": "from R0.tdd_u rule",
    "S0.last_meal_offset_days": "no env term (meals are an exogenous builtin process)",
    "S0.last_bolus_offset_days": "no env term",
    "theta.insulin_sensitivity_mg_dl_per_u": "SI: seeded draw around an admissibility-capped default",
    "theta.carb_ratio_g_per_u": "ICR from R0.tdd_u rule", "theta.insulin_action_time_h": "fixed engine constants (ka2/kd)",
    "theta.carb_absorption_time_h": "kabs: seeded draw (sd 0.30), not identified from the seed",
    "theta.endogenous_glucose_production_mg_dl_h": "UNSUPPORTED (folded into SG*Gb)",
    "theta.renal_glucose_threshold_mg_dl": "UNSUPPORTED (no renal term)",
    "theta.beta_cell_function_fraction": "UNSUPPORTED (no endogenous secretion)",
}


def reseal(seed: dict) -> dict:
    s = copy.deepcopy(seed)
    s["meta"]["digest"] = _a._loader_seed_digest(s) if hasattr(_a, "_loader_seed_digest") else _loader().seed_digest(s)
    return s


def _loader():
    import importlib
    wd = str(_a.PINNED_PACKAGE / "world")
    if wd not in sys.path:
        sys.path.insert(0, wd)
    return importlib.import_module("loader")


PRESENCE_ONLY = {"tdd_u_per_kg"}


def perturb(seed: dict, group: str, name: str) -> dict | None:
    s = copy.deepcopy(seed)
    f = s[group][name]
    v = f.get("value")
    if name in PRESENCE_ONLY and f.get("availability") == "available":
        f.update(availability="unavailable", value=None, missing_reason="failed_validation")
        return reseal(s)
    if f.get("availability") != "available" or v is None:
        return None
    if name == "sex":
        f["value"] = "male" if v == "female" else "female"
    elif name == "delivery_modality":
        f["value"] = "pump"
    elif isinstance(v, (int, float)):
        nv = v * 1.15
        f["value"] = min(nv, 1.0) if f.get("unit") == "fraction" and v <= 1.0 and nv > 1.0 else (nv if v else v + 0.05)
        if f["value"] == v:
            f["value"] = v * 0.85
    return reseal(s)


def _signature(patient, run_seed=11, blocks=8):
    r = run_episode(patient, run_seed, 0, n_blocks=blocks)
    ins = float((r["basal_U"].sum() + r["bolus_U"].sum()) / (len(r["G"]) * 5 / 1440.0))
    return r["traj_sha"], r["reward_total"], float(r["G"].mean()), ins


def measure(seed: dict, receipt: dict, *, theta_seed=0) -> list[dict]:
    base = _init.initialise_patient(seed, receipt, theta_seed=theta_seed)
    base_sig = _signature(base)
    rows = []
    for group, name, role, mech in DECLARED:
        row = {"group": group, "field": name, "declared_role": role, "mechanism": mech}
        ps = perturb(seed, group, name)
        if ps is None:
            row.update(measured="not_measurable_unavailable_in_seed", world_seed_changed=None, episode_changed=None)
            rows.append(row)
            continue
        try:
            p = _init.initialise_patient(ps, receipt, theta_seed=theta_seed)
        except Exception as e:
            row.update(measured=f"refused:{type(e).__name__}", world_seed_changed=None, episode_changed=None,
                       refusal=str(e)[:160])
            rows.append(row)
            continue
        ws_changed = dict(p.world_seed) != dict(base.world_seed)
        sig = _signature(p)
        ep_changed = sig[:2] != base_sig[:2]
        row.update(measured="changed" if ep_changed else "no_effect", world_seed_changed=ws_changed,
                   episode_changed=ep_changed, d_meanG_mg_dl=round(sig[2] - base_sig[2], 4),
                   d_insulin_pct=round(100 * (sig[3] / base_sig[3] - 1), 3))
        rows.append(row)
    return rows


def classify(rows: list[dict]) -> dict:
    counts = {r: 0 for r in ROLES}
    contradictions, consumed = [], []
    for r in rows:
        counts[r["declared_role"]] += 1
        m = r["measured"]
        affects = m == "changed"
        should = r["declared_role"] in (DIRECT, COND, OBS, BEH)
        if r["declared_role"] == COND and r["field"] == "delivery_modality":
            should = False
            if m.startswith("refused") or m == "no_effect" or affects:
                continue
        if m.startswith("refused") or m.startswith("not_measurable"):
            continue
        if affects != should:
            contradictions.append({"field": f"{r['group']}.{r['field']}", "declared": r["declared_role"],
                                   "measured": m})
        if affects:
            consumed.append(f"{r['group']}.{r['field']}")
    return {"n_attributes": len(rows), "declared_counts": counts, "measured_consumed": consumed,
            "n_measured_consumed": len(consumed), "n_not_consumed": len(rows) - len(consumed),
            "contradictions": contradictions}


def attribute_table(pool, n: int = 6) -> dict:
    import numpy as np
    per = [measure(it["seed"], it["receipt"]) for it in pool[:n]]
    rows = []
    for j, r in enumerate(per[0]):
        ms = [p[j]["measured"] for p in per]
        rows.append({**{k: r[k] for k in ("group", "field", "declared_role", "mechanism")},
                     "consumed_in": sum(m == "changed" for m in ms), "n_seeds": n,
                     "measurable_in": sum(not m.startswith(("not_measurable", "refused")) for m in ms),
                     "mean_d_meanG_mg_dl": float(np.mean([p[j].get("d_meanG_mg_dl") or 0 for p in per])),
                     "mean_d_insulin_pct": float(np.mean([p[j].get("d_insulin_pct") or 0 for p in per]))})
    reach = [f"{r['group']}.{r['field']}" for r in rows if r["consumed_in"] == r["n_seeds"]]
    declared = {k: sum(r["declared_role"] == k for r in rows) for k in ROLES}
    summary = {"n_input_attributes": len(rows), "n_reach_simulated_patient": len(reach), "reach": reach,
               "n_do_not_reach": len(rows) - len(reach),
               "n_unavailable_so_unmeasurable": sum(r["measurable_in"] == 0 for r in rows),
               "declared_role_counts": declared, "n_initialisation_slots_listed_by_seed": len(SLOTS),
               "slot_notes": SLOTS,
               "contradictions_declared_vs_measured": [
                   f"{r['group']}.{r['field']}" for r in rows
                   if (r["consumed_in"] == r["n_seeds"]) != (r["declared_role"] in (DIRECT, OBS, BEH)
                                                              or (r["declared_role"] == COND and r["field"] != "delivery_modality"))
                   and r["measurable_in"] > 0]}
    return {"summary": summary, "rows": rows}
