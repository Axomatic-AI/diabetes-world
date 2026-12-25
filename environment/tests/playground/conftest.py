"""Playground tests: the real app, the real case library and the real engine, through the framework's test client."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

try:
    import diabetesworld  # noqa: F401  (installed package)
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from playground_client import Client  # noqa: E402

from diabetesworld import DiabetesWorld  # noqa: E402


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    return Client(data_dir)


@pytest.fixture(scope="session")
def patients():
    with DiabetesWorld() as env:
        return env.list_patients()


@pytest.fixture(scope="session")
def managed(patients):
    """Standard-conditions patients whose diagnosis is supplied."""
    return [p.id for p in patients if p.task == "management_only"]


@pytest.fixture(scope="session")
def diagnosis_cases(patients):
    """-> {patient id: reference class}. Read through the SDK only."""
    out = {}
    with DiabetesWorld() as env:
        for p in patients:
            if p.task == "diagnosis_then_management":
                env.reset(p.id)
                env.submit_diagnosis("unknown")
                out[p.id] = env.diagnosis_feedback()["reference_class"]
    return out
