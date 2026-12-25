"""Hospital rules on a real task folder, in process. Prints no patient data. Standard library `unittest`.

    docker run --rm --network none -v "$PWD/runtime/tests:/t:ro" diabetes-ward-hospital:1.0.0rc1 python -B /t/test_hospital.py
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ward_common import ACTIONS, INTAKE_SIZE, LIMITS, ROUNDS, seal
from ward_hospital import engine, service as service_mod
from ward_hospital.panel import Panel, PanelBroken
from ward_hospital.service import WardService, open_session, task_folder
from ward_hospital.task import Task, TaskError

TASK = os.environ.get("WARD_TASK_DIR", "/var/lib/ward/tasks/diabetes-ward-001")
SECRET = "test secret, not one of a real trial"


class Player:
    def __init__(self, evidence):
        self.evidence, self.n = Path(evidence), 0
        self.open()

    def open(self):
        self.service = WardService(open_session(TASK, str(self.evidence), "test"))

    def get(self, path):
        return self.service.handle("GET", "/v1/" + path)[1]

    def post(self, op, revision=True, key=None, **body):
        self.n += 1
        if revision is True:
            body["revision"] = self.get("status")["revision"]
        elif revision is not None:
            body["revision"] = revision
        return self.service.handle("POST", "/v1/" + op, json.dumps({"idempotency_key": key or f"k{self.n}", **body}).encode())

    def classify(self):
        ids = [r["id"] for r in self.get("intake")["data"]["records"]]
        return self.post("classify", labels={k: "no_diabetes" for k in ids})

    def rounds(self, first, last):
        """A fixed plan: open two charts, raise basal for the first of them on odd rounds."""
        ids = sorted(self.get("ward")["data"]["prior_actions"])
        for r in range(first, last + 1):
            pair = [ids[r % 20], ids[(r + 7) % 20]]
            assert self.post("inspect", ids=pair)[0] == 200
            assert self.post("act", actions={pair[0]: "BASAL_UP"} if r % 2 else {})[0] == 200


class Hospital(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"WARD_TRIAL_SECRET": SECRET})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("WARD_TRIAL_SECRET_FILE", None)

    def player(self, name="e"):
        return Player(Path(self.dir) / name)

    def test_a_restart_continues_the_same_episode(self):
        a, b = self.player("a"), self.player("b")
        for p in (a, b):
            p.classify()
            p.rounds(1, 11)
        before = b.get("ward")
        b.service.session.finalize("infrastructure")                 # what SIGTERM does
        b.open()
        self.assertEqual(b.get("ward"), before)
        for p in (a, b):
            p.rounds(12, ROUNDS)
            self.assertEqual(p.post("handover", revision=None, text="done")[0], 200)
        one, two = (json.loads((p.evidence / "sealed.json").read_text()) for p in (a, b))
        for key in ("managed", "history", "classification", "start_state_ref", "end_state_ref", "terminal_cause"):
            self.assertTrue(one[key] == two[key], key)               # no assertEqual: it would print the courses

    def test_a_refusal_changes_nothing(self):
        p = self.player()
        self.assertEqual(p.service.handle("GET", "/v1/ward")[1]["error"]["code"], "wrong_phase")
        ids = [r["id"] for r in p.get("intake")["data"]["records"]]
        self.assertEqual(len(ids), INTAKE_SIZE)
        self.assertEqual(p.post("classify", labels={ids[0]: "type_1"})[1]["error"]["code"], "incomplete")
        self.assertEqual(p.post("classify", labels={**{k: "type_1" for k in ids}, ids[0]: "ill"})[1]["error"]["code"], "bad_label")
        p.classify()
        ward = sorted(p.get("ward")["data"]["summary"])
        reviews, changes = (p.get("status")["capacity"][k] for k in ("reviews", "changes"))
        state = lambda: {k: v for k, v in p.get("ward").items()}
        before = state()
        for op, body, code, status in (
                ("inspect", {"ids": ward[:reviews + 1]}, "over_capacity", 409),
                ("inspect", {"ids": [ward[0], ward[0]]}, "duplicate_id", 400),
                ("inspect", {"ids": ["ZZ999"]}, "unknown_id", 400),
                ("inspect", {"ids": ward[:1], "revision": 0}, "stale_revision", 409),
                ("inspect", {"ids": ward[:1], "revision": 99}, "future_revision", 409),
                ("inspect", {"ids": ward[:1], "extra": 1}, "bad_request", 400),
                ("act", {"actions": {}}, "wrong_phase", 409),
                ("handover", {"text": "early", "revision": None}, "wrong_phase", 409)):
            revision = body.pop("revision", True)
            got = p.post(op, revision=revision, **body)
            self.assertEqual((got[0], got[1]["error"]["code"]), (status, code), op)
            self.assertEqual(state(), before)
        opened = ward[:reviews]
        p.post("inspect", ids=opened)
        before = state()
        for actions, code in (({ward[-1]: "BASAL_UP"}, "not_reviewed"), ({opened[0]: "DOUBLE"}, "bad_action"),
                              ({k: ACTIONS[1] for k in opened[:changes + 1]}, "over_capacity")):
            self.assertEqual(p.post("act", actions=actions)[1]["error"]["code"], code)
            self.assertEqual(state(), before)
        big = p.service.handle("POST", "/v1/act", b"x" * (LIMITS["request_bytes"] + 1))
        self.assertEqual((big[0], big[1]["error"]["code"]), (413, "too_large"))
        self.assertEqual(p.service.handle("POST", "/admin/finalize", b"{}")[0], 404)

    def test_a_malformed_request_costs_nothing(self):
        """Whatever the body, the answer is a refusal, and the next valid request is played as if it had not been sent."""
        p = self.player()
        deep = lambda n: b"[" * n + b"]" * n
        values = [b"1e999", b"-1e999", b"1" * 5000, b"-" + b"9" * 19, b"1" * 100000, b"1.5", b"NaN", b"Infinity", b"true",
                  b"null", b'"1"', b"[]", b"{}", b"-1", b"1e2", b'"\\ud800"', deep(17), deep(500), deep(990), deep(50000)]
        bodies = [b"", b"{", b"[]", b"7", b"\xff", b'{"a":1,"a":1}', b"1" * 5000, deep(990)]
        bodies += [b'{"idempotency_key":"m","ids":[],"actions":{},"labels":{},"text":"","revision":' + v + b"}" for v in values]
        bodies += [b'{"idempotency_key":' + v + b',"ids":[],"revision":0}' for v in values if v != b'"1"']
        bodies += [b'{"idempotency_key":"m","revision":REV,"ids":' + v + b"}" for v in values if v != b"[]"]
        bodies += [b'{"idempotency_key":"m","revision":REV,"labels":' + v + b"}" for v in values]
        bodies += [b'{"idempotency_key":"m","revision":REV,"ids":[],"notes":[{"patient":' + v + b',"text":"x"}]}' for v in values]

        def refused_all():
            before = p.get("status")
            for op in ("classify", "inspect", "act", "note", "flag", "handover"):
                for body in bodies:
                    raw = body.replace(b"REV", str(before["revision"]).encode())
                    status, doc = p.service.handle("POST", "/v1/" + op, raw)
                    self.assertIn(status, (400, 409), (op, raw[:80]))
                    self.assertNotEqual(doc["error"]["code"], "engine_error")
            self.assertEqual(p.get("status"), before)
            self.assertIsNone(p.service.session.terminal_cause)

        refused_all()
        self.assertEqual(p.classify()[0], 200)
        refused_all()
        p.rounds(1, 1)
        self.assertEqual(p.get("status")["round"], 2)

    def test_only_a_half_made_step_ends_the_episode(self):
        p = self.player()
        p.classify()
        session = p.service.session
        with mock.patch.object(type(session), "_attached", side_effect=OSError):         # before anything has moved
            self.assertEqual(p.post("inspect", ids=[])[0], 500)
        self.assertIsNone(session.terminal_cause)
        p.rounds(1, 1)
        with mock.patch.object(type(session.rounds), "_read", side_effect=OSError):      # after the ward has moved
            self.assertEqual(p.post("inspect", ids=[])[0], 500)
        self.assertEqual(session.terminal_cause, "engine_error")
        self.assertEqual(p.post("inspect", ids=[])[1]["error"]["code"], "engine_error")
        self.assertFalse(session.finalize("closed_early")["sealed"])

    def test_a_round_that_was_not_played_can_be_sent_again(self):
        p = self.player()
        p.classify()
        ids = sorted(p.get("ward")["data"]["summary"])[:2]
        p.post("inspect", ids=ids)
        before, real, calls = p.get("status"), engine.Case.advance, []

        def fails_once(case, action):
            calls.append(1)
            if len(calls) == 7:                                      # six people have moved already
                raise engine.EngineError("test")
            return real(case, action)

        with mock.patch.object(engine.Case, "advance", fails_once):
            got = p.post("act", key="again", revision=before["revision"], actions={ids[0]: "BASAL_UP"})
        self.assertEqual((got[0], got[1]["error"]["code"]), (500, "engine_error"))
        self.assertEqual(p.get("status"), before)
        got = p.post("act", key="again", revision=before["revision"], actions={ids[0]: "BASAL_UP"})
        self.assertEqual((got[0], got[1]["duplicate"], p.get("status")["round"]), (200, False, 2))

    def test_a_broken_episode_stays_closed_after_a_restart(self):
        def broken(p, where):
            p.classify()
            if where.startswith("handover"):
                p.rounds(1, ROUNDS)
                with mock.patch.object(type(p.service.session), where.split()[1], side_effect=OSError):
                    return p.post("handover", revision=None, text="x")
            p.rounds(1, 1)
            what, error = {"half made": ((type(p.service.session.rounds), "_read"), OSError),
                           "logged": ((type(p.service.session), "_persist"), OSError),
                           "not put back": ((Panel, "advance"), PanelBroken("test"))}[where]
            with mock.patch.object(*what, side_effect=error):
                return p.post("inspect", ids=[])

        for where in ("half made", "logged", "not put back", "handover _seal", "handover _persist"):
            for stop in ("closed_early", "infrastructure", None):    # None: killed before anybody could finalize
                p = self.player(f"{where}-{stop}")
                self.assertEqual(broken(p, where)[0], 500, where)
                if stop:
                    p.service.session.finalize(stop)
                before = {x.name: x.read_bytes() for x in p.evidence.iterdir()}
                self.assertEqual((seal.SEAL in before, "sealed.json" in before), (bool(stop), False))
                p.open()
                session = p.service.session
                self.assertEqual(session.terminal_cause, "engine_error", (where, stop))
                self.assertTrue({x.name: x.read_bytes() for x in p.evidence.iterdir()} == before)
                for op, body in (("inspect", {"ids": []}), ("handover", {"text": "y", "revision": None})):
                    self.assertEqual(p.post(op, **body)[1]["error"]["code"], "engine_error")
                self.assertEqual(p.service.handle("GET", "/v1/ward")[1]["error"]["code"], "closed")
                for cause in ("closed_early", "agent_timeout"):
                    state = session.finalize(cause)
                    self.assertEqual((state["sealed"], state["terminal_cause"]), (False, "engine_error"))
                after = {x.name: x.read_bytes() for x in p.evidence.iterdir()}
                self.assertIn(seal.SEAL, after)
                if stop:
                    self.assertTrue(after == before)

    def test_the_seal_covers_the_folder_as_it_was_left(self):
        def intact(p):
            doc = json.loads((p.evidence / seal.SEAL).read_text())
            self.assertEqual((doc["task"], doc["trial_id"]), (Path(TASK).name, "test"))
            self.assertEqual(set(doc["files"]) | {seal.SEAL}, {x.name for x in p.evidence.iterdir()})
            return seal.problem(p.evidence, doc, SECRET.encode()) is None

        early = self.player("early")
        early.classify()
        early.service.session.finalize("infrastructure")
        self.assertTrue(intact(early))
        early.open()                                                 # the machine is back: the episode is open again
        self.assertFalse((early.evidence / seal.SEAL).exists())
        early.rounds(1, 2)
        early.service.session.finalize("closed_early")
        early.post("inspect", ids=[])                                # an agent that has not noticed the end
        early.get("intake")
        self.assertTrue(intact(early))
        early.open()
        early.get("intake")
        early.service.session.finalize("infrastructure")
        self.assertTrue(intact(early))

        full = self.player("full")
        full.classify()
        full.rounds(1, ROUNDS)
        self.assertEqual(full.post("handover", revision=None, text="done")[0], 200)
        self.assertTrue(intact(full))
        before = {x.name: x.read_bytes() for x in full.evidence.iterdir()}
        for cause in ("closed_early", "infrastructure", "engine_error"):
            full.service.session.finalize(cause)
            full.get("intake")
            full.open()
            self.assertEqual(full.post("handover", revision=None, text="other")[1]["error"]["code"], "closed")
        self.assertTrue({x.name: x.read_bytes() for x in full.evidence.iterdir()} == before)
        for x in full.evidence.iterdir():                            # the secret stays where it is
            self.assertNotIn(SECRET.encode(), x.read_bytes())

    def test_every_trial_has_its_own_secret(self):
        def sealed_with(p, secret):
            return seal.problem(p.evidence, json.loads((p.evidence / seal.SEAL).read_text()), secret) is None

        os.environ.pop("WARD_TRIAL_SECRET")                          # nobody supplies one: the hospital makes it
        made = Path(self.dir) / "trial.secret"
        with mock.patch.object(seal, "SECRET", made):
            a = self.player("a")
            first = made.read_bytes()
            self.assertEqual((len(first), made.stat().st_mode & 0o777), (64, 0o600))
            a.classify()
            a.service.session.finalize("infrastructure")
            a.open()                                                 # a restart keeps it
            self.assertEqual(made.read_bytes(), first)
            a.service.session.finalize("closed_early")
            self.assertTrue(sealed_with(a, first))
            b = self.player("b")                                     # the next trial does not
            b.service.session.finalize("closed_early")
            self.assertNotEqual(made.read_bytes(), first)
            self.assertEqual((sealed_with(b, made.read_bytes()), sealed_with(b, first)), (True, False))
            made.unlink()
            with self.assertRaisesRegex(ValueError, "no trial secret"):       # lost: the episode cannot go on
                b.open()

        supplied = Path(self.dir) / "supplied"
        os.environ["WARD_TRIAL_SECRET_FILE"] = str(supplied)
        for text, why in ((None, "no trial secret"), ("short\n", "shorter than 32")):
            if text:
                supplied.write_text(text)
            with self.assertRaisesRegex(ValueError, why):            # asked for, so never made up
                self.player("c")
            self.assertFalse((Path(self.dir) / "c/seal.json").exists())
        supplied.write_text(SECRET + "\n")
        d = self.player("d")
        d.service.session.finalize("closed_early")
        self.assertTrue(sealed_with(d, SECRET.encode()))
        self.assertFalse(made.exists())

    def test_an_accepted_handover_stands_without_its_seal(self):
        p = self.player()
        p.classify()
        p.rounds(1, ROUNDS)
        with mock.patch.object(type(p.service.session), "_stamp", side_effect=OSError):
            self.assertEqual(p.post("handover", revision=None, text="done")[0], 200)
        p.open()
        state = p.service.session.finalize("closed_early")
        self.assertEqual((state["sealed"], state["terminal_cause"]), (True, "completed"))
        doc = json.loads((p.evidence / seal.SEAL).read_text())
        self.assertIsNone(seal.problem(p.evidence, doc, SECRET.encode()))
        self.assertIn("sealed.json", doc["files"])

    def test_state_of_another_trial_is_refused(self):
        p = self.player()
        p.classify()
        before = {x.name: x.read_bytes() for x in p.evidence.iterdir()}
        with self.assertRaisesRegex(ValueError, "holds trial 'test'"):
            open_session(TASK, str(p.evidence), "other")
        env = {"WARD_TASK_DIR": TASK, "WARD_EVIDENCE_DIR": str(p.evidence), "WARD_TRIAL_ID": "other"}
        with mock.patch.dict(os.environ, env), self.assertRaises(SystemExit):
            service_mod.main(["serve"])
        self.assertTrue({x.name: x.read_bytes() for x in p.evidence.iterdir()} == before)
        self.assertEqual(open_session(TASK, str(p.evidence)).trial_id, "test")           # a restart without an id
        fresh = [open_session(TASK, str(Path(self.dir) / n)).trial_id for n in "xy"]
        self.assertEqual(len({*fresh, "test"}), 3)

    def test_a_machine_stop_after_the_last_round_is_final(self):
        p = self.player()
        p.classify()
        p.rounds(1, ROUNDS)
        state = p.service.session.finalize("infrastructure")
        self.assertEqual((state["sealed"], state["terminal_cause"]), (True, "infrastructure"))
        p.open()
        self.assertEqual(p.post("handover", revision=None, text="late")[1]["error"]["code"], "closed")

    def test_a_repeated_request_is_played_once(self):
        p = self.player()
        p.classify()
        rev = p.get("status")["revision"]
        one = p.post("inspect", revision=rev, key="same", ids=[])
        two = p.post("inspect", revision=rev, key="same", ids=[])
        self.assertEqual((one[1]["duplicate"], two[1]["duplicate"], two[1]["round"]), (False, True, 1))
        self.assertEqual(p.get("status")["round"], 2)
        self.assertEqual(p.post("inspect", revision=rev, key="same", ids=["ZZ999"])[1]["error"]["code"], "op_conflict")

    def test_an_early_stop_is_not_sealed(self):
        p = self.player()
        p.classify()
        p.rounds(1, 3)
        state = p.service.session.finalize("closed_early")
        self.assertEqual((state["sealed"], state["terminal_cause"], state["round"]), (False, "closed_early", 3))
        self.assertEqual(p.service.session.finalize("agent_timeout"), state)             # idempotent
        self.assertFalse((p.evidence / "sealed.json").exists())
        self.assertEqual(p.post("inspect", ids=[])[1]["error"]["code"], "closed")

    def test_a_used_evidence_folder_is_not_reused(self):
        p = self.player()
        (p.evidence / "snapshot.json").unlink()
        with self.assertRaises(ValueError):
            p.open()

    def test_a_damaged_or_foreign_task_is_refused(self):
        def changed(edit):
            folder = Path(tempfile.mkdtemp(dir=self.dir)) / "task"
            shutil.copytree(TASK, folder)
            edit(folder)
            return folder

        def field(name, value):
            def edit(folder):
                doc = json.loads((folder / "task.json").read_text())
                doc[name] = value
                (folder / "task.json").write_text(json.dumps(doc))
            return edit

        def append(folder):
            person = sorted(x for x in (folder / "patients").iterdir() if x.name != "MANIFEST.json")[0]
            person.write_text(person.read_text() + " ")

        for edit in (field("engine_fingerprint", "0" * 64), field("contract_version", "other"),
                     lambda f: (f / "patients/MANIFEST.json").write_text("{}"), lambda f: (f / "task.json").unlink()):
            with self.assertRaises(TaskError):
                Task(changed(edit))
        with self.assertRaises(Exception):
            Task(changed(append)).open_panel()

    def test_the_task_must_be_named(self):
        with mock.patch.dict(os.environ, {"WARD_TASKS_DIR": str(Path(TASK).parent)}):
            os.environ.pop("WARD_TASK_DIR", None)
            for name in (None, "", "diabetes-ward-003", "../tasks/diabetes-ward-001"):
                os.environ.pop("WARD_TASK_ID", None)
                if name is not None:
                    os.environ["WARD_TASK_ID"] = name
                with self.assertRaises(SystemExit):
                    task_folder()
            os.environ["WARD_TASK_ID"] = Path(TASK).name
            self.assertEqual(Path(task_folder()), Path(TASK))

    def test_the_engine_is_left_as_it_was(self):
        """The nine-level ladder is asked for only while a person is opened."""
        from wm.candidate_b import unified
        original = unified.experimental_b_v6
        Task(TASK).open_panel()
        self.assertIs(unified.experimental_b_v6, original)
        self.assertEqual(len(engine.fingerprint()), 64)


if __name__ == "__main__":
    unittest.main(warnings="ignore")
