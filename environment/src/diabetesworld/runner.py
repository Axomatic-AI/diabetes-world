"""Run a policy over stored patients and write one JSON line per episode."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Iterable

from diabetesworld.env import DiabetesWorld
from diabetesworld.types import Action, EpisodeStatus

Policy = Callable[[dict, dict, EpisodeStatus], "Action | str"]


def run_episodes(policy: Policy, patient_ids: Iterable[str] | None = None, *, seed: int | None = None,
                 out: str | Path | None = None, cases_dir: str | Path | None = None) -> list[dict]:
    """Play ``policy(observation, report, status) -> action`` to the end on each patient (default: all).

    A diagnosis case needs a diagnosis first: give the policy a ``diagnose(report) -> label`` attribute. Without
    it the case is recorded unplayed, with ``"skipped": "diagnosis_required"``. ``seed`` is the episode seed of
    every episode and ``cases_dir`` another case library. Returns the trajectories (no hidden truth) and, with ``out``, writes them as JSON Lines.
    Identical inputs give identical output.
    """
    if not callable(policy):
        raise TypeError(f"policy must be callable, got {type(policy).__name__}")
    if isinstance(patient_ids, str):
        raise TypeError("patient_ids must be a list of ids, not one string")
    env = DiabetesWorld(cases_dir=cases_dir)
    ids = [p.id for p in env.list_patients()] if patient_ids is None else list(patient_ids)
    diagnose = getattr(policy, "diagnose", None)
    results: list[dict[str, Any]] = []
    sink = open(out, "w", encoding="utf-8", newline="\n") if out is not None else None
    try:
        for pid in ids:
            env.reset(pid, seed=seed)
            if env.status.phase == "assessment" and diagnose is not None:
                env.submit_diagnosis(diagnose(env.patient_report()))
            while env.status.phase == "management":
                env.step(policy(env.observation, env.patient_report(), env.status))
            record = env.export_trajectory()
            if env.status.phase == "assessment":
                record["skipped"] = "diagnosis_required"
            results.append(record)
            if sink:
                sink.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
                sink.flush()
    finally:
        if sink:
            sink.close()
    return results
