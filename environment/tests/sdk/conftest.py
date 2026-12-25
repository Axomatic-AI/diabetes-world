import sys
from pathlib import Path

import pytest

try:
    import diabetesworld  # noqa: F401  (an installed package wins)
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from diabetesworld import DiabetesWorld  # noqa: E402

PATIENTS = DiabetesWorld().list_patients()
ALL = [p.id for p in PATIENTS]
MANAGEMENT = [p.id for p in PATIENTS if p.task == "management_only"]
DIAGNOSIS = [p.id for p in PATIENTS if p.task == "diagnosis_then_management"]


@pytest.fixture
def env():
    with DiabetesWorld(seed=1) as e:
        yield e
