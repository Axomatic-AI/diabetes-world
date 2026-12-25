"""The one place where the playground meets the simulator package: which patients are stored, and opening one.

Every case comes from the shipped library; no patient is ever created here.
"""
from __future__ import annotations

from dataclasses import asdict

from diabetesworld import DiabetesWorld, _engine


def patients() -> list[dict]:
    """The public block of every stored patient, in library order."""
    with DiabetesWorld() as env:
        return [asdict(p) for p in env.list_patients()]


def open_case(patient_id: str):
    """A new native case at decision 0 for this stored patient."""
    return _engine.open_case(patient_id)


def refusals() -> tuple:
    """The simulator's refusal exception types (each carries .code)."""
    return _engine.REFUSALS


def trajectory(patient_id: str, labs, diagnosis, actions) -> dict:
    """The run in the SDK's own trajectory format: the same choices played again through `DiabetesWorld`."""
    with DiabetesWorld() as env:
        env.reset(patient_id)
        for name in labs:
            env.request_lab(name)
        if diagnosis is not None:
            env.submit_diagnosis(diagnosis)
        for action in actions:
            env.step(action)
        return env.export_trajectory()
