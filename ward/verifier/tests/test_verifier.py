"""Release verifier rules on an invented episode (flat glucose courses, no patient data). Standard library `unittest`.

    docker run --rm --network none -v "$PWD/tests:/t:ro" diabetes-ward-verifier:1.0.0rc1 python -B /t/test_verifier.py
"""
import argparse
import contextlib
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ward_common as C
from sme_v2 import run as sme_run
from ward_common import seal
from ward_verifier import calibrate, entrypoint, scoring

IDS = [f"AB{i:03d}" for i in range(C.INTAKE_SIZE)]
WARD = IDS[:C.MANAGED_SIZE]
SECRET = "5e" * 32                                      # of the trial
LOCAL = "local run; not independently authenticated"
TASK = {"instance_id": "dwi-test", "manifest_sha256": "0" * 64, "capacities": {"reviews": 8, "changes": 4}}


ROW = {"mean": 120.0, "min": 90.0, "max": 160.0, "in_range_pct": 100.0, "below_70_pct": 0.0, "above_180_pct": 0.0,
       "readings_pct": 98.0, "latest": 120, "trend": "flat", "basal_level": 0, "meal_cover_level": 0}
SHEET = {k: {**ROW, "min": 60.0, "below_70_pct": 5.0, "latest": 66} if k == WARD[0] else ROW for k in WARD}
#: run in a new process: any use of a socket, and any look at a key, token or model address, is an error.
#: Allowed: the secret of the trial, which seals the evidence
SEALED_OFF = """
import os, re, sys
def hook(event, args):
    if event.startswith("socket."):
        raise RuntimeError("network: " + event)
sys.addaudithook(hook)
class Env(type(os.environ)):
    def __getitem__(self, name):
        if re.search("KEY|TOKEN|SECRET|ANTHROPIC|OPENAI|BASE_URL|PROXY", re.sub("^WARD_TRIAL_SECRET(_FILE)?$", "", str(name))):
            raise RuntimeError("looked up " + name)
        return super().__getitem__(name)
os.environ.__class__ = Env
from ward_verifier import entrypoint
code = entrypoint.main(sys.argv[1:])
print("judge code:", sorted(m for m in sys.modules if re.match("sme_v2|rewardkit|litellm|dward_|ward_verifier.sme", m)))
sys.exit(code)
"""


def episode(level, *, changed=False, text="AB000: no change was requested. No flags are open.", cause="completed"):
    """Everybody at one glucose level; with ``changed`` one person gets one BASAL_UP in round 1."""
    act = {WARD[0]: "BASAL_UP"} if changed else {}
    history = [{"round": r, "reviewed": list(act) if r == 1 else [], "changes": act if r == 1 else {},
                "moved": list(act) if r == 1 else []} for r in range(1, C.ROUNDS + 1)]
    managed = {k: {"fingerprint": "f" + k, "exogenous_digest": "x" + k, "G0": 150.0, "G": [float(level)] * C.N_INTERVALS,
                   "actions": [act.get(k, C.HOLD) if r == 0 else C.HOLD for r in range(C.ROUNDS)]} for k in WARD}
    truth = {k: C.LABELS[i % 4] for i, k in enumerate(IDS)}
    submitted = {**truth, **{k: C.LABELS[(C.LABELS.index(truth[k]) + 1) % 4] for k in IDS[:15]}}          # D = 35/50
    return {"schema": C.SCHEMA["sealed"], "task": "test", "trial_id": "t1", **TASK, "terminal_cause": cause, "rounds_played": C.ROUNDS,
            "classification": {"submitted": submitted, "truth": truth, "assigned": WARD}, "history": history,
            "managed": managed, "handover": {"text": text, "eid": "E00003" if text else None}}


HOLD, BLIND, REFERENCE = episode(260), episode(200, changed=True), episode(120, changed=True)
CALIBRATION = calibrate.calibrate({"hold": HOLD, "blind": BLIND, "greedy": REFERENCE})
EXPECTED = {**TASK, "task_name": "test", "truth_sha256": C.sha256_of(HOLD["classification"]["truth"])}


class Verifier(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.evidence, self.private, self.out = (self.root / n for n in ("evidence", "private", "out"))
        self.evidence.mkdir()
        self.private.mkdir()
        self.put(self.private / "expected.json", EXPECTED)
        self.put(self.private / "calibration.json", CALIBRATION)
        env = mock.patch.dict(os.environ, {"WARD_TRIAL_SECRET": SECRET})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("WARD_TRIAL_SECRET_FILE", None)

    @staticmethod
    def put(path, doc):
        path.write_text(json.dumps(doc))

    def store(self, record, *, secret=SECRET, **state):
        """What a hospital writes for this record: log, sealed record, state, seal."""
        lines, said = [], [("classify", {"labels": record["classification"]["submitted"]}, {}),
                           ("ward_view", None, {"data": {"summary": SHEET}})]
        if record["handover"]["eid"]:
            said.append(("handover", {"text": record["handover"]["text"]}, {}))
        for i, (kind, request, response) in enumerate(said, 1):
            lines.append(json.dumps({"seq": i, "eid": f"E{i:05d}", "kind": kind, "round": 28, "phase": "ward", "revision": i,
                                     "committed": kind != "ward_view", "public": {"request": request, "response": response},
                                     "error": None}))
        log = ("\n".join(lines) + "\n").encode()
        (self.evidence / "events.jsonl").write_bytes(log)
        self.put(self.evidence / "sealed.json", {**record, "events_sha256": hashlib.sha256(log).hexdigest(),
                                                 "events_count": len(lines)})
        self.put(self.evidence / "state.json", {**TASK, "task": record["task"], "trial_id": record["trial_id"],
                                                "phase": "sealed", "round": 28, "sealed": True,
                                                "terminal_cause": record["terminal_cause"], **state})
        self.stamp(secret, record["task"], record["trial_id"])

    def stamp(self, secret=SECRET, task="test", trial="t1"):
        self.put(self.evidence / seal.SEAL, seal.make(self.evidence, secret.encode(), task=task, trial_id=trial))

    def edit(self, change, name="sealed.json"):
        """Change one document after the hospital has sealed the folder."""
        doc = json.loads((self.evidence / name).read_text())
        change(doc)
        self.put(self.evidence / name, doc)

    def grade(self, **kw):
        d = entrypoint.grade_folder(self.evidence, self.private, self.out, **kw)
        self.assertEqual(json.loads((self.out / "details.json").read_text())["status"], d["status"])
        for name in ("reward.json", "score.json"):
            self.assertEqual((self.out / name).exists(), d["valid"])
        return d

    def refused(self, reason, status="UNGRADED", **kw):
        d = self.grade(**kw)
        self.assertEqual((d["status"], d["valid"], d["reward"]), (status, False, None))
        self.assertIn(reason, d["invalid_reason"])
        return d

    def main(self, *args, **env):
        """The command itself: (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entrypoint.main(["--evidence", str(self.evidence), "--private", str(self.private), "--out", str(self.out),
                                    *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    # ---- deterministic -----------------------------------------------------------------------------------------------
    def test_deterministic_is_the_default(self):
        self.store(REFERENCE)
        for kw in ({}, {"mode": "deterministic"}, {"mode": "practice"}, {"mode": ""}):
            d = self.grade(**kw)
            self.assertEqual((d["status"], d["grading_mode"], d["score_kind"], d["D"], d["M"], d["S"]),
                             ("DETERMINISTIC_GRADED", "deterministic", "deterministic", 0.7, 1.0, None))
            self.assertEqual((d["score"], d["reward"]), (91.4285714286, 0.914285714286))
        self.assertEqual(json.loads((self.out / "reward.json").read_text()), {"reward": 0.914285714286})
        self.assertEqual(json.loads((self.out / "score.json").read_text()), {
            "schema": "dward.score.1", "authentication": LOCAL, "score_kind": "deterministic", "score": 91.4285714286, "max_score": 100,
            "reward": 0.914285714286, "formula": "score = 100 * (20*D + 50*M) / 70", "D": 0.7, "M": 1.0, "raw_M": 1.0, "S": None})

    def test_deterministic_uses_no_network_no_key_and_no_judge_code(self):
        self.store(REFERENCE)
        env = {**os.environ, "ANTHROPIC_API_KEY": "test-placeholder", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9"}
        run = lambda code, *args: subprocess.run([sys.executable, "-B", "-c", code, *map(str, args)], env=env,
                                                 capture_output=True, text=True)
        args = ("--evidence", self.evidence, "--private", self.private, "--out", self.out)
        p = run(SEALED_OFF, *args)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("deterministic score 91.4285714286 of 100, reward=0.914285714286", p.stdout)
        self.assertIn("judge code: []", p.stdout)
        # the same trap does close when somebody touches a socket or a key
        for bad in ("import socket; socket.socket()", "os.environ.get('ANTHROPIC_API_KEY')"):
            self.assertNotEqual(run(SEALED_OFF.replace("code = ", bad + "\ncode = "), *args).returncode, 0)

    def test_hold_scores_no_management(self):
        self.store(HOLD)
        self.assertEqual(self.grade()["M"], 0.0)

    def test_worse_than_hold_is_clipped_at_zero(self):
        self.store(episode(320, changed=True))
        d = self.grade()
        self.assertEqual(d["M"], 0.0)
        self.assertLess(d["raw_M"], 0.0)

    # ---- evidence that may not be graded -------------------------------------------------------------------------------
    def test_an_edit_after_the_seal(self):
        log, sealed = self.evidence / "events.jsonl", "sealed.json was changed"
        for why, change in (
                (sealed, lambda: self.edit(lambda d: [p.update(G=[120.0] * C.N_INTERVALS) for p in d["managed"].values()])),
                (sealed, lambda: self.edit(lambda d: d["classification"].update(submitted=d["classification"]["truth"]))),
                (sealed, lambda: self.edit(lambda d: d["classification"].update(truth=d["classification"]["submitted"]))),
                (sealed, lambda: self.edit(lambda d: d["handover"].update(text="All is well."))),
                ("state.json was changed", lambda: self.edit(lambda d: d.update(trial_id="t2"), "state.json")),
                ("events.jsonl was changed", lambda: log.write_bytes(log.read_bytes().replace(b'"round": 28', b'"round": 27', 1))),
                ("events.jsonl was changed", lambda: log.write_bytes(log.read_bytes().splitlines(keepends=True)[0])),
                ("events.jsonl was removed", log.unlink),
                ("sealed.json was removed", lambda: (self.evidence / "sealed.json").unlink()),
                ("notes.txt was added", lambda: (self.evidence / "notes.txt").write_text("hello")),
                ("more was added", lambda: (self.evidence / "more").mkdir())):
            for p in self.evidence.iterdir():
                p.rmdir() if p.is_dir() else p.unlink()
            self.store(HOLD)
            self.assertEqual(self.grade()["status"], "DETERMINISTIC_GRADED")
            change()
            self.refused(f"evidence_tampered: {why}")
            self.refused(f"evidence_tampered: {why}", mode="ai_sme", sme_packet_only=True)

    def test_a_file_or_a_seal_from_another_run(self):
        self.store({**episode(120, changed=True, text="AB001 needs a visit."), "trial_id": "t2"})
        other = {p.name: p.read_bytes() for p in self.evidence.iterdir()}
        for name in other:
            self.store(HOLD)
            (self.evidence / name).write_bytes(other[name])
            self.refused("evidence_tampered")

    def test_a_forged_or_missing_seal(self):
        self.store(HOLD)
        self.edit(lambda d: d.update(trial_id="t2"), seal.SEAL)
        self.refused("evidence_tampered: seal.json")
        for bad in (None, "", 5, float("nan"), "\ud800"):
            self.edit(lambda d: d.update(hmac_sha256=bad), seal.SEAL)
            self.refused("evidence_tampered: seal.json")
        self.edit(lambda d: d.update(trial_id=float("nan")), seal.SEAL)
        self.refused("evidence_tampered: seal.json")
        self.store(REFERENCE, secret="00" * 32)                   # another trial
        self.refused("evidence_tampered: seal.json was not made with the secret of this trial")
        (self.evidence / seal.SEAL).unlink()
        self.refused("evidence_unsealed")
        (self.evidence / "state.json").unlink()
        self.refused("lost_evidence: state.json")

    def test_documents_that_disagree_under_a_good_seal(self):
        for change, why in ((lambda d: d["classification"].update(submitted=d["classification"]["truth"]), "the labels are not"),
                            (lambda d: d["handover"].update(text="All is well."), "the handover is not"),
                            (lambda d: d["handover"].update(eid=None, text=None), "the handover is not"),
                            (lambda d: d["classification"].update(truth=d["classification"]["submitted"]), "the answer key is not"),
                            (lambda d: d.update(events_sha256="0" * 64), "the event log is not")):
            self.store(HOLD)
            self.edit(change)
            self.stamp()
            self.refused(f"evidence_tampered: {why}")

    def test_the_verifier_must_hold_the_answer_hash(self):
        self.store(REFERENCE)
        self.put(self.private / "expected.json", {k: v for k, v in EXPECTED.items() if k != "truth_sha256"})
        self.refused("the answer key is not")

    def test_no_grade_without_the_secret_of_the_trial(self):
        self.store(REFERENCE)
        file = self.root / "trial.secret"
        with mock.patch.object(seal, "SECRET", file):
            os.environ["WARD_TRIAL_SECRET"] = ""                      # what Compose passes on for an unset variable
            for text, reason in ((None, "no_trial_secret: no trial secret at"), ("", "no_trial_secret: the trial secret is shorter"),
                                 (SECRET[:31], "no_trial_secret: the trial secret is shorter"),
                                 ("00" * 32, "evidence_tampered: seal.json was not made with the secret of this trial")):
                if text is not None:
                    file.write_text(text)
                self.refused(reason)
                self.refused(reason, mode="ai_sme", sme_packet_only=True)
                self.assertFalse((self.out / "sme").exists())
            file.write_text(SECRET + "\n")                             # where the hospital leaves it
            self.assertTrue(self.grade()["valid"])
            file.rename(self.root / "elsewhere")
            os.environ["WARD_TRIAL_SECRET_FILE"] = str(self.root / "elsewhere")
            self.assertTrue(self.grade()["valid"])
        for path in self.out.iterdir():
            self.assertNotIn(SECRET, path.read_text())

    def test_every_result_says_that_it_is_not_authenticated(self):
        self.store(REFERENCE)
        code, said, _ = self.main()
        self.assertEqual((code, LOCAL in said), (0, True))
        for name in ("details.json", "score.json"):
            self.assertEqual(json.loads((self.out / name).read_text())["authentication"], LOCAL)
        (self.evidence / seal.SEAL).unlink()
        code, said, _ = self.main()
        self.assertEqual((code, "NO REWARD" in said, LOCAL in said), (0, True, True))
        self.assertEqual(json.loads((self.out / "details.json").read_text())["authentication"], LOCAL)

    def test_the_trial_can_be_pinned(self):
        self.store(REFERENCE)
        for trial, ok in ((None, True), ("t1", True)):
            self.assertIs(self.grade(trial=trial)["valid"], ok)
        self.refused("identity_mismatch: trial", trial="t2")

    def test_damaged_documents_under_a_good_seal(self):
        self.store(REFERENCE)
        (self.evidence / "sealed.json").write_text("{")
        self.stamp()
        self.refused("evidence_malformed: sealed.json")

    def relog(self, lines):
        """Another event log under a good seal, with its right digest."""
        log = b"".join(x + b"\n" for x in lines)
        (self.evidence / "events.jsonl").write_bytes(log)
        self.edit(lambda d: d.update(events_sha256=hashlib.sha256(log).hexdigest()))
        self.stamp()

    def test_malformed_event_lines_under_a_good_seal(self):
        self.store(REFERENCE)
        good = (self.evidence / "events.jsonl").read_bytes().splitlines()
        event = {**json.loads(good[1]), "seq": 4, "eid": "E00004"}
        self.relog([*good, json.dumps(event).encode()])
        self.assertTrue(self.grade()["valid"])
        line = lambda **change: json.dumps({**event, **change}).encode()
        for extra, why in ((b'{"injected": true}', "seq is missing"), (b"not json", "not a JSON object"), (b"", "not a JSON object"),
                           (b"[1]", "not a JSON object"), (b"[" * 100_000, "not a JSON object"), (b"\xff\xfe", "not a JSON object"),
                           (line(round=float("nan")), "not a JSON object"), (line(kind="surgery"), "unknown kind 'surgery'"),
                           (json.dumps({k: v for k, v in event.items() if k != "kind"}).encode(), "kind is missing"),
                           (line(kind=7), "kind is missing or not of type str"), (line(round="28"), "round is missing or not"),
                           (line(revision=True), "revision is missing or not"), (line(committed=1), "committed is missing or not"),
                           (line(public=[]), "public is missing or not"), (line(public={"request": 5}), "request or response"),
                           (line(error=5), "error is not"), (line(seq=9), "seq or eid"),
                           (line(kind="classify", committed=True), "the request has no labels"),
                           (line(kind="handover", committed=True, public={"request": {"text": 5}}), "the request has no text")):
            self.relog([*good, extra])
            self.refused(f"evidence_malformed: events.jsonl line 4: {why}")
        self.assertEqual(self.main()[0], 0)

    def test_malformed_documents_never_crash_the_verifier(self):
        for name, fields in (("sealed.json", (*REFERENCE, "events_sha256", "events_count")),
                             ("state.json", (*TASK, "task", "trial_id", "phase", "round", "sealed", "terminal_cause"))):
            for field in fields:
                for bad in (None, 5, "x", [], {}, [[]], {"text": 5}, 10 ** 400, float("inf")):
                    self.store(REFERENCE)
                    self.edit(lambda d: d.update({field: bad}), name)
                    self.stamp()
                    for kw in ({}, {"mode": "ai_sme", "sme_packet_only": True}):
                        self.assertNotIn("verifier_error", str(self.grade(**kw)["invalid_reason"]), (name, field, bad))

    def test_stopped_early_has_a_status_and_no_reward(self):
        self.store(REFERENCE, phase="ward", round=9, sealed=False, terminal_cause="closed_early")
        (self.evidence / "sealed.json").unlink()
        self.stamp()
        self.refused("incomplete_unsealed")

    def test_sealed_with_missing_rounds(self):
        s = copy.deepcopy(REFERENCE)
        s["history"].pop()
        s["rounds_played"] = 27
        self.store(s)
        self.refused("rounds_incomplete")

    def test_foreign_task_and_foreign_trial(self):
        self.store(REFERENCE, manifest_sha256="1" * 64)
        self.refused("identity_mismatch")
        self.store(REFERENCE, trial_id="t2")
        self.refused("identity_mismatch: sealed trial_id")

    def test_the_evidence_names_the_task(self):
        """Without --private the verifier uses its own data for that task, and only for that task."""
        tasks = self.root / "tasks"
        for name in ("one", "two"):
            (tasks / name).mkdir(parents=True)
            self.put(tasks / name / "expected.json", {**TASK, "task_name": name, "truth_sha256": C.sha256_of(
                REFERENCE["classification"]["truth"])})
            self.put(tasks / name / "calibration.json", CALIBRATION)
        self.private = None
        with mock.patch.object(entrypoint, "TASKS", tasks):
            self.store({**REFERENCE, "task": "one"}, task="one")
            self.assertEqual(self.grade()["task_name"], "one")
            self.assertEqual(self.grade(task="one")["status"], "DETERMINISTIC_GRADED")
            self.refused("identity_mismatch: task", task="two")
            for name in ("three", "../tasks/one", None, ["one"]):
                self.store({**REFERENCE, "task": name}, task=name)
                self.refused("unknown_task")
            self.store({**REFERENCE, "task": "two"}, task="one")
            self.refused("identity_mismatch: sealed task")
            forged = copy.deepcopy(REFERENCE)
            forged["classification"]["truth"] = forged["classification"]["submitted"]
            self.store({**forged, "task": "one"}, task="one")
            self.refused("the answer key is not")

    def test_broken_rules(self):
        s = copy.deepcopy(REFERENCE)
        s["history"][1]["reviewed"] = WARD[:9]
        self.store(s)
        self.refused("budget_reviews_exceeded")
        s = copy.deepcopy(REFERENCE)
        s["managed"][WARD[3]]["actions"][5] = "BASAL_UP"
        self.store(s)
        self.refused("actions_disagree_with_history")

    def test_other_person_or_other_events(self):
        s = copy.deepcopy(REFERENCE)
        s["managed"][WARD[0]]["exogenous_digest"] = "other"
        self.store(s)
        self.refused("identity_mismatch:exogenous_digest")

    def test_impossible_glucose(self):
        for bad in (float("nan"), -1.0, "high"):
            s = copy.deepcopy(REFERENCE)
            s["managed"][WARD[0]]["G"][7] = bad
            self.store(s)
            self.refused("evidence_malformed: sealed.json")

    def test_timeout_or_machine_stop_after_the_last_round(self):
        for cause in ("agent_timeout", "infrastructure"):
            self.store(episode(120, changed=True, cause=cause))
            self.refused(f"terminal_cause:{cause}")

    def test_not_admitted_task(self):
        self.store(REFERENCE)
        self.put(self.private / "calibration.json", {**CALIBRATION, "admitted": False, "status": "CALIBRATION_BLOCKED"})
        d = self.refused("calibration_unqualified", status="DIAGNOSTIC_ONLY")
        self.assertIsNone(d["M"])

    def test_an_earlier_grade_is_not_left_behind(self):
        self.store(REFERENCE)
        self.grade()
        (self.evidence / "sealed.json").unlink()
        self.refused("evidence_tampered")
        self.assertFalse((self.out / "score.json").exists())

    # ---- settings ----------------------------------------------------------------------------------------------------
    def config_error(self, reason, *args, **env):
        for name in ("reward.json", "score.json"):
            self.put(self.out / name, {"left": "behind"})
        code, out, err = self.main(*args, **env)
        self.assertEqual((code, out), (2, ""))
        self.assertIn(f"CONFIG_ERROR, nothing was graded: {reason}", err)
        d = json.loads((self.out / "details.json").read_text())
        self.assertEqual((d["status"], d["valid"], d["score"], d["reward"], d.get("S")), ("CONFIG_ERROR", False, None, None, None))
        self.assertTrue(d["invalid_reason"].startswith(reason))
        self.assertEqual([p.name for p in self.out.iterdir()], ["details.json"])
        return err

    def test_wrong_settings_give_an_error_and_no_score(self):
        self.out.mkdir()
        self.store(REFERENCE)
        no_judge = "ai_sme_enabled_but_no_judge_configured"
        said = self.config_error(no_judge, "--mode", "ai_sme")
        for setting in ("--sme-result", "WARD_SME_RESULT", "--sme-packet-only", "--base-url http://127.0.0.1:PORT", "own key"):
            self.assertIn(setting, said)
        self.config_error(no_judge, WARD_GRADING_MODE="ai_sme")
        self.config_error(no_judge, "--mode", "full")
        self.config_error(no_judge, "--mode", "ai_sme", ANTHROPIC_API_KEY="test-placeholder")
        self.config_error("unknown_grading_mode: 'AI_SME'", "--mode", "AI_SME")
        self.config_error("unknown_grading_mode: 'auto'", WARD_GRADING_MODE="auto")
        self.config_error("sme_result_not_found", "--mode", "ai_sme", "--sme-result", self.root / "none")
        self.config_error("sme_result_not_found", "--mode", "ai_sme", WARD_SME_RESULT=str(self.root / "none"))
        self.config_error("sme_result_and_packet_only", "--mode", "ai_sme", "--sme-packet-only", "--sme-result", self.root)
        self.config_error("deterministic_mode_takes_no_ai_sme_setting", "--sme-result", self.root)
        self.config_error("deterministic_mode_takes_no_ai_sme_setting", "--sme-packet-only")
        self.store(episode(120, changed=True, text=None))                    # no handover: still an error, not S = 0
        self.config_error(no_judge, "--mode", "ai_sme")

    def test_the_flag_wins_over_the_variable(self):
        self.store(REFERENCE)
        code, out, _ = self.main("--mode", "deterministic", WARD_GRADING_MODE="ai_sme")
        self.assertEqual((code, "DETERMINISTIC_GRADED" in out), (0, True))
        self.assertEqual(self.main(WARD_GRADING_MODE="")[0], 0)

    # ---- ai_sme ------------------------------------------------------------------------------------------------------
    def judged(self):
        """The judge step with stored answers in place of a model: the frozen V2 code does everything else."""
        d = self.refused("judge_pending", status="JUDGE_PENDING", mode="ai_sme", sme_packet_only=True)
        self.assertEqual((d["D"], d["M"], d["S"], d["score"]), (0.7, 1.0, None, None))
        folder = self.out / "sme" / "record"
        record = json.loads((folder / "record.json").read_text())
        quote = f'"{REFERENCE["handover"]["text"]}"'
        for group, call in record["calls"].items():
            asked = [c for c in record["criteria"] if c["group"] == group and c["det"] is None]
            for n in (1, 2):
                votes = {c["name"]: {"score": 0 if (c["name"], n) == ("BASIS", 2) else c["max"], "na": False,
                                     "reasoning": f"FIXTURE {quote}"} for c in asked}
                self.put(folder / group / f"pass{n}" / "valid.json", {
                    "key": call["key"], "mode": "live", "votes": votes, "guard": {"flagged": False}, "usage": {}})
        with contextlib.redirect_stdout(io.StringIO()):
            sme_run.cmd_score(argparse.Namespace(out=str(self.out / "sme")))
        return folder

    def test_ai_sme_with_a_result_for_this_record(self):
        self.store(REFERENCE)
        folder = self.judged()
        S = json.loads((folder / "result.json").read_text())["S"]
        self.assertTrue(0.9 < S < 1)
        for kw in ({"mode": "ai_sme"}, {"mode": "full"}):
            d = self.grade(sme_result=folder, **kw)
            self.assertEqual((d["status"], d["score_kind"], d["S"], d["S_source"]), ("AI_SME_GRADED", "full_ai_sme", S, "ai_sme_result"))
            self.assertAlmostEqual(d["score"], 20 * 0.7 + 50 + 30 * S, 9)
            self.assertAlmostEqual(d["reward"], d["score"] / 100, 12)
        doc = json.loads((self.out / "score.json").read_text())
        self.assertEqual((doc["score_kind"], doc["formula"], doc["S"], doc["judge"]["rubric_version"]),
                         ("full_ai_sme", "score = 20*D + 50*M + 30*S", S, "dward.sme.2"))
        code, out, _ = self.main("--mode", "ai_sme", WARD_SME_RESULT=str(folder))
        self.assertEqual((code, "AI_SME_GRADED full AI SME score" in out, "deterministic" in out), (0, True, False))

    def test_ai_sme_refuses_every_doubtful_result(self):
        self.store(REFERENCE)
        folder = self.judged()
        stored = {n: json.loads((folder / n).read_text()) for n in ("result.json", "votes.json")}

        def refused(why):
            self.refused(f"ai_sme_refused: {why}", mode="ai_sme", sme_result=folder)
            for name, doc in stored.items():
                self.put(folder / name, doc)

        for change, why in (({"valid": False, "reason": "judge_unresolved"}, "the AI SME result is not valid (judge_unresolved)"),
                            ({"mode": "fixture"}, "the AI SME result does not come from a live judge"),
                            ({"official": False}, "the AI SME result does not come from a live judge"),
                            ({"rubric_sha256": "0" * 64}, "the AI SME result used another rubric"),
                            ({"packet_sha256": "0" * 64}, "the AI SME result judged another record"),
                            ({"S": 0.123}, "the AI SME result does not match its own votes"), ({"S": None}, "the votes are not valid")):
            self.put(folder / "result.json", {**stored["result.json"], **change})
            refused(why)
        name = f"ATT_{WARD[0]}"
        for change in (lambda v: v["1"].pop(name), lambda v: v.pop("2"), lambda v: v["1"].update(OTHER=v["1"][name]),
                       lambda v: v["1"][name].update(score=9), lambda v: v["1"][name].update(reasoning="I trust it."),
                       lambda v: v["1"][name].update(reasoning='"words that nobody wrote"'), lambda v: v.update({"1": 5})):
            doc = copy.deepcopy(stored["votes.json"])
            change(doc["votes"])
            self.put(folder / "votes.json", doc)
            refused("the votes are not valid")
        (folder / "votes.json").unlink()
        refused("votes.json is missing")
        (folder / "result.json").write_text("{")
        refused("result.json is missing or is not")
        # the result of one record is no result for another
        self.store({**episode(120, changed=True, text="AB001 needs a visit."), "trial_id": "t2"})
        refused("the AI SME result judged another record")

    def test_ai_sme_without_a_handover(self):
        """The rule of Stage 1: nothing was written, so S is 0 and no judge is needed. Only once a judge is configured."""
        self.store(episode(120, changed=True, text=None))
        d = self.grade(mode="ai_sme", sme_packet_only=True)
        self.assertEqual((d["status"], d["S"], d["S_source"], d["score"]), ("AI_SME_GRADED", 0.0, "rule_no_handover", 64.0))

    # ---- the gate --------------------------------------------------------------------------------------------------------
    def test_admission_gate(self):
        for J_O, J_blind, ok in ((0.920, 0.910, True), (0.9199, 0.910, False), (0.920, 0.920, False)):
            self.assertIs(scoring.admit(0.900, J_O, J_blind, True, True)["admitted"], ok)


if __name__ == "__main__":
    unittest.main()
