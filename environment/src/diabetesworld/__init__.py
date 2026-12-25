"""Diabetes World: a simulation environment over stored synthetic diabetes patients.

    from diabetesworld import DiabetesWorld
    env = DiabetesWorld()
    env.reset("...")                      # a patient id from env.list_patients()
    result = env.step("MAINTAIN")

Synthetic research software. Not for clinical use.
"""
__version__ = "0.1.0rc3"

import json as _json
from pathlib import Path as _Path

from diabetesworld.env import DiabetesWorld
from diabetesworld.errors import (DiabetesWorldError, EpisodeOver, InvalidAction, NoMatchingPatient, NotAvailable,
                                  UnknownPatient)
from diabetesworld.runner import run_episodes
from diabetesworld.types import Action, EpisodeStatus, PatientInfo, StepResult

__all__ = ["DiabetesWorld", "PatientInfo", "StepResult", "EpisodeStatus", "Action", "DiabetesWorldError",
           "InvalidAction", "EpisodeOver", "NoMatchingPatient", "UnknownPatient", "NotAvailable", "run_episodes",
           "schema", "__version__"]

_SCHEMAS = _Path(__file__).resolve().parent / "schemas"


def schema(name: str) -> dict:
    """A JSON Schema (draft 2020-12) of the interface: "observation", "status", "step_result", "patient_report",
    "trajectory" or "patient_info"."""
    known = sorted(p.name.removesuffix(".schema.json") for p in _SCHEMAS.glob("*.schema.json"))
    if name not in known:
        raise ValueError(f"unknown schema {name!r}; available: {known}")
    return _json.loads((_SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
