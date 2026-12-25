"""Misuse, messages, configurable locations and the published schemas."""
import copy
import dataclasses
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import diabetesworld
from diabetesworld import DiabetesWorld, DiabetesWorldError, InvalidAction, NotAvailable, cases, run_episodes
from diabetesworld.cli import main

from conftest import ALL, DIAGNOSIS, MANAGEMENT

FIRST = MANAGEMENT[0]
INTERNAL = re.compile(r"wm\.|diabetesgym|t0q|p0-|rel-|draw|generator|pool", re.IGNORECASE)
PACKAGE = Path(diabetesworld.__file__).resolve().parent


def refusals():
    """Every refusal a caller can reach, as (name, function of an environment)."""
    def at(pid, then, **kw):
        def run(env):
            env.reset(pid, **kw)
            then(env)
        return run

    def over(env):
        env.reset(FIRST)
        for _ in range(28):
            env.step("MAINTAIN")
        env.step("MAINTAIN")

    def forked_over(env):
        with pytest.raises(DiabetesWorldError):
            over(env)
        env.fork()

    def dx(then):
        def run(env):
            env.reset(DIAGNOSIS[0])
            env.submit_diagnosis("type_1")
            then(env)
        return run

    yield "over", over
    yield "fork_over", forked_over
    yield "compare_over", lambda e: (e.reset(FIRST), [e.step("MAINTAIN") for _ in range(28)], e.compare({}))
    yield "bad_action", at(FIRST, lambda e: e.step("BOLUS"))
    yield "early_step", at(DIAGNOSIS[0], lambda e: e.step("MAINTAIN"))
    for pid in DIAGNOSIS:           # one of them ends after assessment
        yield f"after_dx_{pid}", lambda e, p=pid: (e.reset(p), e.submit_diagnosis("x"),
                                                   [e.step("MAINTAIN") for _ in range(29)])
    yield "lab_management", at(FIRST, lambda e: e.request_lab("hba1c_percent"))
    yield "lab_unknown", at(DIAGNOSIS[0], lambda e: e.request_lab("c_peptide_nmol_l"))
    yield "lab_closed", dx(lambda e: e.request_lab("hba1c_percent"))
    yield "dx_management", at(FIRST, lambda e: e.submit_diagnosis("type_1"))
    yield "dx_twice", dx(lambda e: e.submit_diagnosis("type_1"))
    yield "dx_empty", at(DIAGNOSIS[0], lambda e: e.submit_diagnosis("  "))
    yield "feedback_early", at(DIAGNOSIS[0], lambda e: e.diagnosis_feedback())
    yield "scenario_on_dx", lambda e: e.reset(DIAGNOSIS[0], scenario="challenge-a")
    for i, kw in enumerate(({"scenario": "S99"}, {"engine": "nope"}, {"profile": "nope"}, {"profile": "TRAINING"},
                            {"profile": "CHALLENGE"}, {"profile": "REALISTIC", "scenario": "S02"},
                            {"engine": "b_v2", "scenario": "S02"}, {"seed": -1}, {"seed": 2**70})):
        yield f"reset_{i}", lambda e, k=kw: e.reset(FIRST, **k)
    for scenario in ("S04", "S09", "S10", "S11"):       # trait-conditioned: some patient is not eligible
        yield f"ineligible_{scenario}", lambda e, s=scenario: [e.reset(p, scenario=s) for p in MANAGEMENT[:8]]


def test_no_refusal_names_anything_internal():
    codes = {}
    for name, call in refusals():
        try:
            call(DiabetesWorld())
        except DiabetesWorldError as e:
            codes[e.code] = str(e)
    for code, message in codes.items():
        assert not INTERNAL.search(message), message
    assert codes["patient_ineligible"].endswith("choose another patient or condition")
    assert {"episode_over", "cannot_fork", "action_not_named", "diagnosis_required", "lab_not_requestable",
            "labs_closed", "unknown_engine", "unknown_scenario", "BAD_SEED"} <= set(codes), sorted(codes)
    with pytest.raises(DiabetesWorldError) as e:
        DiabetesWorld().reset(FIRST, scenario="S99")
    assert "challenge-a" in e.value.message and "Registry ids" in e.value.message


def test_every_engine_message_is_filtered():
    from diabetesworld import _engine
    for text in ("see wm.v7.elig.x", "Request a demographic draw", "cohort POOL", "rel-t0q-1"):
        assert _engine.product_message("anything", text) == "the simulator refused this request"


def test_misuse_is_reported_cleanly():
    env = DiabetesWorld()
    before = (lambda: env.step("MAINTAIN"), lambda: env.status, env.patient_report, env.available_labs, env.fork,
              lambda: env.request_lab("x"), lambda: env.submit_diagnosis("x"), env.diagnosis_feedback,
              lambda: env.compare({}), lambda: env.replay([]), env.metrics, env.export_trajectory)

    def all_refused():
        for call in before:
            with pytest.raises(NotAvailable):
                call()
        assert env.observation is None and env.done is False and env.available_actions() == []

    all_refused()
    env.reset(FIRST)
    for bad in ([], None, "x", {"a": "MAINTAIN"}, {"a": None}):
        with pytest.raises(TypeError):
            env.compare(bad)
    for bad in (None, 5, "MAINTAIN"):
        with pytest.raises(TypeError):
            env.replay(bad)
    with pytest.raises(DiabetesWorldError) as e:
        env.replay({"schema": "diabetesworld.trajectory.1"})
    assert e.value.code == "trajectory_incomplete"
    good = env.export_trajectory()
    for broken in ({**good, "actions": "MAINTAIN"}, {**good, "reset_options": {"x": 1}}, {}):
        with pytest.raises(DiabetesWorldError):
            env.replay(broken)
    env.step("MAINTAIN")
    with pytest.raises(InvalidAction) as e:
        env.compare({"full": ["MAINTAIN"] * 28})
    assert "only 27 decisions remain" in str(e.value) and "reset()" in str(e.value)
    for copier in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError, match=r"fork\(\).*replay\(\)"):
            copier(env)
    for kw in ({"scenario": 5}, {"profile": []}, {"engine": 1}):
        with pytest.raises(TypeError):
            env.reset(FIRST, **kw)
    with pytest.raises(TypeError):
        run_episodes("MAINTAIN")
    with pytest.raises(TypeError):
        run_episodes(lambda *a: "MAINTAIN", FIRST)
    env.close()
    env.close()
    before = (*before, lambda: env.reset(FIRST))
    all_refused()


def test_cli_messages(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0 and capsys.readouterr().out.strip() == diabetesworld.__version__
    assert main(["patients", "--sex", "robot"]) == 2
    err = capsys.readouterr().err
    assert "female" in err and "male" in err
    assert main(["run", "--scenario", "challenge-z"]) == 2 and "challenge-a" in capsys.readouterr().err
    assert DiabetesWorld().list_patients(sex="robot") == []
    for command in ("patients", "run"):
        with pytest.raises(SystemExit):
            main([command, "--help"])
        out = capsys.readouterr().out
        assert all("--" + f.replace("_", "-") in out for f in cases.FILTERS)
    for port in ("0", "70000", "-1", "x"):
        assert main(["playground", "--port", port]) == 2
        assert len(capsys.readouterr().err.strip().splitlines()) == 1


def copy_library(tmp_path, ids):
    manifest = json.loads((cases.CASES_DIR / "MANIFEST.json").read_text(encoding="utf-8"))
    manifest["cases"] = [r for r in manifest["cases"] if r["id"] in ids]
    for row in manifest["cases"]:
        shutil.copy(cases.CASES_DIR / row["file"], tmp_path / row["file"])
    (tmp_path / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path


def test_another_case_library(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cases.CASES_DIR_VARIABLE, raising=False)
    library = copy_library(tmp_path, {FIRST})
    env = DiabetesWorld(cases_dir=library)
    assert [p.id for p in env.list_patients()] == [FIRST]
    env.reset()
    env.step("BASAL_UP")
    assert env.fork().list_patients() == env.list_patients()
    assert env.replay(env.export_trajectory()).replay_result["identical"]
    assert [r["patient_id"] for r in run_episodes(lambda *a: "MAINTAIN", cases_dir=library)] == [FIRST]
    assert main(["patients", "--cases-dir", str(library)]) == 0 and "1 patient(s)" in capsys.readouterr().out
    assert len(DiabetesWorld().list_patients()) == len(ALL)
    monkeypatch.setenv(cases.CASES_DIR_VARIABLE, str(library))
    assert [p.id for p in DiabetesWorld().list_patients()] == [FIRST]
    from diabetesworld import _engine
    assert _engine.case_document(FIRST)["case_id"] == FIRST
    with pytest.raises(DiabetesWorldError) as e:
        DiabetesWorld(cases_dir=library / "nowhere").list_patients()
    assert e.value.code == "library_unreadable"
    (library / f"{FIRST}.json").write_bytes(b"{}")
    with pytest.raises(DiabetesWorldError) as e:
        DiabetesWorld(cases_dir=library).reset(FIRST)
    assert e.value.code == "case_corrupt"


NO_WRITES = r"""
import os, sys, tempfile
writes = []
def guard(event, args):
    if event == "open" and isinstance(args[2], int) and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND):
        writes.append(("open", str(args[0])))
    elif event in ("subprocess.Popen", "os.system", "os.mkdir", "os.remove", "os.rename", "os.rmdir", "tempfile.mkdtemp", "tempfile.mkstemp"):
        writes.append((event, str(args[0])))
def refuse(*a, **k):
    raise AssertionError("temporary files are not allowed")
for name in ("mkdtemp", "mkstemp", "gettempdir", "TemporaryFile", "NamedTemporaryFile", "TemporaryDirectory"):
    setattr(tempfile, name, refuse)
import numpy, platform
platform.platform(), platform.machine()     # the engine records these; on Windows CPython starts `ver` once for them
sys.addaudithook(guard)
from diabetesworld import DiabetesWorld
env = DiabetesWorld()
env.reset(sys.argv[1])
while env.status.phase == "management":
    env.step("MAINTAIN")
env.export_trajectory(include_hidden=True)
print(writes)
"""


def test_an_episode_writes_nothing(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DG_", "PYTHON", "DIABETESWORLD_"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if "site-packages" not in str(PACKAGE):
        env["PYTHONPATH"] = str(PACKAGE.parent)
    run = subprocess.run([sys.executable, "-c", NO_WRITES, FIRST], capture_output=True, text=True, env=env,
                         cwd=tmp_path)
    assert run.returncode == 0 and run.stdout.strip() == "[]", run.stdout + run.stderr[-3000:]
    assert not list(tmp_path.iterdir())


NAMES = ("observation", "status", "step_result", "patient_report", "trajectory", "patient_info")


def test_schemas_are_published():
    docs = Path(__file__).resolve().parents[2] / "docs" / "schemas"
    for name in NAMES:
        assert diabetesworld.schema(name)["$schema"].endswith("2020-12/schema")
        if docs.is_dir():
            assert json.loads((docs / f"{name}.schema.json").read_text(encoding="utf-8")) == diabetesworld.schema(name)
    with pytest.raises(ValueError):
        diabetesworld.schema("nope")


@pytest.mark.parametrize("pid", ALL)
def test_everything_validates_against_the_schemas(pid):
    jsonschema = pytest.importorskip("jsonschema")          # test-only: pip install the `test` extra
    check = {n: jsonschema.Draft202012Validator(diabetesworld.schema(n)).validate for n in NAMES}
    for name in NAMES:
        jsonschema.Draft202012Validator.check_schema(diabetesworld.schema(name))
    env = DiabetesWorld()
    plain = lambda x: json.loads(json.dumps(x))
    check["patient_info"](next(p for p in env.list_patients() if p.id == pid).to_dict())

    def look():
        check["patient_report"](plain(env.patient_report()))
        check["status"](plain(dataclasses.asdict(env.status)))
        check["trajectory"](env.export_trajectory())
        check["trajectory"](env.export_trajectory(include_hidden=True))

    env.reset(pid)
    look()
    if env.status.phase == "assessment":
        env.request_lab("hba1c_percent")
        look()
        env.submit_diagnosis("type_1")
        look()
    while env.status.phase == "management":
        check["observation"](plain(env.observation))
        result = env.step(["BASAL_UP", "MEAL_COVER_DOWN", "MAINTAIN"][env.status.turn % 3])
        check["step_result"](plain(dataclasses.asdict(result)))
        check["observation"](plain(result.observation))
    look()
