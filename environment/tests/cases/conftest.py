"""Shared helpers for the case library tests."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "diabetesworld" / "data" / "cases"


def library_dir() -> Path:
    """The case library next to this checkout, else the one inside the installed package. DW_CASES_DIR overrides both."""
    if os.environ.get("DW_CASES_DIR"):
        return Path(os.environ["DW_CASES_DIR"])
    if (SRC / "MANIFEST.json").is_file():
        return SRC
    import diabetesworld
    return Path(diabetesworld.__file__).resolve().parent / "data" / "cases"


@pytest.fixture(scope="session")
def cases_dir() -> Path:
    return library_dir()


@pytest.fixture(scope="session")
def manifest(cases_dir) -> dict:
    return json.loads((cases_dir / "MANIFEST.json").read_text("utf-8"))


@pytest.fixture(scope="session")
def docs(cases_dir, manifest) -> dict:
    return {row["id"]: json.loads((cases_dir / row["file"]).read_text("utf-8")) for row in manifest["cases"]}


def pytest_configure(config):
    config.addinivalue_line("markers", "engine: needs the simulation engine (runs a full episode per case; about a minute)")
