"""Plain data types of the public interface."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class Action(str, Enum):
    """The five treatment actions. One action is applied per 12-hour decision."""

    MAINTAIN = "MAINTAIN"
    BASAL_UP = "BASAL_UP"
    BASAL_DOWN = "BASAL_DOWN"
    MEAL_COVER_UP = "MEAL_COVER_UP"
    MEAL_COVER_DOWN = "MEAL_COVER_DOWN"


@dataclass(frozen=True)
class PatientInfo:
    """Public facts about a stored case. Contains no hidden simulator state."""

    id: str
    title: str
    task: str                      # "management_only" | "diagnosis_then_management"
    summary: str
    age_band: str
    sex: str
    bmi_band: str
    scenario: str
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "tags": list(self.tags)}


@dataclass(frozen=True)
class EpisodeStatus:
    """Where the episode stands. The last four fields describe the most recent step."""

    phase: str                     # "assessment" | "management" | "finished"
    turn: int
    turns_remaining: int
    terminated: bool = False
    truncated: bool = False
    terminal_reason: str | None = None
    requested_action: str | None = None
    applied_status: str | None = None
    cap_hit: bool = False
    action_note: str | None = None


@dataclass(frozen=True)
class StepResult:
    observation: dict[str, Any]
    terminated: bool
    truncated: bool
    status: EpisodeStatus
    info: dict[str, Any]
