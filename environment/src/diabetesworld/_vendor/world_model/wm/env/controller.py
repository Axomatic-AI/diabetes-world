from __future__ import annotations

import math
from dataclasses import dataclass

from .profiles import Regimen

BOLUS_STEP_U = 0.05


@dataclass(frozen=True)
class Execution:
    basal_U: float
    bolus_U: float
    announced_cho_g: float
    basal_U_h: float
    icr_g_per_U: float

    @property
    def total_U(self) -> float:
        return self.basal_U + self.bolus_U


class BackgroundController:
    def __init__(self, bolus_step_U: float = BOLUS_STEP_U):
        if bolus_step_U <= 0:
            raise ValueError("bolus_step_U must be > 0")
        self.bolus_step_U = float(bolus_step_U)

    def execute(self, regimen: Regimen, *, dt_min: float, announced_cho_g: float = 0.0) -> Execution:
        if dt_min <= 0 or announced_cho_g < 0:
            raise ValueError("dt_min must be > 0 and announced_cho_g >= 0")
        basal = regimen.basal_U_h * dt_min / 60.0
        bolus = 0.0
        if announced_cho_g > 0:
            bolus = math.floor(announced_cho_g / regimen.icr_g_per_U / self.bolus_step_U + 0.5) \
                * self.bolus_step_U
        return Execution(basal, bolus, float(announced_cho_g), regimen.basal_U_h, regimen.icr_g_per_U)
