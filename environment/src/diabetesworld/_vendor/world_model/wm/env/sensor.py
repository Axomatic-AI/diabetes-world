from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict, replace

SENSOR_PARAMS_VERSION = "wm.sensor.bootstrap.v0"
SENSOR_SESSION_DAY = -99999
TICKS_PER_DAY = 288

_PROVENANCE = {k: "engineering_choice" for k in (
    "ar_rho", "ar_sd_frac", "white_sd_mgdl", "session_bias_sd_frac",
    "p_gap_start", "gap_mean_len", "min_mgdl", "max_mgdl")}


@dataclass(frozen=True)
class SensorParams:
    ar_rho: float = 0.85
    ar_sd_frac: float = 0.07
    white_sd_mgdl: float = 2.0
    session_bias_sd_frac: float = 0.03
    p_gap_start: float = 0.002
    gap_mean_len: float = 6.0
    min_mgdl: float = 40.0
    max_mgdl: float = 400.0
    version: str = SENSOR_PARAMS_VERSION
    provenance: dict = field(default_factory=lambda: dict(_PROVENANCE), compare=False)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SensorParams":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def with_overrides(self, **kw) -> "SensorParams":
        return replace(self, **kw)


class CGMSensor:
    def __init__(self, params: SensorParams):
        self.p = params
        self.ar = 0.0
        self.bias = 0.0
        self.gap_left = 0

    def start_session(self, z_bias: float, z_ar0: float) -> None:
        self.bias = self.p.session_bias_sd_frac * z_bias
        self.ar = self.p.ar_sd_frac * z_ar0
        self.gap_left = 0

    def sample(self, ig: float, z_ar: float, z_white: float, u_start: float, u_len: float):
        p = self.p
        self.ar = p.ar_rho * self.ar + p.ar_sd_frac * math.sqrt(1.0 - p.ar_rho ** 2) * z_ar
        if self.gap_left > 0:
            self.gap_left -= 1
            return None
        if u_start < p.p_gap_start:
            ln = max(1, int(round(-math.log(max(u_len, 1e-12)) * p.gap_mean_len)))
            self.gap_left = ln - 1
            return None
        v = ig * (1.0 + self.bias + self.ar) + p.white_sd_mgdl * z_white
        return float(min(p.max_mgdl, max(p.min_mgdl, round(v))))

    def get_state(self) -> dict:
        return {"ar": self.ar, "bias": self.bias, "gap_left": self.gap_left}

    def set_state(self, d: dict) -> None:
        self.ar, self.bias, self.gap_left = float(d["ar"]), float(d["bias"]), int(d["gap_left"])
