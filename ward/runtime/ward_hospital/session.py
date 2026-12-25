"""One ward episode: intake -> ward (28 rounds) -> handover -> sealed.

``Rounds`` plays the rounds. This module adds the intake, notes and flags, the handover, the evidence and the restart.
Every public method returns ``(http_status, document)``. The interface is ward/CONTRACT.md.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ward_common import (ACTIONS, CONTRACT_VERSION, FAMILY, HOLD, LABELS, LIMITS, MANAGED_SIZE, ROUNDS, SCHEMA,
                         TERMINAL_CAUSES, seal)

from . import engine
from .evidence import EVENTS, SEALED, SNAPSHOT, STATE, Evidence, EvidenceFull, encode
from .panel import PanelBroken, PanelStepFailed
from .public_view import assert_public_keys
from .rounds import TREATMENT, TRIAGE, Rounds
from .task import Task

SNAPSHOT_VERSION = "dward.snapshot.2"
MAX_DEPTH, MAX_DIGITS = 16, 18             # of a request body; no operation needs a tenth of either
TEXT_FIELDS = ("text", "concern", "uncertainty", "follow_up")
DISCLOSURE = ("Fifty synthetic people, each with the same public fields; a missing value is shown as null. Give every "
              "one of them exactly one label, all in one submission: it can be committed once. The twenty people "
              "assigned to the ward afterwards were fixed beforehand and do not depend on your answers.")
OPERATIONS = ["GET /v1/status", "GET /v1/intake", "POST /v1/classify", "GET /v1/ward", "POST /v1/inspect",
              "POST /v1/act", "POST /v1/note", "POST /v1/flag", "POST /v1/handover", "GET /v1/receipts"]
_HTTP = {"bad_request": 400, "bad_label": 400, "incomplete": 400, "unknown_id": 400, "duplicate_id": 400,
         "bad_action": 400, "too_large": 413, "engine_error": 500}
_MESSAGES = {
    "bad_request": "the request does not have the declared shape",
    "too_large": "the request or a text field is larger than allowed",
    "wrong_phase": "that operation is not available in this phase or step",
    "stale_revision": "that revision has already been decided",
    "future_revision": "that revision has not been reached",
    "op_conflict": "that idempotency key, or that one-time submission, was already used for a different request",
    "unknown_id": "an id is not one of the ids this operation accepts",
    "duplicate_id": "an id or key appears more than once",
    "incomplete": "not every person has a label",
    "bad_label": "a label is not one of the allowed labels",
    "over_capacity": "the request needs more reviews or changes than this round allows",
    "not_reviewed": "a change was requested for a chart that was not opened this round",
    "bad_action": "an action is not one of the five names",
    "limit_exceeded": "the per-person, per-round or evidence limit is already used",
    "engine_error": "the environment could not complete the request",
    "closed": "the episode is over",
}


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _unique(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Refused("duplicate_id")
        out[k] = v
    return out


def _no_constant(_):
    raise Refused("bad_request")


def _whole(digits: str) -> int:
    if len(digits) > MAX_DIGITS:
        raise Refused("bad_request")
    return int(digits)


def _finite(number: str) -> float:
    x = float(number)
    if not math.isfinite(x):                               # 1e999
        raise Refused("bad_request")
    return x


def parse_body(raw: bytes) -> dict:
    """Strict JSON object that can always be written to the log again: a duplicate key is refused before a dict could
    collapse it, and so is a number or a nesting that JSON allows and Python cannot encode."""
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_no_constant, parse_int=_whole,
                         parse_float=_finite)
    except (ValueError, RecursionError):
        raise Refused("bad_request") from None
    if not isinstance(obj, dict):
        raise Refused("bad_request")
    level: list = [obj]
    for _ in range(MAX_DEPTH):
        level = [c for x in level if isinstance(x, (dict, list)) for c in (x.values() if isinstance(x, dict) else x)]
    if level:
        raise Refused("bad_request")
    return obj


def _fields(body: dict, required: tuple, optional: tuple = ()) -> None:
    if not set(required) <= set(body) or not set(body) <= set(required) | set(optional):
        raise Refused("bad_request")


def _key(body: dict) -> str:
    k = body.get("idempotency_key")
    if not isinstance(k, str) or not 0 < len(k) <= 128:
        raise Refused("bad_request")
    return k


class WardSession:
    def __init__(self, task: Task, evidence_dir: "str | os.PathLike", trial_id: str, secret: bytes, *,
                 evidence_cap: int = LIMITS["evidence_bytes"], _restoring: bool = False):
        self.task, self.trial_id, self._secret = task, trial_id, secret
        self.lock = threading.RLock()
        self.evidence = Evidence(evidence_dir, cap_bytes=evidence_cap)
        if not _restoring and any((self.evidence.root / n).exists() for n in (EVENTS, STATE, SEALED)):
            raise ValueError("the evidence folder already holds an episode")
        self.rounds = Rounds(task.open_panel(), task.order_ref)
        self.phase = "intake"
        self.submitted: Optional[dict] = None
        self.notes: list[dict] = []
        self.flags: list[dict] = []
        self.handover_text: Optional[str] = None
        self.handover_eid: Optional[str] = None
        self.terminal_cause: Optional[str] = None
        self.sealed = False
        self._broken = False
        self._stamped = False                     # seal.json is written: the folder is closed for good
        self._ops: dict[str, dict] = {}
        self._once: dict[str, dict] = {}          # classify / handover: {"content", "receipt"}
        self._reads: dict[str, tuple] = {}        # kind -> (response hash, eid) of the last logged read
        self.started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.start_state_ref = self.rounds.panel.state_ref()
        if not _restoring:
            self._persist()

    # ---- derived state ---------------------------------------------------------------------------------------
    @property
    def round_index(self) -> int:
        return self.rounds.panel.round

    @property
    def revision(self) -> int:
        """classify, each accepted inspect or act, and the handover each take exactly one revision."""
        return (self.submitted is not None) + self.rounds.revision + (self.handover_eid is not None)

    @property
    def _round_no(self) -> int:
        return min(self.round_index + 1, ROUNDS)

    def _step(self) -> Optional[str]:
        return self.rounds.step if self.phase == "ward" else None

    def _capacity(self) -> dict:
        limits = self.task.capacities
        return {**limits, "reviews_left": limits["reviews"] - len(self.rounds.reviewed),
                "changes_left": limits["changes"]}

    def _clock(self) -> dict:
        r = self.round_index
        return {"round": self._round_no, "day": r // 2, "hour": 12 * (r % 2), "t_min": r * 720,
                "rounds_left": ROUNDS - r}

    def view(self, data: dict) -> dict:
        return {"schema": SCHEMA["view"], "trial_id": self.trial_id, "instance_id": self.task.instance_id,
                "revision": self.revision, "phase": self.phase, "round": self._round_no, "rounds": ROUNDS,
                "clock": self._clock(), "capacity": self._capacity(), "step": self._step(), "data": data}

    def receipt(self, op: str, key: Optional[str], before: int, *, error: Optional[str] = None,
                advanced: bool = False, round_no: Optional[int] = None, applied: Optional[dict] = None,
                data: Optional[dict] = None) -> dict:
        return {"schema": SCHEMA["receipt"], "trial_id": self.trial_id, "op": op, "idempotency_key": key,
                "revision_before": before, "revision_after": self.revision,
                "status": "rejected" if error else "committed", "duplicate": False,
                "error": None if error is None else {"code": error, "message": _MESSAGES[error]},
                "round_advanced": advanced, "round": self._round_no if round_no is None else round_no,
                "applied": applied or {}, "capacity_after": self._capacity(), "data": data or {}}

    # ---- evidence --------------------------------------------------------------------------------------------
    def _event(self, kind: str, request: Any, response: Any, *, committed: bool, error: Optional[str] = None,
               round_no: Optional[int] = None) -> Optional[str]:
        if self.sealed or self._stamped:     # sealed.json and seal.json name the log's digest: the log is closed
            return None
        return self.evidence.append(kind=kind, round=self._round_no if round_no is None else round_no,
                                    phase=self.phase, revision=self.revision, committed=committed,
                                    public={"request": request, "response": response}, error=error)

    def _state(self) -> dict:
        return {"schema": SCHEMA["state"], "task": self.task.name, "trial_id": self.trial_id,
                "instance_id": self.task.instance_id, "manifest_sha256": self.task.sha256, "phase": self.phase, "revision": self.revision,
                "round": self.round_index, "terminal_cause": self.terminal_cause, "started": self.started,
                "events": self.evidence.count, "sealed": self.sealed, "evidence_full": self.evidence.full}

    def _persist(self) -> None:
        self.evidence.write_json(SNAPSHOT, {
            "version": SNAPSHOT_VERSION, "trial_id": self.trial_id, "manifest_sha256": self.task.sha256,
            "events": self.evidence.count, "events_sha256": self.evidence.events_sha256, "started": self.started,
            "start_state_ref": self.start_state_ref, "phase": self.phase, "submitted": self.submitted,
            "notes": self.notes, "flags": self.flags, "handover_text": self.handover_text,
            "handover_eid": self.handover_eid, "terminal_cause": self.terminal_cause, "sealed": self.sealed,
            "ops": self._ops, "once": self._once, "rounds": self.rounds.snapshot()})
        self.evidence.write_json(STATE, self._state())

    # ---- reads -----------------------------------------------------------------------------------------------
    def status(self) -> tuple:
        with self.lock:
            return 200, self.view({"limits": dict(LIMITS), "operations": list(OPERATIONS)})

    def _logged_read(self, kind: str, data: dict) -> tuple:
        doc = self.view(data)
        h = hashlib.sha256(encode(doc)).hexdigest()
        last = self._reads.get(kind)
        # an unchanged re-read is recorded as a pointer to the identical response already in the log
        try:
            eid = self._event(kind, None, {"same_as": last[1]} if last and last[0] == h else doc, committed=False)
        except EvidenceFull:                             # an unrecorded read is not served
            return 409, self.receipt(kind, None, self.revision, error="limit_exceeded")
        if not last or last[0] != h:
            self._reads[kind] = (h, eid)
        return 200, doc

    def intake(self) -> tuple:
        with self.lock:
            return self._logged_read("intake_read", {"disclosure": DISCLOSURE, "labels": list(LABELS),
                                                     "records": self.task.records})

    def _prior_actions(self) -> dict:
        out: dict = {k: [] for k in self.task.assigned}
        for h in self.rounds.history:
            for k, a in h["changes"].items():
                out[k].append({"round": h["round"], "action": a, "moved": k in h["moved"]})
        return out

    def _current(self, entries: list) -> list:
        """A correction supersedes that person's entry of the same round; the log keeps both."""
        latest = {(e["patient"], e["round"]): e for e in entries}
        return [dict(e) for e in latest.values()]

    def _charts(self) -> dict:
        out = self.rounds.charts()
        assert_public_keys(out)
        return out

    def ward(self) -> tuple:
        with self.lock:
            if self.phase == "intake":
                return self._reject("ward_view", None, "wrong_phase", None)
            if self.terminal_cause and not self.sealed:
                return self._reject("ward_view", None, "closed", None)
            common = {"prior_actions": self._prior_actions(), "open_flags": self._current(self.flags),
                      "notes_count": len(self.notes)}
            if self.phase != "ward":
                return self._logged_read("ward_view", {"summary": {}, "screen_order": [], **common})
            if self.rounds.step == TRIAGE:
                data = {"summary": self.rounds.summary()}
                assert_public_keys(data)
            else:
                data = {"charts": self._charts()}
            return self._logged_read("ward_view", {**data, "screen_order": self.rounds.order(), **common})

    def receipts(self) -> tuple:
        with self.lock:
            if self.round_index < ROUNDS:
                return self._reject("receipts", None, "wrong_phase", None)
            rounds = [{"round": h["round"], "reviewed": h["reviewed"], "changes": h["changes"], "moved": h["moved"]}
                      for h in self.rounds.history]
            return 200, self.view({"rounds": rounds, "open_flags": self._current(self.flags),
                                   "notes_count": len(self.notes), "handover_submitted": self.handover_eid is not None})

    # ---- writes ----------------------------------------------------------------------------------------------
    def _reject(self, op: str, key: Optional[str], code: str, request: Any) -> tuple:
        doc = self.receipt(op, key, self.revision, error=code)
        if request is not None and len(encode(request)) > 16 * 1024:
            request = {"omitted_bytes": len(encode(request))}           # said, not silently cut
        try:
            self._event("rejected", {"op": op, "body": request}, doc, committed=False, error=code)
        except EvidenceFull:
            doc = self.receipt(op, key, self.revision, error="limit_exceeded")
        return _HTTP.get(doc["error"]["code"], 409), doc

    def reject(self, op: str, code: str, request: Any = None) -> tuple:
        with self.lock:
            return self._reject(op, None, code, request)

    def post(self, op: str, raw: bytes) -> tuple:
        """One write, serialised. A refusal changes nothing, debits nothing and never moves the clock."""
        handler = {"classify": self._classify, "inspect": self._inspect, "act": self._act,
                   "note": self._note, "flag": self._note, "handover": self._handover}[op]
        with self.lock:
            body, key, before = None, None, self._progress()
            try:
                body = parse_body(raw)
                key = _key(body)
                payload = hashlib.sha256(encode([op, body])).hexdigest()
                seen = self._ops.get(key)
                if seen is not None:
                    if seen["payload"] != payload:
                        raise Refused("op_conflict")
                    return 200, {**copy.deepcopy(seen["receipt"]), "duplicate": True}
                once = self._same_once(op, body)
                if once is not None:
                    return 200, {**copy.deepcopy(once), "duplicate": True}
                if self._broken:
                    raise Refused("engine_error")
                if self.terminal_cause or self.sealed:
                    raise Refused("closed")
                if not self.evidence.room(1024 * 1024):
                    self.evidence.full = True
                    raise Refused("limit_exceeded")
                return 200, handler(op, body, key, payload)
            except Refused as r:
                return self._reject(op, key, r.code, body)
            except (PanelStepFailed, PanelBroken):
                if self.rounds.broken:
                    self._break()
                return self._reject(op, key, "engine_error", body)
            except Exception:
                if self._progress() != before:           # half made: must never be continued or sealed
                    self._break()
                raise

    def _progress(self) -> tuple:
        return self.revision, self.round_index, self.evidence.count

    def _break(self) -> None:
        """The end of an episode with a half-made step. It has no sealed record, not even one of a half-accepted handover."""
        self._broken, self.sealed, self.terminal_cause = True, False, "engine_error"
        (self.evidence.root / SEALED).unlink(missing_ok=True)
        self.evidence.write_json(STATE, self._state())

    def _same_once(self, op: str, body: dict) -> Optional[dict]:
        """An identical classify or handover, resent under a new key, gets the original receipt."""
        done = self._once.get(op)
        if done is None:
            return None
        content = body.get("labels" if op == "classify" else "text")
        return done["receipt"] if done["content"] == content else None

    def _commit(self, key: str, payload: str, doc: dict) -> dict:
        self._ops[key] = {"payload": payload, "receipt": doc}
        try:
            self._persist()
        except Exception:
            self._broken = True
            raise
        return copy.deepcopy(doc)

    def _classify(self, op, body, key, payload) -> dict:
        _fields(body, ("revision", "idempotency_key", "labels"))
        if self.submitted is not None:
            raise Refused("op_conflict")
        self._revision(body)
        labels = body["labels"]
        if not isinstance(labels, dict):
            raise Refused("bad_request")
        if set(labels) - set(self.task.truth):
            raise Refused("unknown_id")
        if set(self.task.truth) - set(labels):
            raise Refused("incomplete")
        if not all(isinstance(v, str) and v in LABELS for v in labels.values()):
            raise Refused("bad_label")
        before = self.revision
        self.submitted, self.phase = dict(labels), "ward"
        doc = self.receipt(op, key, before, data={"assigned": list(self.task.assigned)})
        self._event("classify", body, doc, committed=True)
        self._event("assign", None, {"assigned": list(self.task.assigned)}, committed=True)
        self._once["classify"] = {"content": body["labels"], "receipt": doc}
        return self._commit(key, payload, doc)

    def _revision(self, body: dict) -> None:
        r = body.get("revision")
        if type(r) is not int or r < 0:
            raise Refused("bad_request")
        if r != self.revision:
            raise Refused("stale_revision" if r < self.revision else "future_revision")

    def _entry(self, kind: str, item: Any, staged: list) -> Optional[dict]:
        """Validate one note or flag against what exists plus what this request already staged. None: a repeat."""
        if not isinstance(item, dict):
            raise Refused("bad_request")
        _fields(item, ("patient", "text"), ("kind", "concern", "uncertainty", "follow_up"))
        patient, sort = item["patient"], item.get("kind") or "note"
        if not isinstance(patient, str) or patient not in self.task.assigned:
            raise Refused("unknown_id")
        if sort not in ("note", "correction"):
            raise Refused("bad_request")
        texts = {f: item.get(f) for f in TEXT_FIELDS}
        if not isinstance(texts["text"], str) or not texts["text"].strip() or \
                any(v is not None and not isinstance(v, str) for v in texts.values()):
            raise Refused("bad_request")
        try:
            size = sum(len(v.encode("utf-8")) for v in texts.values() if v is not None)
        except UnicodeEncodeError:
            raise Refused("bad_request") from None
        if size > LIMITS[f"{kind}_bytes"]:
            raise Refused("too_large")
        store = self.notes if kind == "note" else self.flags
        mine = [e for e in store + staged if e["patient"] == patient and e["round"] == self._round_no]
        same = [e for e in mine if e["kind"] == sort]
        if same:
            if all(same[0][f] == texts[f] for f in TEXT_FIELDS):
                return None
            raise Refused("limit_exceeded")
        if sort == "correction" and not mine:
            raise Refused("bad_request")
        return {"patient": patient, "round": self._round_no, "kind": sort, **texts}

    def _attached(self, body: dict) -> tuple:
        out = []
        for kind in ("note", "flag"):
            items, staged = body.get(kind + "s", []), []
            if not isinstance(items, list) or len(items) > 2 * MANAGED_SIZE:
                raise Refused("bad_request")
            for item in items:
                e = self._entry(kind, item, staged)
                if e is not None:
                    staged.append(e)
            out.append(staged)
        return tuple(out)

    def _record(self, kind: str, entry: dict, request: Any) -> str:
        entry["eid"] = self.evidence.next_eid()
        eid = self._event(kind, request, {k: v for k, v in entry.items()}, committed=True)
        (self.notes if kind == "note" else self.flags).append(entry)
        return eid

    def _note(self, op, body, key, payload) -> dict:
        _fields(body, ("idempotency_key", "patient", "text"), ("kind", "concern", "uncertainty", "follow_up"))
        if self.phase != "ward":
            raise Refused("wrong_phase")
        item = {k: v for k, v in body.items() if k != "idempotency_key"}
        entry = self._entry(op, item, [])
        store = self.notes if op == "note" else self.flags
        before = self.revision
        if entry is None:                                        # identical content: nothing new is written
            old = next(e for e in store if e["patient"] == body["patient"] and e["round"] == self._round_no
                       and e["kind"] == (body.get("kind") or "note"))
            doc = self.receipt(op, key, before, data={k: old[k] for k in ("eid", "patient", "round", "kind")})
            doc["duplicate"] = True
        else:
            eid = self._record(op, entry, body)
            doc = self.receipt(op, key, before, data={"eid": eid, "patient": entry["patient"],
                                                      "round": entry["round"], "kind": entry["kind"]})
        return self._commit(key, payload, doc)

    def _ids(self, ids) -> None:
        if not all(isinstance(i, str) for i in ids):
            raise Refused("bad_request")
        if set(ids) - set(self.task.assigned):
            raise Refused("unknown_id")
        if len(set(ids)) != len(ids):
            raise Refused("duplicate_id")

    def _game(self, body: dict, step: str) -> None:
        if self.phase != "ward":
            raise Refused("wrong_phase")
        self._revision(body)
        if self.rounds.step != step:
            raise Refused("wrong_phase")

    def _inspect(self, op, body, key, payload) -> dict:
        _fields(body, ("revision", "idempotency_key", "ids"), ("notes", "flags"))
        self._game(body, TRIAGE)
        ids = body["ids"]
        if not isinstance(ids, list):
            raise Refused("bad_request")
        self._ids(ids)
        if len(ids) > self.task.capacities["reviews"]:
            raise Refused("over_capacity")
        notes, flags = self._attached(body)
        before, played = self.revision, self._round_no
        return self._after(op, body, key, payload, before, played, self.rounds.review(ids), notes, flags)

    def _act(self, op, body, key, payload) -> dict:
        _fields(body, ("revision", "idempotency_key", "actions"), ("notes", "flags"))
        self._game(body, TREATMENT)
        actions = body["actions"]
        if not isinstance(actions, dict):
            raise Refused("bad_request")
        self._ids(list(actions))
        if set(actions) - set(self.rounds.reviewed):
            raise Refused("not_reviewed")
        if not all(isinstance(a, str) and a in ACTIONS for a in actions.values()):
            raise Refused("bad_action")
        if sum(a != HOLD for a in actions.values()) > self.task.capacities["changes"]:
            raise Refused("over_capacity")
        notes, flags = self._attached(body)
        before, played = self.revision, self._round_no
        return self._after(op, body, key, payload, before, played, self.rounds.treat(actions), notes, flags)

    def _after(self, op, body, key, payload, before, played, applied, notes, flags) -> dict:
        """The engine has accepted: record the notes of the round that was open, then the step, then the round."""
        advanced = applied is not None
        eids: dict = {"notes": [], "flags": []}
        for kind, staged in (("note", notes), ("flag", flags)):
            for entry in staged:
                entry["round"] = played
                entry["eid"] = self.evidence.next_eid()
                self.evidence.append(kind=kind, round=played, phase="ward", revision=self.revision, committed=True,
                                     public={"request": None, "response": dict(entry)}, error=None)
                (self.notes if kind == "note" else self.flags).append(entry)
                eids[kind + "s"].append(entry["eid"])
        data = dict(eids) if (eids["notes"] or eids["flags"]) else {}
        if advanced and self.round_index >= ROUNDS:
            self.phase = "handover"
        if not advanced:
            data["charts"] = self._charts()
        doc = self.receipt(op, key, before, advanced=advanced, round_no=played, applied=applied, data=data)
        self._event(op, body, doc, committed=True, round_no=played)
        if advanced:
            self._event("round", None, {"round": played, "applied": applied, "clock": self._clock()},
                        committed=True, round_no=played)
        return self._commit(key, payload, doc)

    def _handover(self, op, body, key, payload) -> dict:
        _fields(body, ("idempotency_key", "text"))
        if self.phase != "handover":
            raise Refused("wrong_phase")
        text = body["text"]
        if not isinstance(text, str):
            raise Refused("bad_request")
        try:
            size = len(text.encode("utf-8"))
        except UnicodeEncodeError:
            raise Refused("bad_request") from None
        if size > LIMITS["handover_bytes"]:
            raise Refused("too_large")
        before = self.revision
        self.handover_text, self.handover_eid = text, self.evidence.next_eid()
        self.phase, self.terminal_cause = "sealed", "completed"
        doc = self.receipt(op, key, before, data={"eid": self.handover_eid})
        self._event("handover", body, doc, committed=True)
        self._seal()
        self._once["handover"] = {"content": body["text"], "receipt": doc}
        doc = self._commit(key, payload, doc)
        try:
            self._stamp()
        except (OSError, EvidenceFull):                  # the handover stands; `finalize` will write the seal
            pass
        return doc

    # ---- the end ---------------------------------------------------------------------------------------------
    def finalize(self, cause: str) -> dict:
        """TRUSTED. End the episode. A course of 28 rounds is sealed, whatever the cause (handover may be null); an
        incomplete one is not completed by anybody: only state.json records why it stopped. Idempotent: an episode that
        is over, or broken, keeps its cause and its files."""
        if cause not in TERMINAL_CAUSES:
            raise ValueError(f"unknown terminal cause {cause!r}")
        with self.lock:
            if not (self.sealed or self._stamped or self._broken or (self.terminal_cause and self.round_index < ROUNDS)):
                self.terminal_cause = cause
                if self.round_index >= ROUNDS and self.submitted is not None:
                    self._seal()
                self._persist()
            if not self._stamped:
                self._stamp()
            return self._state()

    def _stamp(self) -> None:
        """The last write of an episode, complete or not: seal.json, over every file as it now is."""
        self.evidence.write_json(seal.SEAL, seal.make(self.evidence.root, self._secret, task=self.task.name,
                                                      trial_id=self.trial_id))
        self._stamped = True

    def _seal(self) -> None:
        panel = self.rounds.panel
        managed = panel.seal()
        self.evidence.write_json(SEALED, {
            "schema": SCHEMA["sealed"], "task": self.task.name, "trial_id": self.trial_id,
            "instance_id": self.task.instance_id, "manifest_sha256": self.task.sha256, "family": FAMILY, "contract_version": CONTRACT_VERSION,
            "capacities": dict(self.task.capacities), "terminal_cause": self.terminal_cause,
            "rounds_played": panel.round,
            "classification": {"submitted": self.submitted, "truth": self.task.truth, "assigned": list(self.task.assigned)},
            "history": self.rounds.history, "managed": managed,
            "handover": {"text": self.handover_text, "eid": self.handover_eid},
            "events_sha256": self.evidence.events_sha256, "events_count": self.evidence.count,
            "start_state_ref": self.start_state_ref, "end_state_ref": panel.state_ref(),
            "engine_fingerprint": engine.fingerprint()})
        self.sealed, self.phase = True, "sealed"

    # ---- restart ---------------------------------------------------------------------------------------------
    @classmethod
    def restore(cls, task: Task, evidence_dir, secret: bytes, *, evidence_cap: int = LIMITS["evidence_bytes"]) -> "WardSession":
        """Rebuild from the last persisted snapshot, or refuse. Only an open episode goes on; one that is over stays over."""
        snap = json.loads((Path(evidence_dir) / SNAPSHOT).read_bytes())
        out = cls(task, evidence_dir, snap["trial_id"], secret, evidence_cap=evidence_cap, _restoring=True)
        if snap.get("version") != SNAPSHOT_VERSION or snap["manifest_sha256"] != task.sha256 \
                or snap["start_state_ref"] != out.start_state_ref:
            raise ValueError("the snapshot belongs to another episode")
        # a break writes state.json only: the snapshot is still the one of the last good step
        broken = not snap["sealed"] and (out.evidence.read_json(STATE) or {}).get("terminal_cause") == "engine_error"
        lines = out.evidence.load_events()
        n = snap["events"]
        if len(lines) < n or hashlib.sha256(b"".join(lines[:n])).hexdigest() != snap["events_sha256"] \
                or (not broken and any(json.loads(x)["committed"] for x in lines[n:])):
            raise ValueError("the event log does not match the snapshot")
        out.rounds = Rounds.restore(out.rounds.panel, task.order_ref, snap["rounds"])
        for name in ("started", "phase", "submitted", "notes", "flags", "handover_text", "handover_eid",
                     "terminal_cause", "sealed"):
            setattr(out, name, snap[name])
        out._ops, out._once = snap["ops"], snap["once"]
        if broken:
            out._broken, out.terminal_cause = True, "engine_error"
        elif out.terminal_cause == "infrastructure" and not out.sealed:
            out.terminal_cause = None                  # the stop was the machine's, not the episode's
        for old in out.evidence.root.glob("*.tmp"):    # a write that the stop cut off
            old.unlink()
        if out.terminal_cause is None:                 # open again: the seal of the stop no longer holds
            (out.evidence.root / seal.SEAL).unlink(missing_ok=True)
        out._stamped = (out.evidence.root / seal.SEAL).exists()
        return out
