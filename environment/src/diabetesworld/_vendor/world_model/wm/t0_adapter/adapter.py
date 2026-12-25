from __future__ import annotations

import hashlib
import json
import math
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

_REL = Path(__file__).resolve().parents[2]
if str(_REL) not in sys.path:
    sys.path.insert(0, str(_REL))

from wm.physiology import (
    PhysioParams, PhysioState, initial_steady_state, population_defaults, step_interval,
)
from wm.physiology import si_bound_from_scalars, si_upper_bound
from wm import paths

CONTRACT_VERSION = "world_seed.v1"
ADAPTER_VERSION = "wm.t0_adapter.v1"

PINNED_PACKAGE = paths.T0V1_PACKAGE
PINNED_RELEASE_ID = "rel-t0v1-20261221T054945Z"


@dataclass(frozen=True)
class BindPolicy:
    release_id: str = "rel-t0v1-20261221T054945Z"
    modalities: tuple[str, ...] = ("pump", "closed_loop", "hybrid_closed_loop",
                                   "sensor_augmented_pump", "aid")
    modality_bases: tuple[str, ...] = ("at_index", "undated_baseline")
    tdd_bases: tuple[str, ...] = ("window_ending_at_index", "undated_baseline")
    record_missing_h0: bool = False


V1_POLICY = BindPolicy()


class SeedUnsupported(Exception):
    pass


class SeedPinError(Exception):
    pass


def _fld(group: dict, name: str) -> dict | None:
    v = group.get(name)
    return v if isinstance(v, dict) else None


def _value(group: dict, name: str, *, expect_unit: str | None = None,
           allow_basis: tuple[str, ...] | None = None) -> tuple[Any, dict]:
    f = _fld(group, name)
    if f is None:
        return None, {"field": name, "status": "absent_from_seed"}
    if f.get("availability") != "available" or f.get("value") is None:
        return None, {"field": name, "status": "unavailable",
                      "missing_reason": f.get("missing_reason")}
    unit = f.get("unit")
    if expect_unit is not None and unit != expect_unit:
        raise SeedUnsupported(f"{name}: unit {unit!r} != expected {expect_unit!r}")
    t = f.get("time") or {}
    basis, off = t.get("basis"), t.get("offset_days")
    if off is not None and off > 0:
        raise SeedUnsupported(f"{name}: future offset_days={off} — time leakage")
    if allow_basis is not None and basis not in allow_basis:
        raise SeedUnsupported(f"{name}: time basis {basis!r} not in {allow_basis}")
    return f["value"], {"field": name, "status": "used", "unit": unit,
                        "basis": basis, "offset_days": off,
                        "window_days": t.get("window_days"),
                        "qualifier": f.get("qualifier") or {},
                        "kind": f.get("kind")}


STRUCTURALLY_UNSUPPORTED = {
    "theta.beta_cell_function_fraction":
        "This world implements type 1 physiology with NO endogenous insulin secretion "
        "compartment. Beta-cell function has no term to bind to; a value here would be inert "
        "and would falsely imply it was modelled.",
    "theta.renal_glucose_threshold_mg_dl":
        "The glucose balance equation has no renal clearance term (G' = -(SG+X)G + SG*Gb + Ra/VG). "
        "Glycosuria above a threshold is not represented.",
    "theta.endogenous_glucose_production_mg_dl_h":
        "EGP is not a free parameter here: it is folded into SG*Gb, which is fitted as the "
        "'background' group. Exposing a separate EGP would create two interchangeable parameters "
        "for one effect, which the contract forbids (section 1).",
}

_RULE_BASAL_FRACTION = 0.50
_RULE_ICR_CONSTANT = 500.0


@dataclass
class ThetaDistribution:
    centre: PhysioParams
    log_sd: dict[str, float]
    provenance: dict[str, dict]
    unsupported: dict[str, str] = field(default_factory=dict)

    def sample(self, rng: np.random.Generator) -> PhysioParams:
        p = self.centre
        for _ in range(64):
            kw = {}
            for nm, sd in self.log_sd.items():
                if sd > 0:
                    kw[nm] = float(getattr(p, nm) * math.exp(rng.normal(0.0, sd)))
            try:
                cand = replace(p, **{k: v for k, v in kw.items() if k != "SI"})
                if "SI" in kw:
                    if kw["SI"] >= si_upper_bound(cand):
                        continue
                    cand = replace(cand, SI=kw["SI"])
                return cand
            except ValueError:
                continue
        return p


@dataclass
class T0Binding:
    case_id: str
    seed_digest: str
    package_digest: str
    release_id: str
    theta: ThetaDistribution
    state: PhysioState
    params: PhysioParams
    warmup: dict
    h0_mismatch: dict
    unsupported: dict[str, str]
    provenance: dict[str, dict]
    readiness_satisfied: list[str]
    readiness_refused: list[str]
    extras: dict = field(default_factory=dict)

    def to_receipt(self) -> dict:
        r = {
            "adapter_version": ADAPTER_VERSION,
            "contract_version": CONTRACT_VERSION,
            "t0_release_id": self.release_id,
            "t0_package_digest": self.package_digest,
            "case_id": self.case_id,
            "seed_digest": self.seed_digest,
            "readiness_satisfied": self.readiness_satisfied,
            "readiness_refused": self.readiness_refused,
            "unsupported_reason": self.unsupported,
            "warmup": self.warmup,
            "h0_mismatch": self.h0_mismatch,
            "initial_state": {
                "G_mg_dl": round(self.state.G, 3), "IG_mg_dl": round(self.state.IG, 3),
                "insulin_on_board_u": round(self.warmup["insulin_on_board_u"], 4),
                "carbs_on_board_g": round(self.warmup["carbs_on_board_g"], 4),
            },
            "provenance": self.provenance,
        }
        if self.extras:
            r["extras"] = self.extras
        return r


def verify_pin(package: Path = PINNED_PACKAGE) -> str:
    if not Path(package).is_dir():
        raise SeedPinError(f"T0 v1 package directory {package} does not exist (set DG_T0V1_PACKAGE)")
    h = hashlib.sha256()
    for rel in ("world/consumer.py", "world/loader.py", "world/schema.json"):
        p = package / rel
        if not p.exists():
            raise SeedPinError(f"pinned T0 package missing {rel}")
        h.update(p.read_bytes())
    return h.hexdigest()


def load_seed(path: str | Path, *, package: Path = PINNED_PACKAGE) -> dict:
    wd = str(package / "world")
    if wd not in sys.path:
        sys.path.insert(0, wd)
    import importlib
    loader = importlib.import_module("loader")
    seed = loader.load_seed(str(path))
    loader.validate_seed(seed)
    return seed


def seed_digest(seed: dict, *, package: Path = PINNED_PACKAGE) -> str:
    wd = str(package / "world")
    if wd not in sys.path:
        sys.path.insert(0, wd)
    import importlib
    loader = importlib.import_module("loader")
    return loader.seed_digest(seed)


def bind(seed: dict, *, run_seed: int = 0, warmup_hours: float = 24.0,
         package: Path = PINNED_PACKAGE, release: str = "t0v1", envelope: dict | None = None,
         policy: BindPolicy | None = None) -> T0Binding:
    if release == "t0q":
        from wm.t0_adapter import t0q
        return t0q.bind_t0q(t0q.T0QSeed(seed=seed, envelope=envelope), run_seed=run_seed,
                            warmup_hours=warmup_hours)
    if release != "t0v1":
        raise SeedPinError(f"unknown release {release!r}; supported: 't0v1' (default), 't0q' (opt-in)")
    if envelope is not None and policy is None:
        raise SeedUnsupported("an envelope was supplied for release 't0v1'; V1 seeds carry no "
                              "envelope. Use release='t0q' rather than ignoring it.")
    policy = policy or V1_POLICY
    meta = seed.get("meta", {})
    C, R0, H0 = seed.get("C", {}), seed.get("R0", {}), seed.get("H0", {})
    readiness = seed.get("readiness", {})

    pop = (readiness.get("population") or meta.get("population_policy", {}).get("assigned_class"))
    if pop != "type_1":
        raise SeedUnsupported(
            f"population={pop!r}: the supported T1D mode covers compatible simulated pump-style "
            f"treatment only. Other classes are routed to the experimental T2D branch.")

    prov: dict[str, dict] = {}
    unsupported = dict(STRUCTURALLY_UNSUPPORTED)

    bw, p_bw = _value(C, "weight_kg", expect_unit="kg")
    prov["BW"] = p_bw
    if bw is None:
        bmi, p_bmi = _value(C, "bmi_kg_m2", expect_unit="kg/m2")
        ht, p_ht = _value(C, "height_cm", expect_unit="cm")
        if bmi is not None and ht is not None:
            bw = float(bmi) * (float(ht) / 100.0) ** 2
            prov["BW"] = {"field": "derived(bmi,height_cm)", "status": "derived",
                          "evidence_tier": "derived", "inputs": [p_bmi, p_ht]}
        else:
            raise SeedUnsupported(
                "body weight is unavailable and not derivable from bmi+height. BW scales every "
                "per-kg flux in this model; defaulting it would silently mis-scale all insulin "
                "and carbohydrate exposure.")

    modality, p_mod = _value(R0, "delivery_modality", allow_basis=policy.modality_bases)
    prov["delivery_modality"] = p_mod
    if modality not in policy.modalities:
        raise SeedUnsupported(
            f"delivery_modality={modality!r}: this world simulates PUMP-STYLE continuous basal "
            f"plus discrete boluses. Multiple-daily-injection regimens have different absorption "
            f"kinetics and are NOT silently translated into pump delivery.")

    if modality in ("aid", "closed_loop", "hybrid_closed_loop"):
        prov["delivery_modality"] = dict(p_mod or {})
        prov["delivery_modality"].update({
            "status": "accepted_as_pump_style",
            "evidence_tier": "qualified",
            "limitation": "AID_ALGORITHM_NOT_SIMULATED",
            "caveat": f"modality={modality!r} is automated insulin delivery. The pump hardware is "
                      f"representable, the control algorithm is NOT. The patient's recorded "
                      f"glycaemia was produced partly by that algorithm; in this world the same "
                      f"patient is driven by a scheduled basal profile under agent control. Do not "
                      f"read agreement with H0 as evidence that the controller was reproduced.",
        })

    tdd, p_tdd = _value(R0, "tdd_u", expect_unit="U/day",
                        allow_basis=policy.tdd_bases)
    prov["tdd_u"] = p_tdd
    if tdd is None:
        raise SeedUnsupported("tdd_u unavailable: no basis for a reference basal rate.")

    basal_U_h = _RULE_BASAL_FRACTION * float(tdd) / 24.0
    icr_g_per_U = _RULE_ICR_CONSTANT / float(tdd)
    prov["basal_U_h"] = {
        "value": basal_U_h,
        "field": "derived(tdd_u)", "status": "derived", "evidence_tier": "heuristic",
        "rule": f"basal_U_h = {_RULE_BASAL_FRACTION} * TDD / 24",
        "caveat": "TDD is a 14-day HISTORICAL WINDOWED QUANTITY (instantaneous_event=false). It "
                  "constrains a reference RATE only. It cannot and does not initialize insulin on "
                  "board — that comes from the warm-up simulation.",
        "provenance": "engineering_choice / common clinical split, simulation-only",
    }
    prov["icr_g_per_U"] = {
        "value": icr_g_per_U,
        "field": "derived(tdd_u)", "status": "derived", "evidence_tier": "heuristic",
        "rule": f"ICR = {_RULE_ICR_CONSTANT:.0f} / TDD",
        "provenance": "engineering_choice ('500 rule', common practice). NOT clinical dosing "
                      "guidance; used only to drive the simulated background controller.",
    }

    base = population_defaults()
    si_max0 = si_bound_from_scalars(SG=base.SG, VI=base.VI, ke=base.ke,
                                    BW=float(bw), basal_U_h=float(basal_U_h))
    params = replace(base, BW=float(bw), basal_U_h=float(basal_U_h),
                     SI=min(base.SI, 0.45 * si_max0))

    h0_mean, p_h0 = _value(H0, "cgm_mean_mg_dl", expect_unit="mg/dL",
                           allow_basis=("window_ending_at_index",))
    prov["Gb"] = dict(p_h0 or {})
    if h0_mean is not None:
        w = 0.5
        gb = float(np.clip(w * float(h0_mean) + (1 - w) * base.Gb, 70.0, 250.0))
        prov["Gb"].update({
            "status": "prior_centre_from_H0", "evidence_tier": "qualified",
            "rule": f"Gb_centre = {w}*H0.cgm_mean + {1-w}*population_default, clipped [70,250]",
            "caveat": "H0.cgm_mean is a 14-day GENERATED SUMMARY (trace=null). It is used as a "
                      "prior centre for the background set point, which is a steady-state "
                      "property. It is NOT used as the initial glucose reading.",
        })
    else:
        gb = base.Gb
        prov["Gb"].update({"status": "population_default", "evidence_tier": "population"})
        if policy.record_missing_h0:
            prov["Gb"].update({
                "missing_input": "H0.cgm_mean_mg_dl",
                "caveat": "H0 14-day glycaemic summary is ABSENT from this seed. Gb is the "
                          "labelled population default, NOT an inference about this patient, and "
                          "no h0_mismatch can be computed."})

    tdd_kg, p_tdd_kg = _value(R0, "tdd_u_per_kg", allow_basis=policy.tdd_bases)
    si_log_sd = 0.35
    prov["SI"] = {"field": "population prior", "status": "not_identified_from_seed",
                  "evidence_tier": "population",
                  "caveat": "Insulin sensitivity is NOT identified by any C/R0/H0 field. T0's own "
                            "handoff states profile features are not identified parameters. The "
                            "seed therefore sets a DISTRIBUTION, not a value."}
    if tdd_kg is not None:
        prov["SI"]["tdd_u_per_kg_observed"] = float(tdd_kg)
        prov["SI"]["note"] = ("tdd_u_per_kg is recorded as context and widens the prior; it does "
                              "NOT shift the centre, because dose reflects clinical titration, "
                              "adherence and carbohydrate intake as much as sensitivity.")
        si_log_sd = 0.45

    params = replace(params, Gb=gb)

    si_max = si_upper_bound(params)
    si_headroom = 0.45
    si_centre = min(base.SI, si_headroom * si_max)
    if si_centre < 2e-4:
        raise SeedUnsupported(
            f"derived basal_U_h={basal_U_h:.3f} U/h (from TDD={tdd} U/day) forces the admissible "
            f"insulin-sensitivity ceiling to SI<{si_max:.3e}, whose usable centre "
            f"{si_centre:.3e} falls below the model's admissible floor 2e-4. This world cannot "
            f"represent this patient without violating SI*Ipb<SG. Refusing rather than "
            f"silently re-scaling the regimen.")
    if si_centre < base.SI:
        prov["SI"]["admissibility_rescale"] = {
            "population_default": base.SI, "si_upper_bound": si_max, "used_centre": si_centre,
            "reason": "SI*Ipb<SG binds at this basal rate; centre reduced to keep the sampled "
                      "distribution admissible. Flagged because it is a MODEL constraint, not an "
                      "inference about this patient.",
        }
    params = replace(params, SI=si_centre)

    theta = ThetaDistribution(
        centre=params,
        log_sd={"SI": si_log_sd, "kabs": 0.30, "SG": 0.20},
        provenance=prov,
        unsupported=unsupported,
    )

    warm = _warmup(params, run_seed=run_seed, hours=warmup_hours, icr_g_per_U=icr_g_per_U)
    state = warm.pop("state")

    h0_mismatch: dict = {}
    if h0_mean is None and policy.record_missing_h0:
        h0_mismatch = {"status": "not_computable",
                       "reason": "H0.cgm_mean_mg_dl absent; no history summary to compare against"}
    if h0_mean is not None:
        h0_mismatch = {
            "h0_cgm_mean_mg_dl": float(h0_mean),
            "warmup_mean_mg_dl": round(warm["warmup_mean_mg_dl"], 2),
            "difference_mg_dl": round(warm["warmup_mean_mg_dl"] - float(h0_mean), 2),
            "interpretation": "A residual difference is EXPECTED and is not corrected. H0 "
                              "summarises the real prior 14 days under the patient's actual "
                              "behaviour; the warm-up runs our baseline controller on a "
                              "population meal pattern. Forcing agreement would fit the "
                              "simulator to a summary statistic.",
        }
        for k in ("cgm_cv", "cgm_tir_70_180", "cgm_tbr_70"):
            v, _ = _value(H0, k)
            if v is not None:
                h0_mismatch[f"h0_{k}"] = float(v)

    satisfied = ["S0.glucose_mg_dl", "S0.insulin_on_board_u", "S0.carbs_on_board_g",
                 "S0.plasma_insulin_pmol_l", "S0.basal_rate_u_h",
                 "S0.last_meal_offset_days", "S0.last_bolus_offset_days",
                 "theta.insulin_sensitivity_mg_dl_per_u", "theta.carb_ratio_g_per_u",
                 "theta.insulin_action_time_h", "theta.carb_absorption_time_h"]
    refused = sorted(unsupported)

    return T0Binding(
        case_id=meta.get("case_id", "unknown"),
        seed_digest=seed_digest(seed, package=package),
        package_digest=verify_pin(package),
        release_id=policy.release_id,
        theta=theta, state=state, params=params,
        warmup=warm, h0_mismatch=h0_mismatch, unsupported=unsupported,
        provenance=prov, readiness_satisfied=satisfied, readiness_refused=refused,
    )


def _warmup(params: PhysioParams, *, run_seed: int, hours: float,
            icr_g_per_U: float, dt_min: int = 5) -> dict:
    rng = np.random.Generator(np.random.PCG64(
        int.from_bytes(hashlib.sha256(f"t0warmup|{run_seed}".encode()).digest()[:8], "big")))
    n = int(hours * 60 / dt_min)
    st = initial_steady_state(params, params.Gb)
    basal_per_interval = params.basal_U_h * dt_min / 60.0

    meals = [(7.5, 45.0), (12.5, 60.0), (19.0, 70.0)]
    sched: dict[int, float] = {}
    for h, g in meals:
        for day in range(int(hours // 24) + 1):
            t = (day * 24 + h + float(rng.normal(0, 0.4))) * 60.0
            k = int(t // dt_min)
            if 0 <= k < n:
                sched[k] = sched.get(k, 0.0) + float(g * (1.0 + rng.normal(0, 0.10)))

    gs, last_meal_k, last_bolus_k = [], None, None
    for k in range(n):
        cho = sched.get(k, 0.0)
        u = basal_per_interval
        if cho > 0:
            u += cho / icr_g_per_U
            last_meal_k = k
            last_bolus_k = k
        st = step_interval(st, params, dt_min=dt_min, u_U=u, cho_g=cho, n_substeps=dt_min)
        gs.append(st.G)

    iob = (sum(st.u_delay) * params.BW * params.VI / 1000.0
           if st.u_delay else 0.0)
    return {
        "state": st,
        "hours": hours,
        "warmup_mean_mg_dl": float(np.mean(gs)),
        "warmup_final_mg_dl": float(st.G),
        "insulin_on_board_u": float((st.Isc1 + st.Isc2) * params.VI * params.BW / 1000.0 + iob),
        "carbs_on_board_g": float((st.Qsto1 + st.Qsto2 + st.Qgut) * params.BW / 1000.0),
        "plasma_insulin_pmol_l": float(st.Ip * 6.0),
        "basal_rate_u_h": float(params.basal_U_h),
        "last_meal_offset_days": (None if last_meal_k is None
                                  else round(-(n - 1 - last_meal_k) * dt_min / 1440.0, 5)),
        "last_bolus_offset_days": (None if last_bolus_k is None
                                   else round(-(n - 1 - last_bolus_k) * dt_min / 1440.0, 5)),
    }


def warmup_sensitivity(params: PhysioParams, *, run_seed: int = 0,
                       hours_grid=(6.0, 12.0, 24.0, 48.0), icr_g_per_U: float = 12.0) -> list[dict]:
    out = []
    for h in hours_grid:
        w = _warmup(params, run_seed=run_seed, hours=h, icr_g_per_U=icr_g_per_U)
        w.pop("state")
        out.append({"hours": h, "final_G": round(w["warmup_final_mg_dl"], 3),
                    "iob_u": round(w["insulin_on_board_u"], 4),
                    "cob_g": round(w["carbs_on_board_g"], 4)})
    return out

def env_world_seed(b: 'T0Binding', *, theta_seed: int | None = 0) -> dict:
    import numpy as np
    p = b.params
    if theta_seed is not None:
        p = b.theta.sample(np.random.Generator(np.random.PCG64(int(theta_seed))))
    th = {k: float(getattr(p, k)) for k in ("BW", "Gb", "SI", "SG", "kabs", "VG", "VI")}
    return {"theta": th, "basal_U_h": float(p.basal_U_h),
            "icr_g_per_U": float(b.provenance["icr_g_per_U"]["value"])}
