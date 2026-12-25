from __future__ import annotations

import functools
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from wm import paths
from wm.t0_adapter import adapter as _a
from wm.t0_adapter.adapter import (BindPolicy, SeedPinError, SeedUnsupported, T0Binding,
                                   PINNED_PACKAGE, PINNED_RELEASE_ID)

RELEASE_ID = "rel-t0q-20261221T104312Z"
RELEASE_NAME = "t0q-d4ff3dc9d2a522c1"
TREE_DIGEST = "d4ff3dc9d2a522c151c9ed7f5fc0fbbe8b8da8e84b77c76506bd3d2330e5f754"
CODE_DIGEST = "bef5444289012c7ab5eaea24d314da8eb91dce86ba92e9089dcb0e0f8ca5003f"
POLICY_VERSION = "t0q.policy.v1"
T0Q_PACKAGE = paths.T0Q_PACKAGE
GOD_REPORT = T0Q_PACKAGE / "GOD_REPORT_T0Q.md"
RECEIPT_SCHEMA = "wm.t0q_binding_receipt.v1"

ACCEPTED_STATUS = ("ELIGIBLE", "ELIGIBLE_LIMITED")

T0Q_POLICY = BindPolicy(
    release_id=RELEASE_ID,
    modalities=("aid", "pump", "closed_loop", "hybrid_closed_loop", "sensor_augmented_pump"),
    modality_bases=("at_index", "undated_baseline"),
    tdd_bases=("window_ending_at_index", "undated_baseline"),
    record_missing_h0=True,
)

_USED_FIELDS = ("weight_kg", "bmi_kg_m2", "height_cm", "tdd_u", "tdd_u_per_kg", "cgm_mean_mg_dl",
                "delivery_modality")

PERMITTED_USES = (
    "initialization_of_simulated_patient",
    "scenario_generation",
    "stress_testing",
    "interface_and_pipeline_testing",
)
PROHIBITED_USES = (
    "independent_treatment_effect_evidence",
    "calibration_target_or_calibration_data",
    "world_model_acceptance_gate_evidence",
    "independent_statistical_validation_substitute",
    "clinical_dosing_guidance",
    "confirmed_diagnosis_or_subtype_claim",
    "population_prevalence_or_representativeness_claim",
    "real_patient_identity_or_re-identification",
)
USE_STATEMENT = ("Synthetic patients are NEVER independent treatment-effect evidence. They are for "
                 "initialization, scenario generation and stress testing only. Calibration uses real "
                 "temporal data. Independent statistical validation and every world-model acceptance "
                 "gate are unchanged and are not satisfied by anything in this receipt.")


def _q(id_, title, applies, quote, source, numbers, consequence):
    return {"id": id_, "title": title, "applies_to_classes": applies, "quote": quote,
            "source": source, "numbers": numbers, "consequence_for_wm": consequence}


QUALIFICATIONS: tuple[dict, ...] = (
    _q("MISSING_DISEASE_DURATION", "Disease duration is missing in every draw",
       ["type_1", "type_2", "prediabetes", "no_diabetes"],
       "always withheld (100%) against about 6.5% missing in real data",
       "GOD_REPORT_T0Q.md line 31 (C14); table lines 386-387",
       {"duration_years_missing_synthetic": 1.00, "duration_years_missing_real": 0.064,
        "age_at_diagnosis_missing_synthetic": 1.00, "age_at_diagnosis_missing_real": 0.068,
        "verdict": "FAIL (same in V1)"},
       "C.duration_years and C.age_at_diagnosis_years are unavailable. Nothing may be inferred "
       "from them (not beta-cell function, not insulin sensitivity) and no duration-stratified "
       "scenario is supported. The missing value is NOT filled."),
    _q("T1D_SUBGROUP_GLUCOSE_DISCREPANCY", "T1D glucose summaries differ from real data by modality",
       ["type_1"],
       "aid 147.5 syn (n 184) vs 141.0 real (n 676); pump 163.6 (n 15) vs 161.5 (n 58); "
       "mdi 113.7 (n 1) vs 161.1 (n 3)",
       "GOD_REPORT_T0Q.md line 399 (mean CGM by modality); C01 row line 384; MDI line 452",
       {"aid_mg_dl": {"synthetic": 147.5, "real": 141.0, "n_syn": 184, "n_real": 676},
        "pump_mg_dl": {"synthetic": 163.6, "real": 161.5, "n_syn": 15, "n_real": 58},
        "mdi_mg_dl": {"synthetic": 113.7, "real": 161.1, "n_syn": 1, "n_real": 3},
        "C01_mean_cgm_mg_dl": {"synthetic": 154.0, "real": 151.6, "verdict": "INCONCLUSIVE"},
        "mdi_share_synthetic": "1 of 200"},
       "H0.cgm_mean is a prior CENTRE for Gb only (50% shrunk to the population default) and is "
       "never an instantaneous reading. Absolute glycaemic levels carry this caveat. MDI is "
       "effectively absent from the synthetic population and is refused by the T1D gate; the "
       "MDI stratum has no real-supported coverage."),
    _q("T2D_HIGH_GLUCOSE_OVERREPRESENTATION", "Type 2 (proxy) high-glucose tail is over-represented",
       ["type_2"],
       "14.0% synthetic against 4.6% real (n = 210), a gap of +9.4 pp",
       "GOD_REPORT_T0Q.md line 28 (Q08, serum glucose >= 250 mg/dL); calibration not adopted line 449",
       {"share_ge_250_synthetic_pct": 14.0, "share_ge_250_real_pct": 4.6, "gap_pp": 9.4,
        "real_n": 210, "tail_over_IQR_error": 2.81, "tail_over_IQR_ceiling": 0.25,
        "ge_300_gap_pp": 7.1, "verdict": "gap not improved vs V1; refit owner-gated"},
       "T2D is proxy-qualified and EXPERIMENTAL and is routed away from the T1D world. Any T2D "
       "stress scenario drawn from this population over-samples severe hyperglycaemia and must "
       "not be read as prevalence or as a realistic case mix."),
    _q("WEAK_RENAL_MARKER_DEPENDENCE", "BUN-creatinine dependence in the high-glucose tail is too weak",
       ["type_2"],
       "the BUN–creatinine correlation is 0.33–0.35 against 0.74 real",
       "GOD_REPORT_T0Q.md line 29; table line 392",
       {"spearman_tail_ge_250_synthetic": [0.33, 0.35], "spearman_tail_real": 0.74,
        "spearman_overall_synthetic": 0.58, "spearman_overall_real": 0.50},
       "Renal markers are not jointly realistic in the glucose tail. The T1D world has NO renal "
       "clearance term and refuses theta.renal_glucose_threshold_mg_dl for that reason; renal "
       "markers must not be used to infer any renal parameter or CKD-dependent behaviour."),
    _q("PREDIABETES_HDL_DISCREPANCY", "Prediabetes HDL cholesterol regressed against real data",
       ["prediabetes"],
       "KS 0.147 against a 0.10 tolerance. Probably caused by retry selection; not yet tested.",
       "GOD_REPORT_T0Q.md line 32 and section 4.6 (lines 417-423)",
       {"C27_HDL_KS": 0.147, "tolerance": 0.10, "W1_over_IQR": 0.184, "W1_tolerance": 0.15,
        "tail_over_IQR_t0q": 0.541, "tail_over_IQR_v1": 0.169, "tail_tolerance": 0.25,
        "cause_status": "attributed to retry selection, UNTESTED", "fresh_attempts_per_draw": 2.93},
       "Prediabetes is routed away from the T1D world (no regimen, no CGM history). HDL and "
       "anything lipid-dependent must not be treated as realistic for prediabetes."),
)

CONTEXT_QUALIFICATIONS: tuple[dict, ...] = (
    _q("EVIDENCE_IS_DEVELOPMENT_COMPARISON_ONLY", "Distribution verdicts are not powered",
       ["type_1", "type_2", "prediabetes", "no_diabetes"],
       "t0q is a quality and label layer with no refit by mandate. Draw values are unchanged",
       "GOD_REPORT_T0Q.md section 4.4; shortfall 1 and 2 (section 4.8)",
       {"n_per_class": 150, "target_per_class": 1000, "class_verdicts": "all INCONCLUSIVE"},
       "T0Q clinical values are identical to V1. Using T0Q does not improve realism; it improves "
       "label quality."),
)

_POPULATION_NOTES = {
    "type_1": "source-supported label; the primary supported population",
    "type_2": "PROXY label (survey self-report); experimental; never a confirmed subtype",
    "prediabetes": "PROXY label (threshold phenotype); out of scope for the T1D world",
    "no_diabetes": "SCREEN-NEGATIVE only; never a confirmed absence of diabetes",
}


class T0QRouted(SeedUnsupported):
    def __init__(self, message: str, *, code: str, route: str, receipt: dict):
        super().__init__(message)
        self.code, self.route, self.receipt = code, route, receipt


@dataclass
class T0QSeed:
    seed: dict
    envelope: dict | None
    qualification_status: str | None = None
    eligible_uses: list[str] | None = None
    corrections: list[dict] | None = None
    source: str = "unspecified"

    @classmethod
    def from_draw_receipt(cls, seed: dict, receipt: dict, source: str = "fresh_local_generation"):
        q = receipt.get("qualification") or {}
        return cls(seed=seed, envelope=q.get("envelope"), qualification_status=q.get("status"),
                   eligible_uses=q.get("eligible_uses"), corrections=q.get("corrections"),
                   source=source)

    @classmethod
    def from_envelope_json(cls, seed: dict, envelope_json: str | dict, source: str = "cohort_row"):
        env = json.loads(envelope_json) if isinstance(envelope_json, (str, bytes)) else envelope_json
        return cls(seed=seed, envelope=env, source=source)


def _canon(x: Any) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)


def envelope_digest(envelope: dict) -> str:
    return hashlib.sha256(_canon(envelope).encode()).hexdigest()


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _release_sums() -> dict[str, str]:
    out = {}
    for ln in (T0Q_PACKAGE / "generator" / "RELEASE_SHA256SUMS").read_text().splitlines():
        if ln.strip():
            h, p = ln.split(None, 1)
            out[p.strip().lstrip("*")] = h
    return out


@functools.lru_cache(maxsize=1)
def verify_pin() -> str:
    for d, var in ((T0Q_PACKAGE, "DG_T0Q_PACKAGE"), (PINNED_PACKAGE, "DG_T0V1_PACKAGE")):
        if not Path(d).is_dir():
            raise SeedPinError(f"package directory {d} does not exist (set {var})")
    env = {}
    for ln in (T0Q_PACKAGE / "generator" / "release.env").read_text().splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            env[k] = v
    if env.get("RELEASE_ID") != RELEASE_ID or env.get("TREE_DIGEST") != TREE_DIGEST \
            or env.get("T0Q_CODE_DIGEST") != CODE_DIGEST:
        raise SeedPinError("T0Q release.env does not match the pinned release identity")
    sums = _release_sums()
    h = hashlib.sha256()
    for rel in ("world/consumer.py", "world/loader.py", "world/schema.json"):
        local = PINNED_PACKAGE / rel
        want = sums.get(f"./src/diabetesgym/t0v1/{rel}")
        if want is None or not local.exists() or _sha(local) != want:
            raise SeedPinError(f"{rel}: the loader we execute differs from the T0Q release copy")
        h.update(local.read_bytes())
    for rel in ("POLICY.json", "release.env"):
        want = sums.get(f"./{rel}")
        f = T0Q_PACKAGE / "generator" / rel
        if want is None or _sha(f) != want:
            raise SeedPinError(f"generator/{rel} differs from RELEASE_SHA256SUMS")
        h.update(f.read_bytes())
    h.update(TREE_DIGEST.encode())
    return h.hexdigest()


def verify_package_manifest() -> dict:
    bad, ok, missing = [], 0, []
    for ln in (T0Q_PACKAGE / "SHA256SUMS").read_text().splitlines():
        if not ln.strip():
            continue
        hh, p = ln.split(None, 1)
        f = T0Q_PACKAGE / p.strip().lstrip("*").lstrip("./")
        if not f.exists():
            missing.append(str(p)); continue
        (ok := ok + 1) if _sha(f) == hh else bad.append(str(p))
    gok = gbad = 0
    for p, hh in _release_sums().items():
        if p.startswith("./src/diabetesgym/t0q/") and "/__pycache__/" not in p:
            f = T0Q_PACKAGE / "generator" / "t0q" / p[len("./src/diabetesgym/t0q/"):]
            if f.exists() and _sha(f) == hh:
                gok += 1
            else:
                gbad += 1
    return {"package_manifest_ok": ok, "package_manifest_bad": bad, "package_manifest_missing": missing,
            "generator_src_ok": gok, "generator_src_bad": gbad}


def _population(b: T0QSeed) -> tuple[str, dict]:
    env = b.envelope
    if not isinstance(env, dict) or not env:
        raise SeedUnsupported(
            "T0Q seed has no operator envelope. The seed's own population_policy and the cohort's "
            "patient_json are the UNCORRECTED source of record; a label cannot be taken from them. "
            "Supply envelope_json (or a draw receipt's qualification.envelope).")
    seed_pop = b.seed.get("readiness", {}).get("population")
    req = env.get("requested_class")
    legacy = (env.get("legacy") or {}).get("assigned_class")
    if req is None or req != legacy or req != seed_pop:
        raise SeedUnsupported(
            f"class disagreement: envelope.requested_class={req!r}, envelope.legacy.assigned_class="
            f"{legacy!r}, seed.readiness.population={seed_pop!r}. T0Q makes the requested class "
            f"binding; a mismatch is refused, not reconciled.")
    seed_pp = b.seed.get("meta", {}).get("population_policy", {})
    disagreements = {}
    for env_key, seed_key in (("proxy", "proxy"), ("label_basis", "label_basis")):
        if env.get(env_key) != seed_pp.get(seed_key):
            disagreements[env_key] = {"envelope_used": env.get(env_key),
                                      "seed_meta_ignored": seed_pp.get(seed_key)}
    label = {
        "class": req,
        "label_basis": env.get("label_basis"),
        "evidence_basis": env.get("evidence_basis"),
        "proxy": env.get("proxy"),
        "label_resolution": env.get("label_resolution"),
        "supported_use": env.get("supported_use"),
        "screen_status": env.get("screen_status"),
        "confirmed_absence": env.get("confirmed_absence", None),
        "use_limits": list(env.get("use_limits") or []),
        "label_authority": "envelope_json (corrected); seed meta / patient_json are uncorrected",
        "seed_label_disagreements": disagreements,
        "population_note": _POPULATION_NOTES.get(req, "unknown"),
    }
    return req, label


def _missingness(b: T0QSeed) -> dict:
    seed, env = b.seed, b.envelope
    C, H0 = seed.get("C", {}), seed.get("H0", {})

    def avail(group, name):
        f = group.get(name)
        return None if not isinstance(f, dict) else f.get("availability")

    unavailable = sorted(f"{g}.{n}" for g in ("C", "R0", "H0") for n, f in seed.get(g, {}).items()
                         if isinstance(f, dict) and f.get("availability") != "available")
    miss = list(seed.get("readiness", {}).get("missing_initialization", []))
    return {
        "censored": env.get("censored", []),
        "estimated": env.get("estimated", []),
        "withheld": env.get("withheld", []),
        "excluded_from_conditioning": env.get("excluded_from_conditioning", []),
        "unavailable_seed_fields": unavailable,
        "disease_duration": {"C.duration_years": avail(C, "duration_years"),
                             "C.age_at_diagnosis_years": avail(C, "age_at_diagnosis_years"),
                             "handling": "left missing; not inferred, not defaulted"},
        "h0_glycaemic_summary": {
            "declared_missing_by_seed": "H0.glycaemic_summary" in miss,
            "H0.cgm_mean_mg_dl": avail(H0, "cgm_mean_mg_dl"),
            "handling": ("ABSENT. No default is substituted as if observed: T1D binding records the "
                         "labelled population Gb prior and h0_mismatch=not_computable; non-T1D "
                         "seeds are routed away." if "H0.glycaemic_summary" in miss
                         else "present (generated_summary, trace=null); used only as a Gb prior centre"),
        },
        "missing_initialization_declared": miss,
    }


def _header(b: T0QSeed, label: dict, miss: dict) -> dict:
    meta = b.seed.get("meta", {})
    return {
        "schema": RECEIPT_SCHEMA,
        "release": {"release_id": RELEASE_ID, "name": RELEASE_NAME, "tree_digest": TREE_DIGEST,
                    "package_pin_digest": verify_pin(), "status": "opt_in",
                    "default_release_unchanged": PINNED_RELEASE_ID,
                    "policy_version": POLICY_VERSION},
        "case_id": meta.get("case_id"),
        "seed_digest": _a.seed_digest(b.seed),
        "envelope_digest": envelope_digest(b.envelope),
        "seed_source": b.source,
        "synthetic": bool(meta.get("synthetic")),
        "population": label,
        "eligibility": {"qualification_status": b.qualification_status or "not_supplied",
                        "t0q_eligible_uses": b.eligible_uses,
                        "use_limits": label["use_limits"],
                        "corrections_applied_by_t0q": b.corrections},
        "missingness": miss,
        "qualifications": [dict(q, applies_to_this_seed=label["class"] in q["applies_to_classes"])
                           for q in QUALIFICATIONS + CONTEXT_QUALIFICATIONS],
        "permitted_uses": list(PERMITTED_USES),
        "prohibited_uses": list(PROHIBITED_USES),
        "treatment_effect_evidence": False,
        "use_statement": USE_STATEMENT,
        "calibration_source": "real_temporal_data_only",
        "independent_statistical_validation_preserved": True,
        "world_model_acceptance_gates_unchanged": True,
    }


def describe(b: T0QSeed) -> dict:
    cls, label = _population(b)
    return _header(b, label, _missingness(b))


def bind_t0q(b: T0QSeed, *, run_seed: int = 0, warmup_hours: float = 24.0) -> T0Binding:
    verify_pin()
    _loader().validate_seed(b.seed)
    cls, label = _population(b)
    miss = _missingness(b)
    head = _header(b, label, miss)

    if b.qualification_status is not None and b.qualification_status not in ACCEPTED_STATUS:
        raise SeedUnsupported(f"qualification_status={b.qualification_status!r}: T0Q only releases "
                              f"{ACCEPTED_STATUS} for use; this seed is not eligible.")

    if cls != "type_1":
        strict_t2 = cls == "type_2" and not label["proxy"]
        code = "UNSUPPORTED_POPULATION" if strict_t2 else "ROUTED_NON_T1D"
        route = ("refused_strict_type_2" if strict_t2 else
                 "experimental_t2d_proxy" if cls == "type_2" else "out_of_scope_for_t1d_world")
        rec = dict(head, outcome="refused" if strict_t2 else "routed", code=code, route=route)
        raise T0QRouted(
            (f"population={cls!r} proxy={label['proxy']}: the supported T1D mode covers compatible "
             f"simulated pump-style treatment only; routed to {route}"
             + (" (strict type 2 is UNSUPPORTED_POPULATION: clinic_dm.v1 is still development)"
                if strict_t2 else "")),
            code=code, route=route, receipt=rec)

    if label["proxy"] or label["evidence_basis"] != "source_supported_subtype":
        raise SeedUnsupported(
            f"type_1 envelope is proxy={label['proxy']} evidence_basis={label['evidence_basis']!r}: "
            f"T1D is only primary when the label is source-supported; refusing to bind a proxy T1D.")

    used_bad = [c["field"] for c in miss["censored"] if c.get("field") in _USED_FIELDS]
    if used_bad:
        raise SeedUnsupported(f"censored value(s) {used_bad} feed the binding; a censored result is "
                              f"a bound, not a value, and is not used as one.")
    used_est = [e["field"] for e in miss["estimated"] if e.get("field") in _USED_FIELDS]

    bnd = _a.bind(b.seed, run_seed=run_seed, warmup_hours=warmup_hours,
                  package=PINNED_PACKAGE, policy=T0Q_POLICY)
    bnd.package_digest = head["release"]["package_pin_digest"]

    prov_mod = bnd.provenance.get("delivery_modality", {})
    prov_tdd = bnd.provenance.get("tdd_u", {})
    assumptions = []
    if prov_mod.get("basis") == "undated_baseline":
        assumptions.append({
            "field": "R0.delivery_modality", "basis": "undated_baseline",
            "assumption": "timing unknown (offset null; a FUTURE offset is still rejected). Taken as "
                          "the regimen in force at the origin; this is an assumption, not a datum."})
    if prov_tdd.get("basis") == "undated_baseline":
        assumptions.append({
            "field": "R0.tdd_u", "basis": "undated_baseline",
            "assumption": "window unknown. Used only as a reference RATE for basal/ICR; it never "
                          "initializes insulin on board."})
    if b.seed["R0"]["delivery_modality"]["value"] == "aid":
        assumptions.append({
            "field": "R0.delivery_modality", "value": "aid",
            "assumption": "automated insulin delivery is pump-based and bound as pump-style. The "
                          "patient's proprietary AID algorithm is NOT simulated; the world's own "
                          "baseline controller runs instead."})
    bnd.extras = {"t0q": dict(head, outcome="bound",
                              readiness_satisfied=bnd.readiness_satisfied,
                              readiness_refused={k: bnd.unsupported[k] for k in bnd.readiness_refused},
                              estimated_inputs_used=used_est,
                              timing_assumptions=assumptions,
                              binding={"warmup": bnd.warmup, "h0_mismatch": bnd.h0_mismatch,
                                       "initial_state": bnd.to_receipt()["initial_state"],
                                       "run_seed": run_seed, "warmup_hours": warmup_hours})}
    return bnd


def _loader():
    import importlib
    import sys
    wd = str(PINNED_PACKAGE / "world")
    if wd not in sys.path:
        sys.path.insert(0, wd)
    return importlib.import_module("loader")


def binding_receipt(b: T0Binding) -> dict:
    r = b.extras.get("t0q")
    if r is None:
        raise ValueError("binding was not produced by the T0Q path")
    return json.loads(json.dumps(r, default=float))


def try_bind_t0q(b: T0QSeed, **kw) -> tuple[T0Binding | None, dict]:
    try:
        bnd = bind_t0q(b, **kw)
        return bnd, binding_receipt(bnd)
    except T0QRouted as e:
        return None, e.receipt
    except SeedUnsupported as e:
        try:
            rec = dict(describe(b), outcome="refused", code="SEED_UNSUPPORTED", reason=str(e))
        except SeedUnsupported as e2:
            rec = {"schema": RECEIPT_SCHEMA, "outcome": "refused", "code": "SEED_UNSUPPORTED",
                   "reason": str(e2), "release": {"release_id": RELEASE_ID},
                   "permitted_uses": list(PERMITTED_USES), "prohibited_uses": list(PROHIBITED_USES),
                   "treatment_effect_evidence": False, "use_statement": USE_STATEMENT}
        return None, rec


def env_world_seed(b: T0Binding, *, theta_seed: int | None = 0) -> dict:
    import numpy as np
    p = b.params
    if theta_seed is not None:
        p = b.theta.sample(np.random.Generator(np.random.PCG64(int(theta_seed))))
    th = {k: float(getattr(p, k)) for k in ("BW", "Gb", "SI", "SG", "kabs", "VG", "VI")}
    return {"theta": th, "basal_U_h": float(p.basal_U_h),
            "icr_g_per_U": float(b.provenance["icr_g_per_U"]["value"])}
