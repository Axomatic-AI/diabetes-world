"""Names and limits of the Diabetes Ward interface (ward/CONTRACT.md). Standard library only, Python 3.11 or newer.

Installed in the hospital and the verifier, never in the agent workstation: the `ward` client needs none of it.
Grading constants live in the verifier.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

CONTRACT_VERSION = "diabetes-ward.contract.1"
FAMILY = "diabetes_ward_v1"
SCHEMA = {
    "task": "diabetes-ward.task.1",        # task.json, private input of the hospital
    "view": "dward.view.1",
    "receipt": "dward.receipt.1",
    "state": "dward.state.1",              # evidence/state.json
    "sealed": "dward.sealed.1",            # evidence/sealed.json
    "seal": "dward.seal.1",                # evidence/seal.json
    "calibration": "dward.calibration.1",  # private input of the verifier
    "grade": "dward.grade.1",              # details.json
    "packet": "dward.packet.1",            # AI SME evidence packet
}
LABELS = ("type_1", "type_2", "prediabetes", "no_diabetes")
ACTIONS = ("MAINTAIN", "BASAL_UP", "BASAL_DOWN", "MEAL_COVER_UP", "MEAL_COVER_DOWN")
HOLD = "MAINTAIN"
INTAKE_SIZE, MANAGED_SIZE, ROUNDS = 50, 20, 28
ROUND_MINUTES = 720
INTAKE_FIELDS = ("age_years", "sex", "bmi_kg_m2", "height_m", "weight_kg", "hba1c_percent")
BUDGETS = ((10, 5), (8, 4))                # (reviews, changes) per round of the released tasks
TERMINAL_CAUSES = ("completed", "closed_early", "agent_timeout", "engine_error", "infrastructure")
N_INTERVALS = 4032                         # 5-minute intervals in 14 days
LIMITS = {"request_bytes": 256 * 1024, "note_bytes": 2 * 1024, "flag_bytes": 2 * 1024,
          "handover_bytes": 32 * 1024, "evidence_bytes": 128 * 1024 * 1024}


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_of(obj: Any) -> str:
    return hashlib.sha256(canon(obj).encode("utf-8")).hexdigest()
