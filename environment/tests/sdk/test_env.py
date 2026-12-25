import dataclasses
import json

import pytest

import diabetesworld
from diabetesworld import (Action, DiabetesWorld, DiabetesWorldError, EpisodeOver, InvalidAction, NoMatchingPatient,
                           NotAvailable, UnknownPatient, cases)

from conftest import ALL, DIAGNOSIS, MANAGEMENT

FIRST = MANAGEMENT[0]
CYCLE = ["BASAL_UP", "MEAL_COVER_UP", "MAINTAIN", "BASAL_DOWN"] * 7


def start(env, pid):
    env.reset(pid)
    if env.status.phase == "assessment":
        env.submit_diagnosis("type_1")


def play(env, actions=CYCLE):
    out = []
    for a in actions:
        if env.status.phase != "management":
            break
        out.append(env.step(a))
    return out


def out_of_scope(pid):
    env = DiabetesWorld()
    start(env, pid)
    return env.done


@pytest.mark.parametrize("pid", ALL)
def test_every_case_opens_and_plays_to_its_end(env, pid):
    start(env, pid)
    assert env.patient_report()
    if env.done:
        assert env.status.terminal_reason == "assessment_complete_out_of_scope"
        assert env.status.terminated and env.observation is None and env.available_actions() == []
        with pytest.raises(EpisodeOver):
            env.step("MAINTAIN")
        return
    assert env.available_actions() == list(Action)
    results = play(env)
    assert len(results) == 28
    last = results[-1]
    assert last.terminated and not last.truncated and env.done
    assert last.status.turns_remaining == 0 and last.status.terminal_reason == "completed_14_days"
    assert env.available_actions() == []
    with pytest.raises(EpisodeOver) as e:
        env.step("MAINTAIN")
    assert e.value.code == "episode_over"


def test_reset_repeats_the_episode_and_seed_changes_it(env):
    def run(**kw):
        first = env.reset(FIRST, **kw)
        play(env)
        return first, env.export_trajectory()
    a, b = run(), run()
    assert a == b
    other = run(seed=999)[1]
    assert other["trajectory_sha"] != a[1]["trajectory_sha"] and other["reset_options"] == {"seed": 999}


def test_replay_of_a_trajectory_and_of_actions(env):
    for pid in (FIRST, *DIAGNOSIS):
        env.reset(pid)
        if env.status.phase == "assessment":
            env.request_lab("hba1c_percent")
            env.submit_diagnosis("type_1")
        play(env)
        t = json.loads(json.dumps(env.export_trajectory()))
        again = env.replay(t)
        assert again.export_trajectory() == t
        assert again.replay_result == {"identical": True, "same_platform": True, "max_abs_difference": 0.0,
                                       "discrete_differs": False}
    env.reset(FIRST, seed=4)
    assert env.replay(CYCLE[:5]).export_trajectory()["actions"] == CYCLE[:5]
    assert env.status.turn == 0


def test_scenarios_use_public_labels(env):
    labels = cases.scenario_labels()
    assert labels and "standard" not in labels
    for label, registry_id in labels.items():
        pid = env.list_patients(scenario=label, task="management_only")[0].id
        env.reset(pid, scenario=registry_id)
        play(env, CYCLE[:2])
        by_id = env.export_trajectory()
        env.reset(pid, scenario=label)
        play(env, CYCLE[:2])
        t = env.export_trajectory()
        assert t == by_id and t["reset_options"] == {"scenario": label}
        assert registry_id not in json.dumps([t, [p.to_dict() for p in env.list_patients()]])
        assert env.replay(t).replay_result["identical"]
    env.reset(FIRST, scenario="standard")
    with pytest.raises(NotAvailable) as e:
        env.reset(FIRST, scenario="challenge-z")
    assert e.value.code == "unknown_scenario" and "challenge-a" in str(e.value)
    assert not any(v in str(e.value) for v in labels.values())
    assert cases.public_scenarios("needs " + next(iter(labels.values()))) == "needs " + next(iter(labels))


def test_replay_reports_differences_and_never_raises(env):
    env.reset(FIRST)
    play(env, CYCLE[:3])
    t = json.loads(json.dumps(env.export_trajectory()))
    assert set(t["runtime"]) == {"sys_platform", "machine", "python", "numpy", "package"}
    other = json.loads(json.dumps(t))       # as if recorded elsewhere, last digits different
    other["runtime"]["sys_platform"] = "elsewhere"
    other["observed_cgm_mg_dl"][0] += 1e-9
    other["trajectory_sha"] = "0" * 64
    got = env.replay(other).replay_result
    assert not got["identical"] and not got["same_platform"] and not got["discrete_differs"]
    assert 0 < got["max_abs_difference"] < 1e-8
    other["steps"][0]["applied_status"] = "something else"
    assert env.replay(other).replay_result["discrete_differs"]
    assert env.replay(CYCLE[:2]).replay_result is None


def test_fork_is_independent(env):
    env.reset(FIRST)
    play(env, CYCLE[:10])
    before = env.export_trajectory()
    a, b = env.fork(), env.fork()
    play(a, ["BASAL_UP"] * 18)
    play(b, ["BASAL_DOWN"] * 18)
    assert env.export_trajectory() == before
    assert a.export_trajectory()["trajectory_sha"] != b.export_trajectory()["trajectory_sha"]
    play(env, ["BASAL_UP"] * 18)
    assert env.export_trajectory() == a.export_trajectory()


def test_compare(env):
    env.reset(FIRST)
    play(env, CYCLE[:2])
    before = env.export_trajectory()
    out = env.compare({"up": ["BASAL_UP"] * 26, "down": [Action.BASAL_DOWN] * 26, "short": ["MAINTAIN"] * 3})
    assert env.export_trajectory() == before
    assert out["up"]["terminated"] and out["up"]["actions"] == ["BASAL_UP"] * 26
    assert out["short"]["turn"] == 5 and not out["short"]["terminated"]
    assert out["up"]["trajectory_sha"] != out["down"]["trajectory_sha"]
    assert out["up"]["metrics"]["observed_cgm"] != out["down"]["metrics"]["observed_cgm"]
    json.dumps(out)
    with pytest.raises(InvalidAction):
        env.compare({"x": ["MAINTAIN"] * 27})
    with pytest.raises(InvalidAction):
        env.compare({"x": ["BOLUS"]})


@pytest.mark.parametrize("bad", [1, 0, None, "BOLUS", "maintain"])
def test_invalid_action(env, bad):
    env.reset(FIRST)
    with pytest.raises(InvalidAction) as e:
        env.step(bad)
    assert e.value.code == "action_not_named" and env.status.turn == 0


def test_errors(env):
    with pytest.raises(NotAvailable):
        env.step("MAINTAIN")
    with pytest.raises(UnknownPatient):
        env.reset("nobody")
    with pytest.raises(ValueError):
        env.list_patients(height="tall")
    assert env.list_patients(tag="no-such-tag") == []
    with pytest.raises(NoMatchingPatient) as e:
        env.random_patient(sex="no-such-value")
    assert "available values" in str(e.value)
    env.reset(FIRST)
    with pytest.raises(NotAvailable):
        env.request_lab("hba1c_percent")
    with pytest.raises(NotAvailable):
        env.diagnosis_feedback()
    with pytest.raises(DiabetesWorldError):
        env.reset(FIRST, scenario="S99")
    with pytest.raises(DiabetesWorldError):
        env.reset(FIRST, seed=-1)
    assert env.status.turn == 0
    env.close()
    with pytest.raises(NotAvailable):
        env.patient_report()


def test_assessment_looks_the_same_for_every_diagnosis_case():
    shapes = []
    for pid in DIAGNOSIS:
        env = DiabetesWorld()
        assert env.reset(pid) is None
        assert env.status.phase == "assessment" and env.available_actions() == []
        for call in (env.fork, lambda: env.step("MAINTAIN"), lambda: env.compare({"a": []}), env.diagnosis_feedback,
                     lambda: env.reset(pid, scenario="S02")):
            with pytest.raises(NotAvailable):
                call()
        t = env.export_trajectory()
        shapes.append((sorted(t), t["metrics"], env.status, env.available_labs()))
    assert all(s == shapes[0] for s in shapes)
    env.submit_diagnosis("type_1")
    assert set(env.diagnosis_feedback()) == {"submitted", "reference_class", "match", "proxy_label"}
    with pytest.raises(NotAvailable):
        env.submit_diagnosis("type_2")


def keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k).lower()
            yield from keys(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from keys(v)


HIDDEN = ("seed", "scenario", "difficulty", "hidden", "latent", "reward", "true_", "reference_class", "theta",
          "fingerprint", "case_id", "digest", "rng", "query", "checkpoint", "truth", "stamp", "recipe", "step_tuple")
HIDDEN_NAMES = {"basal_u", "bolus_u", "meal_g"}      # the exact keys of the insulin and meal tracks


@pytest.mark.parametrize("pid", ALL)
def test_no_hidden_keys_without_asking(env, pid):
    env.reset(pid)
    seen = [env.patient_report()]
    if env.status.phase == "assessment":
        seen += [env.export_trajectory(), env.request_lab("hba1c_percent"), env.submit_diagnosis("type_1")]
    for result in play(env):
        seen += [result.observation, result.info, dataclasses.asdict(result.status)]
    exported = env.export_trajectory()
    exported.pop("reset_options")            # the caller's own arguments
    seen += [env.patient_report(), env.observation, exported, env.metrics()]
    assert not [k for k in keys(seen) if k in HIDDEN_NAMES or any(h in k for h in HIDDEN)]
    hidden = env.export_trajectory(include_hidden=True)["hidden"]
    fingerprint = hidden["patient_fingerprint"]
    assert fingerprint not in json.dumps(seen, default=str)
    info = [p.to_dict() for p in env.list_patients()]
    # PatientInfo has a public "scenario" field; nothing else hidden may appear
    assert not [k for k in keys(info) if k != "scenario" and any(h in k for h in HIDDEN)]
    if "true_glucose_mg_dl" in hidden:
        assert env.metrics(include_hidden=True)["true_glucose"]["n"] == len(hidden["true_glucose_mg_dl"])


def test_random_patient_is_seeded():
    picks = [[DiabetesWorld(seed=7).random_patient().id for _ in range(3)] for _ in range(2)]
    assert picks[0] == picks[1]


def test_damaged_case_file_is_refused(tmp_path, monkeypatch):
    for f in cases.CASES_DIR.glob("*.json"):
        (tmp_path / f.name).write_bytes(f.read_bytes() + (b"" if f.name == "MANIFEST.json" else b" "))
    monkeypatch.setattr(cases, "CASES_DIR", tmp_path)
    with pytest.raises(DiabetesWorldError) as e:
        DiabetesWorld().reset(FIRST)
    assert e.value.code == "case_corrupt"


def test_version():
    assert diabetesworld.__version__ == "0.1.0rc3"
