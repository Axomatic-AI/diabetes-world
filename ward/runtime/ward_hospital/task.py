"""Load one task: `task.json` (ward/tasks/task.schema.json), a `diabetesworld` case folder `patients/`.

The folder is for the hospital only: it holds true labels and stored patients. It is written by ward/tasks/convert.py.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from ward_common import (CONTRACT_VERSION, INTAKE_FIELDS, INTAKE_SIZE, LABELS, MANAGED_SIZE, ROUNDS, SCHEMA,
                         sha256_of)

from . import engine
from .panel import Panel

TASK, PATIENTS = "task.json", "patients"


class TaskError(ValueError):
    """The task folder is damaged, or was made for another release."""


class Task:
    def __init__(self, folder: "str | os.PathLike"):
        self.folder = Path(folder)
        try:
            doc = json.loads((self.folder / TASK).read_text(encoding="utf-8"))
            library = hashlib.sha256((self.folder / PATIENTS / "MANIFEST.json").read_bytes()).hexdigest()
        except (OSError, ValueError) as e:
            raise TaskError(f"no readable task in {self.folder}: {type(e).__name__}") from None
        if (doc.get("schema"), doc.get("contract_version")) != (SCHEMA["task"], CONTRACT_VERSION):
            raise TaskError("the task has another schema or contract version")
        if doc["engine_fingerprint"] != engine.fingerprint():
            raise TaskError("the task was made for another simulator")
        if doc["patients_sha256"] != library:                # that manifest holds the sha256 of every patient file
            raise TaskError("the stored patients are not the ones the task names")
        self.sha256 = sha256_of(doc)
        self.name, self.instance_id, self.order_ref = doc["task"], doc["instance_id"], doc["order_ref"]
        self.capacities = {k: int(doc["capacities"][k]) for k in ("reviews", "changes")}
        self.records = [{"id": r["id"], **{f: r["public"].get(f) for f in INTAKE_FIELDS}} for r in doc["intake"]]
        self.truth = {r["id"]: r["label"] for r in doc["intake"]}
        self.assigned = sorted(doc["managed"])
        self._fingerprints = doc["managed"]
        if not (len(self.records) == len(self.truth) == INTAKE_SIZE and len(self.assigned) == MANAGED_SIZE
                and set(self.assigned) <= set(self.truth) and set(self.truth.values()) <= set(LABELS)
                and doc["rounds"] == ROUNDS):
            raise TaskError("the task is inconsistent")

    def open_person(self, person: str) -> engine.Case:
        case = engine.open_case(person, self.folder / PATIENTS)
        if case.fingerprint != self._fingerprints[person]:
            raise TaskError("an opened person is not the one the task names")
        return case

    def open_panel(self) -> Panel:
        return Panel(self.assigned, self.open_person)
