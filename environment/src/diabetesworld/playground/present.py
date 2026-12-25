"""Native values -> public schema objects, through explicit allowlists. Pure functions, no simulator import."""
from __future__ import annotations

import hashlib
import math
from typing import Optional

from diabetesworld.playground.schemas import (ActionAvailability, BlockSummary, ChartField, ChartGroup, Clock, Condition, Current,
                             Decision, DiagnosisOption, LabOption, LabResult, Setting, TreatmentHistory, Trend)

BLOCK_MIN, SAMPLES, DECISIONS, STALE_MIN = 720, 144, 28, 15

ACTIONS = {  # name -> (label, axis), in display order
    "MAINTAIN": ("Keep settings", "hold"), "BASAL_UP": ("Increase basal", "basal"),
    "BASAL_DOWN": ("Decrease basal", "basal"), "MEAL_COVER_UP": ("Increase meal coverage", "meal"),
    "MEAL_COVER_DOWN": ("Decrease meal coverage", "meal")}
STRATEGY_TITLES = {
    "maintain": "Keep settings", "basal_up": "Always request higher basal",
    "basal_down": "Always request lower basal", "meal_up": "Always request more meal coverage",
    "meal_down": "Always request less meal coverage", "mixed": "Alternate basal and meal increases",
    "random": "Seeded random requests"}
STANDARD = "standard"       # every other `scenario` value of a stored case is a designed test condition
DESIGNED = "A designed test condition, not a record of real events."

_PERCENT = "percent"
# key -> (group, label, decimals or value map or _PERCENT)
_FIELDS = {
    "age_years": ("baseline", "Age", 0),
    "sex": ("baseline", "Sex", {"female": "Female", "male": "Male"}),
    "height_m": ("baseline", "Height", 2),
    "weight_kg": ("baseline", "Weight", 1),
    "bmi_kg_m2": ("baseline", "BMI", 1),
    "age_at_diagnosis_years": ("baseline", "Age at diagnosis", 0),
    "duration_years": ("baseline", "Diabetes duration", 0),
    "systolic_bp_mm_hg": ("baseline", "Systolic blood pressure", 0),
    "diastolic_bp_mm_hg": ("baseline", "Diastolic blood pressure", 0),
    "cgm_mean_mg_dl": ("prior_glucose", "Mean glucose", 0),
    "cgm_sd_mg_dl": ("prior_glucose", "Standard deviation", 0),
    "cgm_cv": ("prior_glucose", "Variability (CV)", _PERCENT),
    "cgm_tir_70_180": ("prior_glucose", "Time 70-180 mg/dL", _PERCENT),
    "cgm_tbr_70": ("prior_glucose", "Time below 70 mg/dL", _PERCENT),
    "cgm_tbr_54": ("prior_glucose", "Time below 54 mg/dL", _PERCENT),
    "cgm_tar_180": ("prior_glucose", "Time above 180 mg/dL", _PERCENT),
    "cgm_tar_250": ("prior_glucose", "Time above 250 mg/dL", _PERCENT),
    "gmi_percent": ("prior_glucose", "GMI (from mean glucose)", 1),
    "cgm_active_fraction": ("prior_glucose", "Sensor active", _PERCENT),
    "delivery_modality": ("treatment", "Insulin delivery",
                          {"aid": "Automated insulin delivery (AID)", "pump": "Insulin pump",
                           "mdi": "Multiple daily injections", "none": "None", "oral_only": "Oral agents only"}),
    "tdd_u": ("treatment", "Total daily insulin", 0),
    "tdd_u_per_kg": ("treatment", "Daily insulin per kg", 2),
    "insulin_use": ("treatment", "Insulin use", {"yes": "Yes", "no": "No", "unknown": "Unknown"}),
    "oral_agent_use": ("treatment", "Oral agent use", {"yes": "Yes", "no": "No", "unknown": "Unknown"}),
}
_GROUPS = {
    "baseline": ("Baseline", None),
    "prior_glucose": ("Prior glucose summary", "Summary of the period before this run. No earlier curve is available."),
    "treatment": ("Treatment at baseline", None)}
_UNITS = {"kg/m2": "kg/m²"}
INTAKE_FIELDS = ("age_years", "sex", "height_m", "weight_kg", "bmi_kg_m2")
LABS = {  # native name -> (group, label, hint, decimals, featured), in display order; anything else is never offered
    "hba1c_percent": ("Glucose", "HbA1c", "longer-term glucose marker", 1, True),
    "fasting_glucose_mg_dl": ("Glucose", "Fasting glucose", "glucose after an overnight fast", 0, True),
    "creatinine_mg_dl": ("Kidney and metabolic", "Creatinine", "kidney function marker", 2, True),
    "serum_glucose_mg_dl": ("Glucose", "Serum glucose", "glucose in a blood sample", 0, False),
    "fasting_insulin_pmol_l": ("Glucose", "Fasting insulin", "measured after an overnight fast", 0, False),
    "egfr_ml_min_1_73m2": ("Kidney and metabolic", "eGFR", "estimated kidney filtration", 0, False),
    "bun_mg_dl": ("Kidney and metabolic", "Urea nitrogen (BUN)", "kidney and protein marker", 0, False),
    "uric_acid_mg_dl": ("Kidney and metabolic", "Uric acid", "metabolic marker", 1, False),
    "total_cholesterol_mg_dl": ("Lipids", "Total cholesterol", None, 0, False),
    "ldl_mg_dl": ("Lipids", "LDL cholesterol", None, 0, False),
    "hdl_mg_dl": ("Lipids", "HDL cholesterol", None, 0, False),
    "non_hdl_mg_dl": ("Lipids", "Non-HDL cholesterol", None, 0, False),
    "triglycerides_mg_dl": ("Lipids", "Triglycerides", None, 0, False)}
DIAGNOSES = {"type_1": "Type 1 diabetes", "type_2": "Type 2 diabetes", "prediabetes": "Prediabetes",
             "no_diabetes": "No diabetes"}
OPTIONS = [DiagnosisOption(key=k, label=label) for k, label in DIAGNOSES.items()]
DISCLOSURE = ["Matching the label is a practice step, not a diagnostic score."]
ASSESSMENT_ONLY = ("There is no management episode for this patient: the simulator offers treatment "
                   "for Type 1 cases only.")
MATCHED = "Correct. Your answer matches the synthetic case."
NOT_MATCHED = "That does not match this case. Review your results or choose a different answer."


def display_id(case_id: str) -> str:
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    n = int.from_bytes(hashlib.sha256(case_id.encode()).digest()[:4], "big")
    return "DW-" + "".join(alphabet[(n >> (5 * i)) & 31] for i in range(4))


def num(x) -> Optional[float]:
    return float(x) if x is not None and math.isfinite(x) else None


def _show(value, unit, how) -> str:
    if value is None:
        return "Not available"
    if isinstance(how, dict):
        return how.get(value, str(value))
    if how is _PERCENT:
        return f"{100 * value:.0f}%"
    text = f"{value:.{how}f}"
    return text + "%" if unit == "%" else f"{text} {_UNITS.get(unit, unit)}" if unit else text


def chart(baseline: dict) -> list[ChartGroup]:
    groups: dict[str, list[ChartField]] = {k: [] for k in _GROUPS}
    for key, (group, label, how) in _FIELDS.items():
        f = baseline.get(key)
        if f is None:
            continue
        v = f.get("value")
        v = v if isinstance(v, str) else num(v)
        groups[group].append(ChartField(key=key, label=label, value=v, unit=f.get("unit"), timing=f.get("timing"),
                                        display=_show(v, f.get("unit"), how)))
    return [ChartGroup(key=k, title=t, note=note, fields=groups[k]) for k, (t, note) in _GROUPS.items() if groups[k]]


def patient(groups: list[dict]) -> list[ChartField]:
    """The five fields a visitor may see before the diagnosis, from the stored chart, without timing."""
    have = {f["key"]: f for g in groups if g["key"] == "baseline" for f in g["fields"]}
    return [ChartField(**{**have[k], "timing": None}) if k in have
            else ChartField(key=k, label=_FIELDS[k][1], display="Not available") for k in INTAKE_FIELDS]


def headline(groups: list[dict]) -> str:
    age, sex = patient(groups)[:2]
    parts = [None if age.value is None else f"{age.value:.0f} years", None if sex.value is None else sex.display]
    return " / ".join(p for p in parts if p) or "Synthetic patient"


def lab_options(offered: list[str], done: list[str]) -> list[LabOption]:
    return [LabOption(key=k, group=group, label=label, hint=hint, featured=featured)
            for k, (group, label, hint, _, featured) in LABS.items() if k in offered and k not in done]


def lab_result(key: str, got: dict) -> LabResult:
    group, label, _, decimals, _ = LABS[key]
    if not got["available"]:
        return LabResult(key=key, label=label, group=group, state="unavailable", display="Unavailable for this patient")
    unit = _UNITS.get(got["unit"], got["unit"])
    return LabResult(key=key, label=label, group=group, state="returned", value=got["value"], unit=unit,
                     display=f"{got['value']:.{decimals}f} {unit or ''}".rstrip(), estimated=got["estimated"],
                     provenance="Synthetic result · model-estimated" if got["estimated"] else "Synthetic result")


def reason(native: str) -> str:
    """The simulator prefixes its reasons with an internal code word; people see the sentence only."""
    head, _, tail = str(native).partition(": ")
    text = tail if tail and " " not in head else str(native)
    return text[:1].upper() + text[1:]


def setting(r: dict) -> Setting:
    return Setting(basal_level=r["basal_level"], meal_cover_level=r["meal_cover_level"],
                   basal_U_h=r["basal_U_h"], icr_g_per_U=r["icr_g_per_U"])


def summary(s: dict) -> BlockSummary:
    return BlockSummary(**{k: num(s[k]) for k in ("mean", "min", "max", "tir", "tbr", "tar")},
                        n_obs=s["n_obs"], coverage=s["coverage_frac"])


def current(obs: dict) -> Current:
    flags, t, h = obs["support_flags"], obs["trend_qualified"], obs["treatment_history"]
    age = flags["cgm_last_age_min"]
    return Current(
        cgm_last=num(obs["cgm_last"]), cgm_last_age_min=age,
        stale=obs["cgm_last"] is None or age is None or age > STALE_MIN,
        trend=Trend(label=t["label"], confidence=t["confidence"], slope_mgdl_per_min=num(t.get("slope_mgdl_per_min"))),
        obs_source=flags["obs_source"], coverage_low=flags["coverage_low"], regimen=setting(obs["regimen"]),
        actions=[ActionAvailability(action=a, label=label, axis=axis, valid=o["valid"], effective=o["effective"],
                                    reason=reason(o["reason"]))
                 for a, (label, axis) in ACTIONS.items() for o in (obs["available_actions"][a],)],
        treatment=TreatmentHistory(**{k: h[k] for k in TreatmentHistory.model_fields}))


def clock(native: dict, done: int, complete: bool) -> Clock:
    minutes = round(native["hour"] * 60)
    label = ("14 days complete · 28/28" if complete
             else f"Day {native['day'] + 1} · {minutes // 60:02d}:{minutes % 60:02d}")
    return Clock(t_min=native["t_min"], day=native["day"], hour=native["hour"], decisions_done=done,
                 complete=complete, label=label)


def note(summary_now: dict, previous: Optional[dict]) -> Optional[str]:
    """Measured change against the preceding committed block; both need coverage >= 0.7. Never causal."""
    if previous is None or min(summary_now["coverage"], previous["coverage"]) < 0.7:
        return None
    m1, m2 = round(previous["mean"]), round(summary_now["mean"])
    change = "unchanged" if m1 == m2 else f"{'up' if m2 > m1 else 'down'} {abs(m2 - m1)} mg/dL"
    coverage = math.floor(100 * min(summary_now["coverage"], previous["coverage"]))
    return f"Mean sensor glucose {change} versus the previous 12 hours ({m1} to {m2}, coverage {coverage}%)."


def decision(step: dict) -> Decision:
    r = step["record"]
    return Decision(
        turn=step["turn"], t_start_min=BLOCK_MIN * (step["turn"] - 1), requested_action=step["requested_action"],
        origin=step["origin"], applied_status=step["applied_status"], cap_hit=step["cap_hit"], no_op=r["no_op"],
        boundary_reached=r["boundary_reached"], within_catalogue=r["proposed_setting"]["within_catalogue"],
        reason=reason(r["reason"]), previous=setting(r["previous_setting"]), applied=setting(r["applied_setting"]),
        proposed_basal_level=r["proposed_setting"]["basal_level"],
        proposed_meal_cover_level=r["proposed_setting"]["meal_cover_level"],
        effective_basal_levels=r["effective_change"]["basal_levels"],
        effective_meal_cover_levels=r["effective_change"]["meal_cover_levels"], note=step.get("note"))


def condition(kind: str, difficulty: Optional[str] = None) -> Condition:
    if kind == STANDARD:
        return Condition(kind=kind, label="Standard conditions")
    label = " ".join(w.upper() if len(w) == 1 else w for w in kind.replace("_", "-").split("-"))
    return Condition(kind=kind, label=label[:1].upper() + label[1:], difficulty=difficulty, note=DESIGNED)
