from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict, fields

import numpy as np

PRIOR_VERSION = "wm.patient_prior.bootstrap.v0"
_STUB_DEFAULTS = dict(BW=70.0, VG=1.45, VI=0.135, SG=2.5e-2, Gb=119.13, SI=10.35e-4 / 1.45,
                      p2=0.012, kd=0.026, ka2=0.014, ke=0.127, kgri=0.18, kempt=0.18,
                      kabs=0.012, f=0.9, alpha=7.0, beta_min=5)
_WS_KEYS_MAPPED = {"theta", "basal_U_h", "icr_g_per_U", "patient_id"}


@dataclass
class PatientSpec:
    theta: dict
    base_basal_U_h: float
    base_icr_g_per_U: float
    provenance: dict = field(default_factory=dict)
    unsupported: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


def make_params(engine, theta: dict):
    names = {f.name for f in fields(engine.PhysioParams)}
    return engine.PhysioParams(**{k: v for k, v in theta.items() if k in names})


def iso_icr(theta: dict) -> float:
    return theta["VG"] * theta["Gb"] * theta["SI"] / (theta["f"] * theta["VI"] * theta["ke"])


def build_patient(engine, rng, world_seed: dict | None) -> PatientSpec:
    if isinstance(world_seed, dict) and not world_seed:
        raise ValueError(
            "world_seed is an empty dict. If you want the default patient, pass world_seed=None "
            "explicitly; an empty seed is almost always a seed that failed to populate.")
    if isinstance(world_seed, dict):
        th = world_seed.get("theta")
        if isinstance(th, dict) and ("parameters" in th or "namespace" in th):
            raise ValueError(
                "this looks like a world_seed.v1 CONTRACT document (theta is a group with "
                f"{sorted(th)[:3]}), not an env world_seed. Passing it here would silently build the "
                "DEFAULT patient and the seed would have no effect on the episode. Convert it first: "
                "wm.t0q_init.init.initialise_patient(seed, receipt).world_seed, or for a V1 binding "
                "wm.t0_adapter.adapter.env_world_seed(binding).")

    if world_seed is not None and not isinstance(world_seed, dict):
        raise TypeError(
            f"world_seed must be a dict, got {type(world_seed).__name__}. If this is a T0Binding, convert it first: wm.t0_adapter.adapter.env_world_seed(binding).")
    base = dict(engine.population_defaults().__dict__) if getattr(engine, "population_defaults", None) is not None \
        else dict(_STUB_DEFAULTS)
    base.pop("basal_U_h", None)
    g = rng.fresh("patient", 0, 0)
    z = np.clip(g.standard_normal(12), -2.0, 2.0)
    u = g.random(4)
    th = dict(base)
    th["BW"] = float(np.clip(base["BW"] + 12.0 * z[0], 45.0, 115.0))
    th["VG"] = base["VG"] * math.exp(0.08 * z[1])
    th["VI"] = base["VI"] * math.exp(0.10 * z[2])
    th["SG"] = base["SG"] * math.exp(0.25 * z[3])
    th["Gb"] = float(105.0 + 35.0 * u[0])
    th["SI"] = base["SI"] * math.exp(0.35 * z[4])
    th["kabs"] = base["kabs"] * math.exp(0.25 * z[5])
    prov = {k: "engineering_choice" for k in th}
    basal = th["BW"] * 0.011 * math.exp(0.15 * z[6])
    base_basal = basal * math.exp(0.20 * z[9])
    regimen_factor = math.exp(0.10 * z[7])
    unsupported = []
    icr = None
    ws = world_seed or {}
    if ws:
        for k, v in (ws.get("theta") or {}).items():
            if k in th and isinstance(v, (int, float)):
                th[k] = type(th[k])(v)
                prov[k] = "world_seed"
            else:
                unsupported.append(f"world_seed.theta.{k}: not a physiology parameter of this env")
        if "basal_U_h" in ws:
            basal = base_basal = float(ws["basal_U_h"])
            prov["basal_U_h"] = "world_seed(regimen R0; physiology reference set equal, no mismatch)"
        if "icr_g_per_U" in ws:
            icr, prov["icr_g_per_U"] = float(ws["icr_g_per_U"]), "world_seed"
        unsupported += [f"world_seed.{k}: no mapping in bootstrap env (explicitly unsupported)"
                        for k in ws if k not in _WS_KEYS_MAPPED]
    if icr is None:
        icr = iso_icr(th) * regimen_factor
        prov["icr_g_per_U"] = "scenario_value(derived: iso_icr*regimen_factor)"
    prov.setdefault("basal_U_h", "scenario_value(physiology need); regimen base = need*mismatch(engineering_choice)")
    th["basal_U_h"] = basal
    ipb = basal * 1000.0 / 60.0 / th["BW"] / (th["VI"] * th["ke"])
    cap = 0.45 * th["SG"] / ipb
    if th["SI"] > cap:
        th["SI"], prov["SI"] = cap, prov["SI"] + "+admissibility_cap"
    return PatientSpec(th, base_basal, icr, prov, unsupported)
