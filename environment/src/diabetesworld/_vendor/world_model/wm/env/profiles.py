from __future__ import annotations

import csv
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

import numpy as np

PROFILE_CATALOGUE_VERSION = "wm.profile_catalogue.v1"

N_LEVELS = 5
BASAL_MULTIPLIERS = (0.70, 0.85, 1.00, 1.15, 1.30)
ICR_MULTIPLIERS = (1.30, 1.15, 1.00, 0.87, 0.77)
DEFAULT_BASAL_LEVEL = 2
DEFAULT_MEAL_LEVEL = 2
BASAL_LABELS = ("basal_very_low", "basal_low", "basal_reference", "basal_high", "basal_very_high")
MEAL_LABELS = ("cover_very_low", "cover_low", "cover_reference", "cover_high", "cover_very_high")


class Action(IntEnum):
    MAINTAIN = 0
    BASAL_UP = 1
    BASAL_DOWN = 2
    MEAL_COVER_UP = 3
    MEAL_COVER_DOWN = 4


N_ACTIONS = len(Action)
_DELTAS = {Action.MAINTAIN: (0, 0), Action.BASAL_UP: (1, 0), Action.BASAL_DOWN: (-1, 0),
           Action.MEAL_COVER_UP: (0, 1), Action.MEAL_COVER_DOWN: (0, -1)}


@dataclass(frozen=True)
class Profile:
    basal_level: int = DEFAULT_BASAL_LEVEL
    meal_level: int = DEFAULT_MEAL_LEVEL

    def __post_init__(self):
        for n in ("basal_level", "meal_level"):
            v = getattr(self, n)
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < N_LEVELS:
                raise ValueError(f"{n} must be an int in [0,{N_LEVELS - 1}], got {v!r}")


@dataclass(frozen=True)
class Regimen:
    basal_U_h: float
    icr_g_per_U: float


@dataclass(frozen=True)
class ActionResult:
    action: object
    name: str
    status: str
    reason: str
    basal_level_before: int
    basal_level_after: int
    meal_level_before: int
    meal_level_after: int

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["action"] = self.action if isinstance(self.action, (int, str)) else repr(self.action)
        d["catalogue_version"] = PROFILE_CATALOGUE_VERSION
        return d


def _as_action(a):
    if isinstance(a, (bool, np.bool_)):
        return None
    if isinstance(a, (int, np.integer)) and 0 <= int(a) < N_ACTIONS:
        return Action(int(a))
    return None


def apply_action(profile: Profile, action) -> tuple[Profile, ActionResult]:
    a = _as_action(action)
    b0, m0 = profile.basal_level, profile.meal_level
    if a is None:
        return profile, ActionResult(
            repr(action) if not isinstance(action, (int, np.integer)) or isinstance(action, bool)
            else int(action), "INVALID", "REJECTED",
            f"action must be an int in 0..{N_ACTIONS - 1}", b0, b0, m0, m0)
    db, dm = _DELTAS[a]
    nb, nm = b0 + db, m0 + dm
    if a == Action.MAINTAIN:
        return profile, ActionResult(int(a), a.name, "MAINTAINED", "profile persists", b0, b0, m0, m0)
    if not (0 <= nb < N_LEVELS and 0 <= nm < N_LEVELS):
        axis = "basal" if db else "meal_cover"
        end = "highest" if (db > 0 or dm > 0) else "lowest"
        return profile, ActionResult(int(a), a.name, "NO_EFFECT",
                                     f"{axis} level already at {end} catalogue level", b0, b0, m0, m0)
    return Profile(nb, nm), ActionResult(int(a), a.name, "APPLIED", "moved one neighbouring level",
                                         b0, nb, m0, nm)


def resolve(profile: Profile, base_basal_U_h: float, base_icr_g_per_U: float) -> Regimen:
    return Regimen(float(base_basal_U_h) * BASAL_MULTIPLIERS[profile.basal_level],
                   float(base_icr_g_per_U) * ICR_MULTIPLIERS[profile.meal_level])


REGISTRY_COLUMNS = ("catalogue_version", "row_type", "axis", "level", "label", "multiplier",
                    "applies_to", "unit", "provenance", "note")
_NOTE = "SIMULATION ENGINEERING VALUE - not clinical dosing guidance"


def registry_rows() -> list[dict]:
    v = PROFILE_CATALOGUE_VERSION
    rows = []
    for i, (m, lab) in enumerate(zip(BASAL_MULTIPLIERS, BASAL_LABELS)):
        rows.append(dict(catalogue_version=v, row_type="level", axis="basal", level=i, label=lab,
                         multiplier=m, applies_to="basal_U_h = base_basal_U_h * multiplier",
                         unit="ratio", provenance="engineering_choice", note=_NOTE))
    for i, (m, lab) in enumerate(zip(ICR_MULTIPLIERS, MEAL_LABELS)):
        rows.append(dict(catalogue_version=v, row_type="level", axis="meal_cover", level=i, label=lab,
                         multiplier=m, applies_to="icr_g_per_U = base_icr_g_per_U * multiplier",
                         unit="ratio", provenance="engineering_choice", note=_NOTE))
    for axis, lvl in (("basal", DEFAULT_BASAL_LEVEL), ("meal_cover", DEFAULT_MEAL_LEVEL)):
        rows.append(dict(catalogue_version=v, row_type="default_level", axis=axis, level=lvl,
                         label="start level", multiplier="", applies_to="reset + warm-up baseline",
                         unit="level", provenance="engineering_choice", note=_NOTE))
    rows.append(dict(catalogue_version=v, row_type="step_rule", axis="both", level="",
                     label="one neighbouring level per action; end level => NO_EFFECT; no wrap",
                     multiplier="", applies_to="apply_action", unit="levels",
                     provenance="engineering_choice", note=_NOTE))
    rows.append(dict(catalogue_version=v, row_type="base_value", axis="basal", level="",
                     label="base_basal_U_h", multiplier="", applies_to="per-scenario reference basal",
                     unit="U/h", provenance="scenario_value",
                     note="drawn per patient (or world_seed R0); placeholder until T0 binding"))
    rows.append(dict(catalogue_version=v, row_type="base_value", axis="meal_cover", level="",
                     label="base_icr_g_per_U", multiplier="", applies_to="per-scenario reference ICR",
                     unit="g/U", provenance="scenario_value",
                     note="derived from the scenario physiology (see patient.py) or world_seed R0"))
    rows.append(dict(catalogue_version=v, row_type="controller", axis="meal_cover", level="",
                     label="bolus_step_U", multiplier=0.05, applies_to="bolus rounding in controller.py",
                     unit="U", provenance="engineering_choice", note=_NOTE))
    return rows


def write_registry_csv(path) -> Path:
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=REGISTRY_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(registry_rows())
    return path


if __name__ == "__main__":
    print(write_registry_csv(Path(__file__).with_name("profile_registry.csv")))
