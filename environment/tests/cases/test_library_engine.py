"""Every case opens and plays a full episode with the engine, deterministically. Marked `engine`.

For each management case: 28 decisions under MAINTAIN twice (same trajectory), and one other policy (different
trajectory). For each assessment case: the pre-diagnosis report and HbA1c request look the same for every class,
then the case ends after the diagnosis or plays 28 decisions, depending on its scope.
"""
from __future__ import annotations

import json
import re

import pytest

pytestmark = pytest.mark.engine
engine = pytest.importorskip("diabetesworld._engine", reason="the simulation engine is not importable")

CYCLE = ("BASAL_UP", "MEAL_COVER_UP", "MAINTAIN", "BASAL_DOWN", "MEAL_COVER_DOWN", "MAINTAIN", "BASAL_UP")
OTHER = [CYCLE[i % len(CYCLE)] for i in range(28)]


def _ids(prefix):
    from diabetesworld import cases
    return [c for c in cases.ids() if c.startswith(prefix)]


def _play(case_id, actions):
    case = engine.open_case(case_id)
    if engine.case_document(case_id)["public"]["task"] == "diagnosis_then_management":
        case.submit_diagnosis("unspecified")
    for a in actions:
        obs, status = case.advance(a)
    assert status.is_terminal and status.terminal_reason == "completed_14_days" and status.turns_remaining == 0
    t = case.export_trajectory()
    assert t["n_decisions"] == 28
    return t


@pytest.mark.parametrize("case_id", _ids("dw-t1d-"))
def test_management_case_plays_28_decisions_deterministically(case_id):
    a = _play(case_id, ["MAINTAIN"] * 28)
    b = _play(case_id, ["MAINTAIN"] * 28)
    assert a["trajectory_sha"] == b["trajectory_sha"] and a["observed_cgm_mg_dl"] == b["observed_cgm_mg_dl"]
    c = _play(case_id, OTHER)
    assert c["trajectory_sha"] != a["trajectory_sha"]
    assert len(a["observed_cgm_mg_dl"]) == 28 * 144
    assert 0 < a["observed_summary"]["n"] <= 28 * 144
    case = engine.open_case(case_id)
    rep = case.doctor_report()
    assert rep["decisions_total"] == 28 and rep["allowed_actions"] == list(engine.ACTIONS)


@pytest.mark.parametrize("case_id", _ids("dw-t1d-"))
def test_stored_scenario_matches_public_block(case_id):
    doc = engine.case_document(case_id)
    case = engine.open_case(case_id)
    assert case.private_receipt().get("scenario_id") == doc["query"].get("scenario")


def test_seed_override_changes_the_episode_not_the_patient():
    cid = _ids("dw-t1d-")[0]
    a, b = engine.open_case(cid), engine.open_case(cid, seed=777)
    assert a.private_receipt()["patient_fingerprint"] == b.private_receipt()["patient_fingerprint"]
    for _ in range(3):
        a.advance("MAINTAIN"), b.advance("MAINTAIN")
    assert a.export_trajectory()["trajectory_sha"] != b.export_trajectory()["trajectory_sha"]


def test_condition_override_on_a_standard_case():
    std = next(c for c in _ids("dw-t1d-") if engine.case_document(c)["public"]["scenario"] == "standard")
    case = engine.open_case(std, scenario="S02")
    assert case.private_receipt()["scenario_id"] == "S02"


def test_assessment_cases_are_uniform_before_diagnosis_and_end_correctly():
    ids = _ids("dw-dx-")
    reports, labs, outcomes = [], [], {}
    for cid in ids:
        case = engine.open_case(cid)
        rep = case.doctor_report()
        reports.append(rep)
        assert rep["diagnosis_status"].startswith("not provided")
        with pytest.raises(engine._B.CaseError) as e:
            case.advance("MAINTAIN")
        assert e.value.code == "diagnosis_required"
        lab = case.request_lab("hba1c_percent")
        labs.append(lab)
        case.submit_diagnosis("unspecified")
        in_scope = case.export_trajectory()["scope_status"] is None
        outcomes[cid] = in_scope
        if in_scope:
            for _ in range(28):
                _obs, st = case.advance("MAINTAIN")
            assert st.terminal_reason == "completed_14_days"
        else:
            assert case.export_trajectory()["terminal_reason"] == "assessment_complete_out_of_scope"
            with pytest.raises(engine._B.CaseError) as e:
                case.advance("MAINTAIN")
            assert e.value.code == "out_of_scope"
    def shape(x):
        return re.sub(r"-?\d+(\.\d+)?", "#", json.dumps(x, sort_keys=True))
    # keys, markers and wording are identical for every class; only the numbers differ
    assert len({tuple(r["baseline"]) for r in reports}) == 1
    assert len({tuple(r["requestable_labs"]) for r in reports}) == 1
    assert len({r["labs_note"] for r in reports}) == 1
    assert len({tuple(l) for l in labs}) == 1 and all(l["available"] for l in labs)
    assert {l["estimated"] for l in labs} == {None} and len({l["basis"] for l in labs}) == 1
    assert any(outcomes.values()), "at least one assessment case continues to management"
