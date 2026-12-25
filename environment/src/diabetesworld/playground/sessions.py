"""Durable runs on top of the adapter: commit, restore, compare, verify, cohort units, export, reset.

A case document holds the opening state and the intake (stage, labs, attempts, diagnosis); every decision and every
intake event is its own document. One lock serialises mutations: the
simulator is serial anyway, and it makes "same operation twice" run the transition once. The store transaction
still enforces revision and idempotency, so a second process cannot double-commit either.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Optional

from diabetesworld.playground import present
from diabetesworld.playground.adapter import GUIDED, Adapter, Live
from diabetesworld.playground.errors import ApiError
from diabetesworld.playground.metrics import metrics, pair, verdict
from diabetesworld.playground.schemas import (AdvanceJobReq, Block, BranchResult, BranchSpec, CaseState, CaseSummary, ChildRef,
                             CohortSummary, CompareReq, Comparison, ContinueReq, CreateCaseReq, CreateJobReq, DecideReq,
                             Delta, DiagnosisReq, DiagnosisResult, Intake, Job, LabReq, Limits, Lineage,
                             PreEpisode, Proof, Revealed, StartReq, StrategyOutcome, Unit, Verification, VerifyReq, Visit)
from diabetesworld.playground.store import Doc, Require, Store, Write

log = logging.getLogger("diabetesworld.playground")
BLOCK_MIN, SAMPLES, TOTAL = present.BLOCK_MIN, present.SAMPLES, present.DECISIONS
LIMITS = Limits()
WARM_CASES = 16
MAX_ATTEMPTS = 100      # later non-matching answers are still answered, but no longer stored one by one
INTAKE = ("report", "matched")
_STATUS = {None: "active", "completed_14_days": "complete"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_id(prefix: str) -> str:
    return f"{prefix}{secrets.token_hex(10)}"


def _digest(route: str, target: str, req) -> str:
    body = req.model_dump(mode="json", exclude={"op_id"})
    return hashlib.sha256(json.dumps([route, target, body], sort_keys=True).encode()).hexdigest()


def _stage(b: dict) -> str:
    """Runs saved before the guided visit have no stage: they are past the intake."""
    return b["stage"] if b.get("stage") in INTAKE else "treatment" if b["status"] == "active" else "review"


def _condition(b: dict) -> dict:
    """Before treatment only what the visitor chose: label and difficulty. The note is a hint."""
    return {**b["condition"], "note": None} if _stage(b) == "report" else b["condition"]


def _intake(b: dict) -> tuple[tuple[str, ...], Optional[str]]:
    """What a rebuild restores before the decisions: lab keys in order, and the matched answer."""
    return tuple(r["key"] for r in b.get("labs", ())), (b.get("diagnosis") or {}).get("key")


def _series(steps: list[dict]) -> list:
    return [g for s in steps for g in s["series"]]


class SessionManager:
    def __init__(self, adapter: Adapter, store: Store, patients: list[dict]):
        self.adapter, self.store = adapter, store
        self.patients = {p["id"]: p for p in patients}
        self._mutex = threading.RLock()
        self._warm: OrderedDict[tuple[str, str], Live] = OrderedDict()

    # ---- documents and commit --------------------------------------------------------------
    def _doc(self, kind: str, id: str, body: dict, parent: Optional[str] = None, seq: int = 0) -> Doc:
        return Doc(kind, id, body, parent, seq)

    def _case_doc(self, body: dict) -> Doc:
        return self._doc("case", body["id"], body, body["lineage"]["parent_id"])

    def _case(self, owner: str, case_id: str) -> dict:
        doc = self.store.get(owner, "case", case_id)
        if doc is None:
            raise ApiError("not_found")
        return doc.body

    def _open(self, owner: str, case_id: str) -> dict:
        """A case whose simulation has started. The one gate in front of every treatment route."""
        body = self._case(owner, case_id)
        if _stage(body) in INTAKE:
            raise ApiError("wrong_stage")
        return body

    def _steps(self, owner: str, body: dict) -> list[dict]:
        steps = [d.body for d in self.store.query(owner, "decision", parent=body["id"])][:body["revision"]]
        if [s["turn"] for s in steps] != list(range(1, body["revision"] + 1)):
            log.error("decision log incomplete")
            raise ApiError("restore_mismatch")
        return steps

    def _receipt(self, owner: str, case_id: str) -> str:
        doc = self.store.get(owner, "receipt", case_id)
        if doc is None:
            raise ApiError("restore_mismatch")
        return doc.body["text"]

    def _done(self, owner: str, op_id: str, digest: str) -> Optional[dict]:
        op = self.store.get_op(owner, op_id)
        if op is None:
            return None
        if op["digest"] != digest:
            raise ApiError("op_conflict")
        return op["result"]

    def _commit(self, owner, op_id, digest, requires, writes, result) -> tuple[dict, bool]:
        """-> (recorded result, was it committed by this call)."""
        out = self.store.commit(owner, op_id, digest, requires, writes, result)
        if out.status == "op_conflict":
            raise ApiError("op_conflict")
        if out.status == "precondition_failed":
            doc = self.store.get(owner, out.failed.kind, out.failed.id) if out.failed else None
            if doc is None:
                raise ApiError("not_found")
            raise ApiError("stale_revision", doc.body.get("revision"))
        return out.result, out.status == "committed"

    # ---- warm cases ------------------------------------------------------------------------
    def _keep(self, owner: str, case_id: str, live: Live) -> None:
        self._warm[(owner, case_id)] = live
        self._warm.move_to_end((owner, case_id))
        while len(self._warm) > WARM_CASES:
            self._warm.popitem(last=False)

    def _live(self, owner: str, body: dict, steps: list[dict]) -> Live:
        """The case at its present boundary: warm, or rebuilt and checked against every stored block."""
        live = self._warm.get((owner, body["id"]))
        labs, answer = _intake(body)
        if live is None or (live.done, live.labs, live.answer) != (body["revision"], labs, answer):
            live = self.adapter.rebuild(body["patient_id"], self._receipt(owner, body["id"]), body["opening"], steps, labs,
                                        answer)
            self._keep(owner, body["id"], live)
        return live

    # ---- state -----------------------------------------------------------------------------
    def _summary(self, b: dict) -> CaseSummary:
        return CaseSummary(
            id=b["id"], display_id=b["display_id"], patient_id=b["patient_id"], title=b["title"],
            created_at=b["created_at"], updated_at=b["updated_at"],
            revision=b["revision"], status=b["status"], stage=_stage(b), flow=b["flow"],
            assessment_only=_stage(b) == "matched" and b["opening"] is None,
            condition=_condition(b), headline=present.headline(b["chart"]),
            parent_id=b["lineage"]["parent_id"], branch_label=b["lineage"]["branch_label"],
            verification_state=b["verification"]["state"])

    def cases(self, owner: str) -> list[CaseSummary]:
        rows = [self._summary(d.body) for d in self.store.query(owner, "case", newest_first=True)]
        return sorted(rows, key=lambda c: c.updated_at, reverse=True)

    def state(self, owner: str, case_id: str, revision: Optional[int] = None) -> CaseState:
        """The committed run; with `revision`, as it stood right after that many decisions (a repeated request)."""
        doc = self.store.get(owner, "case", case_id)
        if doc is None:
            raise ApiError("not_found")
        b = doc.body
        if _stage(b) in INTAKE:
            raise ApiError("wrong_stage")
        steps = self._steps(owner, b)
        if revision is not None and revision < b["revision"]:
            steps = steps[:revision]
            b = {**b, "revision": revision, "status": "active", "terminal_reason": None,
                 "updated_at": steps[-1]["at"] if steps else b["created_at"], "verification": {"state": "not_checked"}}
        last, opening = steps[-1] if steps else None, b["opening"]
        now = last["current"] if last else opening["current"]
        children = [d.body for d in self.store.query(owner, "case", parent=case_id)]
        return CaseState(
            id=b["id"], display_id=b["display_id"], patient_id=b["patient_id"], title=b["title"],
            stage=_stage(b), flow=b["flow"],
            diagnosis_label=(present.DIAGNOSES[b["diagnosis"]["key"]] if b["flow"] == "guided"
                             else "Type 1 diabetes (supplied)"),
            labs=b.get("labs", []), revision=b["revision"], status=b["status"], terminal_reason=b["terminal_reason"], condition=b["condition"],
            lineage=Lineage(**b["lineage"], children=[ChildRef(
                id=c["id"], display_id=c["display_id"], prefix_len=c["lineage"]["prefix_len"],
                label=c["lineage"]["branch_label"], title=c["branch_title"],
                comparison_id=c["lineage"]["comparison_id"]) for c in children]),
            created_at=b["created_at"], updated_at=b["updated_at"],
            chart=b["chart"], clock=present.clock((last or opening)["clock"], b["revision"], b["status"] == "complete"),
            pre_episode=PreEpisode(series=opening["series"], summary=opening["summary"]),
            blocks=[Block(turn=s["turn"], t_start_min=BLOCK_MIN * (s["turn"] - 1), series=s["series"],
                          summary=s["summary"], decision=present.decision(s)) for s in steps],
            current=now, episode_metrics=metrics(_series(steps), 0) if steps else None,
            pre_episode_metrics=metrics(opening["series"], -BLOCK_MIN),
            effective_changes=now["treatment"]["effective_changes_so_far"],
            capped_requests=now["treatment"]["clipped_requests_so_far"], verification=b["verification"])

    def visit(self, owner: str, case_id: str) -> Visit:
        """What the browser may know at the case's own stage: the intake allowlist, or the whole run."""
        doc = self.store.get(owner, "case", case_id)
        if doc is None:
            raise ApiError("not_found")
        b, stage = doc.body, _stage(doc.body)
        out = dict(id=case_id, stage=stage, flow=b["flow"])
        if stage not in INTAKE:
            case = self.state(owner, case_id)
            return Visit(**{**out, "stage": case.stage}, case=case)
        is_open, supplied = stage == "report", b["flow"] == "management"
        revealed = None
        if supplied:
            revealed = Revealed(key="type_1", label="Type 1 diabetes (supplied)", disclosure=[])
        elif not is_open:
            key = b["diagnosis"]["key"]
            revealed = Revealed(key=key, label=present.DIAGNOSES[key], disclosure=present.DISCLOSURE + (
                [] if b["opening"] is not None else [present.ASSESSMENT_ONLY]))
        return Visit(**out, intake=Intake(
            id=case_id, display_id=b["display_id"], patient_id=b["patient_id"], title=b["title"], summary=b["summary_text"],
            flow=b["flow"], stage=stage, created_at=b["created_at"], updated_at=b["updated_at"],
            headline=present.headline(b["chart"]), patient=present.patient(b["chart"]),
            condition=_condition(b), labs_open=is_open,
            lab_options=present.lab_options(b["offered"], _intake(b)[0]) if is_open else [], lab_results=b["labs"],
            options=[] if supplied else present.OPTIONS, attempts=b["attempts"], revealed=revealed,
            management_available=None if is_open else b["opening"] is not None,
            chart=b["chart"] if supplied else []))

    # ---- intake: labs, diagnosis, start ----------------------------------------------------
    def _record(self, owner: str, req, digest: str, body: dict, event: dict, live: Optional[Live], result: dict) -> dict:
        """Append intake event n and the changed case document in one transaction. `body` is already changed."""
        n, now = body["intake_rev"] + 1, _iso(_now())
        body |= {"intake_rev": n, "updated_at": now}
        event_id = f"{body['id']}:{n:02d}"
        done, mine = self._commit(
            owner, req.op_id, digest, [Require("revision", "case", body["id"], 0), Require("absent", "event", event_id)],
            [Write("put", self._case_doc(body))]
            + [Write("put", self._doc("event", event_id, {**event, "n": n, "at": now}, body["id"], n))], result)
        if mine and live is not None:
            self._keep(owner, body["id"], live)
        return done

    def _take(self, owner: str, body: dict) -> Live:
        """The warm case, removed from the cache: it is about to be changed in place, and only a commit puts it back."""
        live = self._live(owner, body, [])
        del self._warm[(owner, body["id"])]
        return live

    def labs(self, owner: str, case_id: str, req: LabReq) -> Visit:
        digest = _digest("labs", case_id, req)
        with self._mutex:
            if self._done(owner, req.op_id, digest) is None:
                body = self._case(owner, case_id)
                if _stage(body) != "report":
                    raise ApiError("wrong_stage")
                if req.test not in body["offered"]:
                    raise ApiError("invalid_request")
                if req.test not in _intake(body)[0]:
                    live, got = self.adapter.request_lab(self._take(owner, body), req.test)
                    result = present.lab_result(req.test, got).model_dump()
                    body["labs"].append(result)
                    self._record(owner, req, digest, body, {"type": "lab", "result": result}, live, {"case_id": case_id})
        return self.visit(owner, case_id)

    def diagnose(self, owner: str, case_id: str, req: DiagnosisReq) -> DiagnosisResult:
        digest = _digest("diagnosis", case_id, req)
        with self._mutex:
            done = self._done(owner, req.op_id, digest)
            if done is None:
                body = self._case(owner, case_id)
                if _stage(body) != "report":
                    if _intake(body)[1] != req.answer:
                        raise ApiError("wrong_stage")
                    done = {"matched": True}
                elif self.adapter.matches(self._live(owner, body, []), req.answer):
                    live = self.adapter.submit(self._take(owner, body), req.answer)
                    body |= {"stage": "matched", "diagnosis": {"key": req.answer}}
                    done = self._record(owner, req, digest, body, {"type": "match", "answer": req.answer}, live,
                                        {"case_id": case_id, "matched": True})
                elif body["attempts"] >= MAX_ATTEMPTS:
                    done = {"matched": False}
                else:
                    body["attempts"] += 1
                    done = self._record(owner, req, digest, body, {"type": "attempt", "answer": req.answer}, None,
                                        {"case_id": case_id, "matched": False})
        return DiagnosisResult(matched=done["matched"], message=present.MATCHED if done["matched"] else present.NOT_MATCHED,
                               visit=self.visit(owner, case_id))

    def start(self, owner: str, case_id: str, req: StartReq) -> Visit:
        digest = _digest("start", case_id, req)
        with self._mutex:
            if self._done(owner, req.op_id, digest) is None:
                body = self._case(owner, case_id)
                if _stage(body) == "report":
                    raise ApiError("wrong_stage")
                if _stage(body) == "matched":
                    if body["opening"] is None:
                        raise ApiError("no_management")
                    body["stage"] = "treatment"
                    self._record(owner, req, digest, body, {"type": "start"}, None, {"case_id": case_id})
        return self.visit(owner, case_id)

    # ---- create, decide, continue ----------------------------------------------------------
    def create(self, owner: str, req: CreateCaseReq) -> Visit:
        patient = self.patients.get(req.patient_id)
        if patient is None:
            raise ApiError("unknown_patient")
        digest = _digest("create", "", req)
        with self._mutex:
            done = self._done(owner, req.op_id, digest)
            if done is None:
                d = self.adapter.open(patient["id"])
                case_id, now = _new_id("c"), _iso(_now())
                guided = patient["task"] == GUIDED
                body = {
                    "id": case_id, "display_id": present.display_id(case_id), "patient_id": patient["id"],
                    "title": patient["title"], "summary_text": patient["summary"], "revision": 0, "status": "active",
                    "terminal_reason": None, "created_at": now, "updated_at": now,
                    "flow": "guided" if guided else "management", "stage": "report" if guided else "matched",
                    "intake_rev": 0, "attempts": 0, "labs": [], "diagnosis": None,
                    "offered": [k for k in present.LABS if k in d.requestable],
                    "condition": present.condition(patient["scenario"], d.live.case.private_receipt().get(
                        "scenario_difficulty")).model_dump(),
                    "chart": [g.model_dump() for g in present.chart(d.baseline)],
                    "opening": d.opening, "branch_title": None,
                    "lineage": Lineage(root_id=case_id).model_dump(exclude={"children"}),
                    "verification": {"state": "not_checked"}}
                done, mine = self._commit(
                    owner, req.op_id, digest, [Require("absent", "case", case_id)],
                    [Write("put", self._case_doc(body)),
                     Write("put", self._doc("receipt", case_id, {"text": d.receipt}, case_id))],
                    {"case_id": case_id, "revision": 0})
                if mine:
                    self._keep(owner, case_id, d.live)
        return self.visit(owner, done["case_id"])

    def decide(self, owner: str, case_id: str, req: DecideReq) -> CaseState:
        return self._advance(owner, case_id, req, _digest("decide", case_id, req), 1, None)

    def continue_(self, owner: str, case_id: str, req: ContinueReq) -> CaseState:
        return self._advance(owner, case_id, req, _digest("continue", case_id, req), req.blocks, req.strategy)

    def _advance(self, owner, case_id, req, digest, blocks: int, strategy: Optional[str]) -> CaseState:
        with self._mutex:
            done = self._done(owner, req.op_id, digest)
            if done is None:
                body = self._open(owner, case_id)
                rev = body["revision"]
                if req.expected_revision != rev:
                    raise ApiError("stale_revision", rev)
                if body["status"] != "active":
                    raise ApiError("episode_over" if body["status"] == "complete" else "episode_truncated")
                steps = self._steps(owner, body)
                live = self._live(owner, body, steps)
                origin, start = f"script:{strategy}" if strategy else "manual", rev
                if strategy:
                    if steps and steps[-1]["origin"] == origin:     # resumed block by block: keep its own position
                        start = steps[-1]["script_start"]
                    script = self.adapter.script(strategy, self._receipt(owner, case_id), start)
                    choose = lambda i: script(rev - start + i)
                else:
                    choose = lambda i: req.action
                live, new = self.adapter.run(live, choose, min(blocks, TOTAL - rev))
                writes = []
                self._annotate(steps, new, [(origin, start)] * len(new))
                writes += self._decision_writes(case_id, new)
                self._move(body, live)
                done, mine = self._commit(owner, req.op_id, digest, [Require("revision", "case", case_id, rev)],
                                          [Write("put", self._case_doc(body))] + writes,
                                          {"case_id": case_id, "revision": live.done})
                if mine:
                    self._keep(owner, case_id, live)
        return self.state(owner, done["case_id"], done["revision"])

    @staticmethod
    def _annotate(before: list[dict], new: list[dict], origins: list[tuple[str, int]]) -> None:
        previous, at = before[-1]["summary"] if before else None, _iso(_now())
        for step, (origin, start) in zip(new, origins):
            step |= {"origin": origin, "script_start": start, "at": at, "note": present.note(step["summary"], previous)}
            previous = step["summary"]

    def _decision_writes(self, case_id: str, steps: list[dict]) -> list[Write]:
        return [Write("put", self._doc("decision", f"{case_id}:{s['turn']:02d}", s, case_id, s["turn"])) for s in steps]

    @staticmethod
    def _move(body: dict, live: Live) -> None:
        body |= {"revision": live.done, "status": _STATUS.get(live.terminal, "truncated"),
                 "terminal_reason": live.terminal, "updated_at": _iso(_now()),
                 "verification": {"state": "not_checked"}}
        body["stage"] = _stage(body)

    # ---- compare ---------------------------------------------------------------------------
    def compare(self, owner: str, case_id: str, req: CompareReq) -> Comparison:
        arena = req.kind == "arena"
        for b in req.branches:
            if arena != (b.kind == "strategy") or (b.strategy if arena else b.action) is None \
                    or (b.action if arena else b.strategy) is not None:
                raise ApiError("invalid_request")
        digest = _digest("compare", case_id, req)
        with self._mutex:
            done = self._done(owner, req.op_id, digest)
            if done is None:
                done = self._compare(owner, case_id, req, digest)
        return self.comparison(owner, done["comparison_id"])

    def _compare(self, owner: str, case_id: str, req: CompareReq, digest: str) -> dict:
        parent, k = self._open(owner, case_id), req.prefix_len
        if k > parent["revision"]:
            raise ApiError("invalid_request")
        if k == parent["revision"] and parent["status"] == "truncated":
            raise ApiError("episode_truncated")
        steps, receipt = self._steps(owner, parent), self._receipt(owner, case_id)
        prefix, tail = steps[:k], steps[k + 1:]
        horizon = min(req.horizon_blocks, TOTAL - k)
        continuation = "strategy" if req.kind == "arena" else req.continuation
        if continuation == "replay_original":       # only as many later requests as the parent really made
            horizon = min(horizon, 1 + len(tail))
        base = (self._live(owner, parent, steps) if k == parent["revision"]
                else self.adapter.rebuild(parent["patient_id"], receipt, parent["opening"], prefix, *_intake(parent)))
        comparison_id, now, root = _new_id("m"), _iso(_now()), parent["lineage"]["root_id"]
        writes, lives, results = [], {}, []
        for label, spec in zip("ABC", req.branches):
            choose, origins, title = self._plan(spec, continuation, tail, receipt, k, horizon)
            live, new = self.adapter.run(base, choose, horizon)
            self._annotate(prefix, new, origins)
            child = _new_id("c")
            body = {**parent, "id": child, "display_id": present.display_id(child), "created_at": now,
                    "branch_title": title,
                    "lineage": dict(root_id=root, parent_id=case_id, parent_display_id=parent["display_id"], prefix_len=k,
                                    branch_label=label, comparison_id=comparison_id)}
            self._move(body, live)
            writes += [Write("put", self._case_doc(body)), Write("put", self._doc("receipt", child, {"text": receipt}, child))]
            writes += self._decision_writes(child, prefix + new)
            lives[child] = live
            series = _series(new) + [None] * (SAMPLES * (horizon - len(new)))
            results.append(BranchResult(
                label=label, case_id=child, display_id=body["display_id"], spec=spec, title=title,
                decisions=[present.decision(s) for s in new], series=series, metrics=metrics(series, BLOCK_MIN * k),
                effective_changes=sum(not s["record"]["no_op"] for s in new), cap_hits=sum(s["cap_hit"] for s in new),
                status=body["status"]))
        checks = self.adapter.pairing_checks(receipt, prefix, list(lives.values()), horizon)
        ok = all(c.ok for c in checks)
        if not ok:
            log.error("pairing check failed")
        history = parent["opening"]["series"] + _series(prefix)
        shared = history[-2 * SAMPLES:]
        a = results[0]
        out = Comparison(
            id=comparison_id, kind=req.kind, parent_id=case_id, parent_display_id=parent["display_id"], prefix_len=k,
            fork_t_min=BLOCK_MIN * k, horizon_blocks=horizon, continuation=continuation, proof=Proof(ok=ok, checks=checks),
            shared_t_start_min=BLOCK_MIN * k - 5 * len(shared), shared_series=shared, branches=results,
            pairs=[pair("A", a.series, b.label, b.series, BLOCK_MIN * k) for b in results[1:]] if ok else [],
            created_at=now)
        writes.append(Write("put", self._doc("comparison", comparison_id, out.model_dump(mode="json"), root)))
        done, mine = self._commit(owner, req.op_id, digest, [Require("present", "case", case_id)], writes,
                                  {"comparison_id": comparison_id})
        if mine:
            for child, live in lives.items():
                self._keep(owner, child, live)
        return done

    def _plan(self, spec: BranchSpec, continuation: str, tail: list[dict], receipt: str, k: int, horizon: int):
        """-> (choose(i), origin per block, title) for one branch."""
        if spec.kind == "strategy":
            return (self.adapter.script(spec.strategy, receipt, k), [(f"script:{spec.strategy}", k)] * horizon,
                    present.STRATEGY_TITLES[spec.strategy])
        title = present.ACTIONS[spec.action][0]
        if continuation == "hold":
            return (lambda i: "MAINTAIN" if i else spec.action), [("manual", k)] + [("script:maintain", k + 1)] * (horizon - 1), title
        return ((lambda i: tail[i - 1]["requested_action"] if i else spec.action),
                [("manual", k)] + [(s["origin"], s["script_start"]) for s in tail[:horizon - 1]], title)

    def comparison(self, owner: str, comparison_id: str) -> Comparison:
        doc = self.store.get(owner, "comparison", comparison_id)
        if doc is None:
            raise ApiError("not_found")
        parent = self.store.get(owner, "case", doc.body["parent_id"])
        if parent is not None and _stage(parent.body) in INTAKE:
            raise ApiError("wrong_stage")
        return Comparison(**doc.body)

    def comparisons(self, owner: str, case_id: str) -> list[dict]:
        root = self._open(owner, case_id)["lineage"]["root_id"]
        rows = [d.body for d in self.store.query(owner, "comparison", parent=root, newest_first=True)]
        return [{**{k: c[k] for k in ("id", "kind", "prefix_len", "horizon_blocks", "created_at")},
                 "titles": [b["title"] for b in c["branches"]]} for c in rows]

    # ---- verify ----------------------------------------------------------------------------
    def verify(self, owner: str, case_id: str, req: VerifyReq) -> CaseState:
        digest = _digest("verify", case_id, req)
        with self._mutex:
            done = self._done(owner, req.op_id, digest)
            if done is None:
                body = self._open(owner, case_id)
                rev = body["revision"]
                body["verification"] = self._verification(owner, body).model_dump()
                body["updated_at"] = _iso(_now())
                self._commit(owner, req.op_id, digest, [Require("revision", "case", case_id, rev)],
                             [Write("put", self._case_doc(body))], {"case_id": case_id, "revision": rev})
        return self.state(owner, case_id)

    def _verification(self, owner: str, body: dict) -> Verification:
        out = dict(scope="full" if body["revision"] == TOTAL else "partial_prefix", decisions=body["revision"],
                   checked_at=_iso(_now()))
        try:
            v = self.adapter.verify(body["patient_id"], self._receipt(owner, body["id"]), body["opening"],
                                    self._steps(owner, body), *_intake(body))
        except ApiError as e:
            if e.code == "runtime_unavailable":
                raise
            return Verification(state="unable", **out)
        except Exception as e:
            log.error("verify failed: %s", type(e).__name__)
            return Verification(state="unable", **out)
        return Verification(state=v["state"], note=v["note"], checks=v["checks"], first_discrepancy=v["first_discrepancy"],
                            digest_short=v["digest"][:12], **out)

    # ---- cohort ----------------------------------------------------------------------------
    def create_job(self, owner: str, req: CreateJobReq) -> Job:
        digest = _digest("job", "", req)
        with self._mutex:
            done = self._done(owner, req.op_id, digest)
            if done is None:
                wanted = req.filters.model_dump(exclude_none=True)
                matching = [p["id"] for p in self.patients.values() if p["task"] != GUIDED and all(
                    v in p["tags"] if k == "tag" else p[k] == v for k, v in wanted.items())]
                if not matching:
                    raise ApiError("no_match")
                chosen = matching[:req.patients]
                job_id, now = _new_id("j"), _iso(_now())
                body = {"id": job_id, "revision": 0, "strategies": req.strategies, "requested": len(chosen),
                        "patient_ids": chosen, "filters": wanted, "created_at": now, "updated_at": now}
                done, _ = self._commit(owner, req.op_id, digest, [Require("absent", "job", job_id)],
                                       [Write("put", self._doc("job", job_id, body))], {"job_id": job_id})
        return self.job(owner, done["job_id"])

    def advance_job(self, owner: str, job_id: str, req: AdvanceJobReq) -> Job:
        digest = _digest("job_advance", job_id, req)
        with self._mutex:
            if self._done(owner, req.op_id, digest) is None:
                doc = self.store.get(owner, "job", job_id)
                if doc is None:
                    raise ApiError("not_found")
                body, i = doc.body, doc.body["revision"]
                if i < body["requested"]:
                    unit, private = self._run_unit(body, i)
                    body |= {"revision": i + 1, "updated_at": _iso(_now())}
                    record = {"public": unit.model_dump(mode="json"), "private": private}
                    writes = [Write("put", self._doc("job", job_id, body)),
                               Write("put", self._doc("unit", f"{job_id}:{i:02d}", record, job_id, i))]
                    self._commit(owner, req.op_id, digest, [Require("revision", "job", job_id, i)], writes, {"job_id": job_id})
        return self.job(owner, job_id)

    def _run_unit(self, job: dict, i: int) -> tuple[Unit, Optional[dict]]:
        """One stored patient, one native fork per strategy, 28 decisions each."""
        name = job["patient_ids"][i]
        try:
            d = self.adapter.open(name)
        except ApiError as e:
            return Unit(index=i, status="refused", display_id=name, code=e.code), None
        except Exception as e:  # the same patient would fail the same way on every retry and block the job
            log.error("group patient could not be opened: %s", type(e).__name__)
            return Unit(index=i, status="failed", display_id=name, code="internal"), None
        try:
            lives, outcomes, runs = [], [], []
            for s in job["strategies"]:
                live, steps = self.adapter.run(d.live, self.adapter.script(s, d.receipt, 0), TOTAL)
                lives.append(live)
                runs.append({"strategy": s, "actions": [x["requested_action"] for x in steps], "digest": steps[-1]["digest"]})
                series = _series(steps)
                outcomes.append(StrategyOutcome(
                    strategy=s, title=present.STRATEGY_TITLES[s], metrics=metrics(series, 0), series=series,
                    effective_changes=sum(not x["record"]["no_op"] for x in steps),
                    cap_hits=sum(x["cap_hit"] for x in steps)))
            private = {"receipt": d.receipt, "runs": runs}
            code = None
            if any(live.terminal != "completed_14_days" for live in lives):
                code = "episode_truncated"
            elif not all(c.ok for c in self.adapter.pairing_checks(d.receipt, [], lives, TOTAL)):
                code = "pairing_failed"
            if code:
                return Unit(index=i, status="failed", display_id=name, code=code, outcomes=outcomes), private
            p = pair("A", outcomes[0].series, "B", outcomes[1].series, 0)
            return Unit(index=i, status="done", display_id=name, outcomes=outcomes, pair=p, verdict=verdict(p)), private
        except Exception as e:
            log.error("cohort unit failed: %s", type(e).__name__)
            return Unit(index=i, status="failed", display_id=name, code="internal"), {"receipt": d.receipt, "runs": []}

    def _job(self, b: dict, units: list[Unit]) -> Job:
        count = lambda s: sum(u.status == s for u in units)
        started = len(units)
        return Job(
            id=b["id"], status="complete" if started == b["requested"] else "incomplete", strategies=b["strategies"],
            filters=b["filters"], requested=b["requested"], started=started,
            completed=count("done"), refused=count("refused"), failed=count("failed"),
            units=units + [Unit(index=i, status="pending") for i in range(started, b["requested"])],
            summary=_cohort_summary(units), created_at=b["created_at"], updated_at=b["updated_at"])

    def _units(self, owner: str, job_id: str) -> list[Unit]:
        units = [Unit(**d.body["public"]) for d in self.store.query(owner, "unit", parent=job_id)]
        for u in units:
            for o in u.outcomes:
                o.series = None
        return units

    def job(self, owner: str, job_id: str) -> Job:
        doc = self.store.get(owner, "job", job_id)
        if doc is None:
            raise ApiError("not_found")
        return self._job(doc.body, self._units(owner, job_id))

    def jobs(self, owner: str) -> list[Job]:
        return [self._job(d.body, self._units(owner, d.id)) for d in self.store.query(owner, "job", newest_first=True)]

    def unit(self, owner: str, job_id: str, index: int) -> Unit:
        doc = self.store.get(owner, "unit", f"{job_id}:{index:02d}")
        if doc is None:
            raise ApiError("not_found")
        return Unit(**doc.body["public"])

    # ---- export and reset ------------------------------------------------------------------
    def summary(self, owner: str, case_id: str) -> dict:
        s = self.state(owner, case_id).model_dump(mode="json")
        keep = ("patient_id", "title", "display_id", "status", "terminal_reason", "revision", "created_at", "updated_at",
                "condition", "chart", "episode_metrics", "pre_episode_metrics", "effective_changes", "capped_requests",
                "verification")
        return {
            "report": "Diabetes World by Axomatic AI: run summary",
            "notice": "Synthetic patient. Research use. Not medical advice.",
            **{k: s[k] for k in keep},
            "diagnosis": {"label": s["diagnosis_label"], "flow": s["flow"]},
            "labs": [{k: r[k] for k in ("label", "display", "provenance")} for r in s["labs"]],
            "branch": None if s["lineage"]["parent_id"] is None else {
                "parent": s["lineage"]["parent_display_id"], "shared_decisions": s["lineage"]["prefix_len"],
                "label": s["lineage"]["branch_label"]},
            "decisions": [{**b["decision"], "block": b["summary"]} for b in s["blocks"]],
            "definitions": DEFINITIONS, "limitations": LIMITATIONS}

    def trajectory(self, owner: str, case_id: str) -> tuple[str, dict]:
        """-> (display id, the run as a `diabetesworld.trajectory.1` document). Not before the diagnosis."""
        body = self._case(owner, case_id)
        if _stage(body) == "report":
            raise ApiError("wrong_stage")
        steps = self._steps(owner, body)
        labs, answer = _intake(body)
        out = self.adapter.trajectory(body["patient_id"], labs, answer, [s["requested_action"] for s in steps])
        if steps and out.get("observed_cgm_mg_dl") != _series(steps):     # the digest is platform-specific
            log.error("trajectory export differs from the saved run")
            raise ApiError("restore_mismatch")
        return body["display_id"], out

    def reset(self, owner: str) -> int:
        with self._mutex:
            for key in [k for k in self._warm if k[0] == owner]:
                del self._warm[key]
            return self.store.purge_owner(owner)


def _mean(rows: list, *keys: str) -> dict:
    return {k: sum(getattr(r, k) for r in rows) / len(rows) for k in keys}


def _cohort_summary(units: list[Unit]) -> Optional[CohortSummary]:
    """Averages of patient-level values over matched patients only; samples are never pooled."""
    done = [u for u in units if u.status == "done" and u.pair and u.pair.delta_pp]
    if not done:
        return None
    outcomes = ("tir", "tbr70", "tbr54", "tar180")
    per = []
    for j, first in enumerate(done[0].outcomes):
        rows = [u.outcomes[j] for u in done]
        per.append({"strategy": first.strategy, "title": first.title,
                    **{f"mean_{k}": v for k, v in _mean([r.metrics for r in rows], *outcomes).items()},
                    "cap_hit_rate": sum(r.cap_hits for r in rows) / (TOTAL * len(rows))})
    counts: dict[str, int] = {}
    for u in done:
        counts[u.verdict] = counts.get(u.verdict, 0) + 1
    return CohortSummary(matched=len(done), mean_delta_pp=Delta(**_mean([u.pair.delta_pp for u in done], *outcomes)),
                         verdict_counts=counts, per_strategy=per)


DEFINITIONS = {
    "basis": "Sensor glucose on a 5-minute grid. Fractions are 0 to 1 over valid readings only.",
    "tir": "Share of valid readings from 70 through 180 mg/dL",
    "tbr70": "Share of valid readings below 70 mg/dL",
    "tbr54": "Share of valid readings below 54 mg/dL (part of tbr70)",
    "tar180": "Share of valid readings above 180 mg/dL",
    "coverage": "Valid readings divided by scheduled readings",
    "pre_episode": "The 12 hours before the first decision are never part of the episode results",
}
LIMITATIONS = [
    "Outcomes describe behaviour inside this simulator, not how a real patient would respond.",
    "The simulator tends to underrepresent high glucose and the variation between patients.",
    "Individual response patterns are only partly modelled, and repeated actions reach a limit quickly.",
    "Challenge conditions are designed tests.",
]
