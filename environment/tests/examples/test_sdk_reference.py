"""SDK_REFERENCE.md headings must equal the real signatures, and every public name must be documented."""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

import diabetesworld
from diabetesworld import DiabetesWorld, run_episodes

DOC = Path(__file__).resolve().parents[2] / "docs" / "SDK_REFERENCE.md"
pytestmark = pytest.mark.skipif(not DOC.is_file(), reason="documentation not present in this tree")


def render(name: str, fn) -> str:
    parts, star = [], False
    for p in inspect.signature(fn).parameters.values():
        if p.name == "self":
            continue
        if p.kind is p.VAR_KEYWORD:
            parts.append(f"**{p.name}")
            continue
        if p.kind is p.KEYWORD_ONLY and not star:
            parts.append("*")
            star = True
        parts.append(p.name if p.default is p.empty else f"{p.name}={p.default!r}")
    return f"{name}({', '.join(parts)})"


def test_documented_signatures_match_the_code():
    text = DOC.read_text("utf-8")
    headings = re.findall(r"^#{2,4} `([^`]+)`$", text, re.M)
    expected = {render(n, getattr(DiabetesWorld, n)) for n in
                ("list_patients", "random_patient", "reset", "available_labs", "request_lab", "submit_diagnosis",
                 "diagnosis_feedback", "available_actions", "step", "fork", "compare", "replay", "metrics",
                 "export_trajectory", "close", "patient_report")}
    expected |= {render("DiabetesWorld", DiabetesWorld.__init__), render("run_episodes", run_episodes)}
    for h in headings:
        if "(" in h:
            assert h in expected, f"documented signature differs from the code: {h}"
    assert expected <= set(headings), sorted(expected - set(headings))


def test_properties_and_names_are_documented():
    text = DOC.read_text("utf-8")
    for prop in ("patient_id", "observation", "status", "done", "replay_result"):
        assert f"#### `{prop}`" in text, prop
    for name in diabetesworld.__all__:
        if name != "__version__":
            assert name in text, name


def test_error_codes_in_the_reference_exist_in_the_code():
    src = "".join(p.read_text("utf-8") for p in Path(diabetesworld.__file__).parent.glob("*.py"))
    for code in ("bad_seed", "trajectory_schema", "too_many_actions", "no_episode", "closed", "diagnosis_empty",
                 "no_diagnosis_recorded", "scenario_not_offered", "no_matching_patient", "unknown_patient"):
        assert f'"{code}"' in src, code
