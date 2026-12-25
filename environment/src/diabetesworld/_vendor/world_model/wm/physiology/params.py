from __future__ import annotations
import math
from dataclasses import dataclass, replace

DEFAULT_BASAL_U_H = 0.8

FITTABLE_GROUPS = {"SI": ("SI",), "kabs": ("kabs",), "background": ("SG", "Gb")}


@dataclass(frozen=True)
class PhysioParams:
    BW: float
    VG: float
    VI: float
    SG: float
    Gb: float
    SI: float
    p2: float
    kd: float
    ka2: float
    ke: float
    kgri: float
    kempt: float
    kabs: float
    f: float
    alpha: float
    beta_min: int
    basal_U_h: float = DEFAULT_BASAL_U_H

    def __post_init__(self):
        for n in ("BW", "VG", "VI", "SG", "Gb", "SI", "p2", "kd", "ka2", "ke",
                  "kgri", "kempt", "kabs", "f", "alpha", "basal_U_h"):
            v = getattr(self, n)
            if not (isinstance(v, (int, float)) and math.isfinite(v)):
                raise ValueError(f"param {n} must be a finite number, got {v!r}")
            if v < 0 or (v == 0 and n != "basal_U_h"):
                raise ValueError(f"param {n} must be > 0, got {v!r}")
        if not isinstance(self.beta_min, int) or isinstance(self.beta_min, bool) \
                or self.beta_min < 0:
            raise ValueError(f"beta_min must be an int >= 0, got {self.beta_min!r}")
        from .engine import check_glucose_input
        check_glucose_input(self.Gb, "Gb")

        if self.SI * self.Ipb >= self.SG:
            raise ValueError(
                f"inadmissible: SI*Ipb={self.SI * self.Ipb:.4g} >= SG={self.SG:.4g} "
                "(insulin deprivation would make glucose diverge); need SI < SG/Ipb")

    @property
    def ub_mU_kg_min(self) -> float:
        return self.basal_U_h * 1000.0 / 60.0 / self.BW

    @property
    def Ipb(self) -> float:
        return self.ub_mU_kg_min / (self.VI * self.ke)

    def replace(self, **kw) -> "PhysioParams":
        return replace(self, **kw)


def si_bound_from_scalars(*, SG: float, VI: float, ke: float, BW: float,
                          basal_U_h: float) -> float:
    if basal_U_h <= 0:
        return math.inf
    return SG * VI * ke * 60.0 * BW / (basal_U_h * 1000.0)


def si_upper_bound(params: PhysioParams) -> float:
    return si_bound_from_scalars(SG=params.SG, VI=params.VI, ke=params.ke, BW=params.BW,
                                 basal_U_h=params.basal_U_h)


def population_defaults() -> PhysioParams:
    return PhysioParams(
        BW=70.0, VG=1.45, VI=0.135, SG=2.5e-2, Gb=119.13, SI=1.5e-3,
        p2=0.012, kd=0.026, ka2=0.014, ke=0.127,
        kgri=0.18, kempt=0.18, kabs=0.012, f=0.9, alpha=7.0,
        beta_min=5, basal_U_h=DEFAULT_BASAL_U_H)
