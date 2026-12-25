"""Frozen settings of the V2 objective. All constants are simulator research choices."""
import hashlib
import json
import math
from dataclasses import asdict, dataclass, fields

# Change whenever the kernel's numbers can change; it is part of objective_id.
KERNEL_VERSION = "1"
TAILS = ("gauss", "rational")


@dataclass(frozen=True)
class V2Config:
    eps: float = 0.00025
    tail: str = "gauss"          # "gauss" or "rational"
    tau_L: float = 60.0          # minutes
    tau_H: float = 60.0
    lam_L: float = 0.5
    lam_H: float = 0.5
    low_edge: float = 70.0       # mg/dL
    low_scale: float = 12.0
    high_edge: float = 180.0
    high_scale: float = 70.0
    centre: float = 125.0
    centre_scale: float = 55.0
    step_min: float = 5.0
    block_intervals: int = 144
    n_blocks: int = 28

    def __post_init__(self):
        # Coerce types so that equal settings (eps=0 and eps=0.0) share one objective_id.
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name == "tail":
                if value not in TAILS:
                    raise ValueError(f"tail must be one of {TAILS}, got {value!r}")
                continue
            if f.name in ("block_intervals", "n_blocks"):
                if int(value) != value or value < 1:
                    raise ValueError(f"{f.name} must be a positive integer, got {value!r}")
                object.__setattr__(self, f.name, int(value))
                continue
            if not math.isfinite(value):
                raise ValueError(f"{f.name} must be finite, got {value!r}")
            object.__setattr__(self, f.name, float(value) + 0.0)
        for name in ("tau_L", "tau_H", "low_scale", "high_scale", "centre_scale", "step_min"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        for name in ("eps", "lam_L", "lam_H"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be nonnegative")
        if not self.low_edge < self.high_edge:
            raise ValueError("low_edge must be below high_edge")

    @property
    def n_intervals(self) -> int:
        return self.block_intervals * self.n_blocks

    @property
    def objective_id(self) -> str:
        text = json.dumps({"fields": asdict(self), "kernel_version": KERNEL_VERSION},
                          sort_keys=True, separators=(",", ":"))
        return "v2-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


PRIMARY = V2Config()
