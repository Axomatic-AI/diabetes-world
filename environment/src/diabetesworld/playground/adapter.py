"""The only module that works on a simulator case. One process-wide lock guards every call.

A `Live` is an opaque handle on a native Case at a decision boundary. Callers treat it as immutable: `run`
forks first and returns a new handle, so a failed commit never leaves a half-moved case behind.
"""
from __future__ import annotations

import json
import logging
import math
import threading
from dataclasses import dataclass, replace
from typing import Callable, Optional

from diabetesworld.playground import library, present
from diabetesworld.playground.errors import ApiError
from diabetesworld.playground.schemas import Check

log = logging.getLogger("diabetesworld.playground")
_LOCK = threading.RLock()
SAMPLES = present.SAMPLES
_MIXED = ("BASAL_UP", "MAINTAIN", "MEAL_COVER_UP", "MAINTAIN")
_CONSTANT = {"maintain": "MAINTAIN", "basal_up": "BASAL_UP", "basal_down": "BASAL_DOWN",
             "meal_up": "MEAL_COVER_UP", "meal_down": "MEAL_COVER_DOWN"}
_REFUSED = {"episode_over": "episode_over"}
GUIDED = "diagnosis_then_management"
# native class -> the answer that matches it, which is also the text recorded natively
_ANSWER = {"type_1": "type_1", "type_2": "type_2", "prediabetes": "prediabetes", "no_diabetes": "no_diabetes"}
# step keys that must be reproduced when a saved run is rebuilt, by the kind of difference reported
_REPRODUCED = {"records": ("requested_action", "record", "applied_status", "cap_hit"), "samples": ("series",),
               "result": ("summary", "current", "clock", "terminal", "digest")}
_EXACT = ("records", "samples")     # requests, applied settings and every sensor slot: bit for bit
_TREND_CUTS = (-2.0, -1.0, 1.0, 2.0)   # mg/dL per minute: where the frozen engine changes the trend word (wm/env/env.py _trend)


def _same(a, b) -> bool:
    """Equal, except that two decimal numbers may differ in their last bits. Statistics derived from the readings
    (trend slope, means) come out a few units in the last place apart on different machine types, while the readings,
    the settings and the trajectory digest (a string, so always compared exactly here) do not."""
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return False
        if "slope_mgdl_per_min" in a and a.get("label") != b.get("label"):
            # The trend word is cut from the slope at fixed values. Readings are whole numbers, so a slope can be
            # exactly on a cut, and then its last bit decides the word: -1.0000000000000016 reads "falling" on one
            # machine and -1.0 reads "flat" on another. Only that case is accepted.
            sa, sb = a["slope_mgdl_per_min"], b["slope_mgdl_per_min"]
            if not (isinstance(sa, float) and isinstance(sb, float)
                    and any(math.isclose(sa, c, abs_tol=1e-9) and math.isclose(sb, c, abs_tol=1e-9) for c in _TREND_CUTS)):
                return False
            return all(_same(a[k], b[k]) for k in a if k != "label")
        return all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
            return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b


@dataclass(frozen=True)
class Live:
    case: object            # the simulator's case object
    done: int               # decisions taken
    terminal: Optional[str]
    labs: tuple[str, ...] = ()      # requested natively, in order
    answer: Optional[str] = None    # diagnosis recorded natively


@dataclass(frozen=True)
class Opened:
    live: Live
    receipt: str            # exact private receipt text; never leaves the service
    baseline: dict          # allowlisted by present.chart
    opening: Optional[dict]  # {series, summary, current, clock, digest} before the first decision; None = no treatment
    requestable: tuple[str, ...]    # native lab names on offer; empty for management_only


def _platform(case) -> Optional[dict]:
    """Which platform computed a result. Hidden simulator values can differ in their last bits between platforms,
    and with them the trajectory digest, so a digest is only comparable on the platform that made it."""
    return case.private_receipt().get("platform")


def _differs(stored: dict, got: dict, keys) -> bool:
    """Exact digest on the same platform; on another platform only what a person sees is compared."""
    foreign = stored.get("made_on") != got["made_on"]
    return any(not _same(stored[k], got[k]) for k in keys if not (foreign and k == "digest"))


def _plain(x):
    return json.loads(json.dumps(x))


class Adapter:
    # ---- open and rebuild ----------------------------------------------------------------
    def open(self, patient_id: str) -> Opened:
        with _LOCK:
            case = library.open_case(patient_id)
            receipt = case.private_receipt()
            seen = self._readable(patient_id)
            return Opened(Live(case, 0, None), json.dumps(receipt), seen.doctor_report()["baseline"],
                          self._opening(seen), tuple(case.doctor_report()["requestable_labs"]))

    @staticmethod
    def _readable(patient_id: str):
        """A second, throwaway case whose full report can be read, so the visitor's case stays undiagnosed."""
        case = library.open_case(patient_id)
        if case._task == GUIDED:
            case.submit_diagnosis(_ANSWER[case._class])
        return case

    @staticmethod
    def _opening(case) -> Optional[dict]:
        obs = case.doctor_report().get("current")
        if obs is None:         # outside the management scope: assessment only
            return None
        return _plain({"series": [present.num(g) for g in obs["cgm_block_series"]],
                       "summary": present.summary(obs["last_block_summary"]).model_dump(),
                       "current": present.current(obs).model_dump(), "clock": obs["clock"],
                       "digest": case.export_trajectory()["trajectory_sha"], "made_on": _platform(case)})

    def rebuild(self, patient_id: str, receipt: str, opening: Optional[dict], steps: list[dict], labs=(),
                answer: Optional[str] = None) -> Live:
        """Open the stored patient again, restore the intake (labs in order, then the matched answer once), replay
        the committed steps and require every one to be reproduced (see _same for what may differ in the last bits)."""
        live, first, _ = self._replay(patient_id, receipt, opening, steps, labs, answer)
        if first:
            log.error("restore mismatch")
            raise ApiError("restore_mismatch")
        return live

    def _replay(self, patient_id: str, receipt: str, opening: Optional[dict], steps: list[dict], labs,
                answer) -> tuple[Live, Optional[str], set[str]]:
        """-> the rebuilt case, a fixed sentence for the first discrepancy, and every kind that differed."""
        with _LOCK:
            case = library.open_case(patient_id)
            if case.private_receipt().get("patient_fingerprint") != json.loads(receipt).get("patient_fingerprint"):
                log.error("stored patient changed")
                raise ApiError("restore_mismatch")
            new = self._opening(self._readable(patient_id))
            kinds: set[str] = set()
            if new is not None and opening is not None:
                kinds = {"samples"} if new["series"] != opening["series"] else set()
                kinds |= {"result"} if _differs(opening, new, ("summary", "current", "clock", "digest")) else set()
            elif new != opening:
                kinds = {"result"}
            first = "The state before the first decision differs." if kinds else None
            live = Live(case, 0, None)
            for key in labs:
                try:
                    live, _ = self.request_lab(live, key)
                except ApiError as e:   # the stored result is what is shown, and a lab never touches the trajectory
                    if e.code != "lab_service_unavailable":
                        raise
                    live = replace(live, labs=live.labs + (key,))
            if answer is not None:
                live = self.submit(live, answer)
            for s in steps:
                live, got = self._step(live, s["requested_action"])
                bad = {kind for kind, keys in _REPRODUCED.items()
                       if (any(s[k] != got[k] for k in keys) if kind in _EXACT else _differs(s, got, keys))}
                first = first or (_sentence(s, got, bad) if bad else None)
                kinds |= bad
            return live, first, kinds

    @staticmethod
    def trajectory(patient_id: str, labs, answer: Optional[str], actions: list[str]) -> dict:
        with _LOCK:
            return library.trajectory(patient_id, labs, answer, actions)

    # ---- intake --------------------------------------------------------------------------
    def request_lab(self, live: Live, key: str) -> tuple[Live, dict]:
        """In place on the kept case. -> {available, value, unit, estimated}; the method and note stay behind."""
        with _LOCK:
            try:
                got = live.case.request_lab(key)
            except Exception as e:      # an estimator that will not load is a service fault, not a missing result
                log.error("lab request failed: %s", getattr(e, "code", type(e).__name__))
                raise ApiError("lab_service_unavailable") from None
        out = {"available": bool(got["available"]), "value": present.num(got["value"]), "unit": got["unit"],
               "estimated": bool(got["estimated"])}
        if out["available"] and out["value"] is None:
            log.error("lab value unusable")
            raise ApiError("lab_service_unavailable")
        return replace(live, labs=live.labs + (key,)), out

    @staticmethod
    def matches(live: Live, answer: str) -> bool:
        return _ANSWER.get(live.case._class) == answer

    def submit(self, live: Live, answer: str) -> Live:
        """The single native submission, in place on the kept case. Only for a matching answer."""
        with _LOCK:
            if live.answer is not None or not self.matches(live, answer):
                log.error("diagnosis cannot be recorded")
                raise ApiError("internal")
            got = live.case.submit_diagnosis(answer)
            if got["advances_time"]:
                log.error("a diagnosis must not move time")
                raise ApiError("internal")
        return replace(live, answer=answer)

    # ---- transitions ---------------------------------------------------------------------
    def run(self, live: Live, choose: Callable[[int], str], blocks: int) -> tuple[Live, list[dict]]:
        """Fork `live`, take up to `blocks` decisions (choose(i) -> action name), stop at a terminal state."""
        with _LOCK:
            live, out = self._fork(live), []
            for i in range(blocks):
                live, step = self._step(live, choose(i))
                out.append(step)
                if live.terminal:
                    break
            return live, out

    @staticmethod
    def _fork(live: Live) -> Live:
        REFUSALS = library.refusals()
        try:
            return replace(live, case=live.case.fork())
        except REFUSALS:
            raise ApiError("episode_truncated" if live.terminal == "truncated_numerical" else "episode_over") from None

    @staticmethod
    def _step(live: Live, action: str) -> tuple[Live, dict]:
        """Advances the native case in place; only ever called on a private fork or a fresh rebuild."""
        REFUSALS = library.refusals()
        try:
            obs, st = live.case.advance(action)
        except REFUSALS as e:
            log.warning("advance refused: %s", e.code)
            raise ApiError(_REFUSED.get(e.code, "internal")) from None
        ex = live.case.export_trajectory()
        n = live.done + 1
        series = [present.num(g) for g in ex["observed_cgm_mg_dl"][SAMPLES * (n - 1):SAMPLES * n]]
        if st.truncated:        # the observation still shows the block before; keep what was really simulated
            series += [None] * (SAMPLES - len(series))
            summary = _summary(series)
        else:
            summary = present.summary(obs["last_block_summary"]).model_dump()
            if len(series) != SAMPLES or series != [present.num(g) for g in obs["cgm_block_series"]]:
                log.error("block and export differ")
                raise ApiError("internal")
        if st.turn != n or ex["actions"][-1] != action or st.requested_action != action:
            log.error("action log differs")
            raise ApiError("internal")
        step = _plain({"turn": n, "requested_action": action, "record": st.action_record, "applied_status": st.applied_status,
                       "cap_hit": st.cap_hit, "series": series, "summary": summary, "clock": obs["clock"],
                       "current": present.current(obs).model_dump(), "terminal": st.terminal_reason,
                       "digest": ex["trajectory_sha"], "made_on": _platform(live.case)})
        return replace(live, done=n, terminal=st.terminal_reason), step

    @staticmethod
    def script(strategy: str, receipt: str, start: int) -> Callable[[int], str]:
        """`start` = decisions taken before the first scripted block."""
        if strategy in _CONSTANT:
            return lambda i: _CONSTANT[strategy]
        if strategy == "mixed":
            return lambda i: _MIXED[i % 4]
        import numpy as np
        rng = np.random.default_rng([int(json.loads(receipt)["env_run_seed"]), start])
        names, drawn = list(present.ACTIONS), []

        def pick(i: int) -> str:
            while len(drawn) <= i:
                drawn.append(names[int(rng.integers(0, len(names)))])
            return drawn[i]
        return pick

    # ---- proofs --------------------------------------------------------------------------
    def pairing_checks(self, receipt: str, prefix: list[dict], branches: list[Live], horizon: int) -> list[Check]:
        """Native evidence that every branch is the same patient at the same boundary. Results only."""
        with _LOCK:
            want, n = json.loads(receipt), len(prefix)
            got = [b.case.private_receipt() for b in branches]
            ex = [b.case.export_trajectory() for b in branches]
            same = lambda *keys: all(r.get(k) == want.get(k) for r in got for k in keys)
            # computed values: the branches are compared with each other, so a case saved elsewhere still pairs
            alike = lambda key: all(r.get(key) == got[0].get(key) for r in got)
            samples = [g for s in prefix for g in s["series"]]
            meals = [e["meal_g"][SAMPLES * n:SAMPLES * (n + horizon)] for e in ex]
            shared = min(map(len, meals))       # a truncated branch ends early
            found = {
                "same_patient": ("Same patient identity", same("patient_fingerprint") and alike("effective_parameter_digest")),
                "same_engine": ("Same engine and random streams", same("engine", "stream_keying", "seeds", "env_run_seed")),
                "same_start": ("Same initial state", alike("initial_state_digest")),
                "same_actions": ("Same earlier decisions", all(
                    _plain(e["action_records"][:n]) == [s["record"] for s in prefix] for e in ex)),
                "same_samples": ("Same earlier sensor readings, gaps included", all(
                    [present.num(g) for g in e["observed_cgm_mg_dl"][:SAMPLES * n]] == samples for e in ex)),
                "same_events": ("Same events after the branch point", all(m[:shared] == meals[0][:shared] for m in meals)),
            }
            return [Check(code=k, label=label, ok=ok) for k, (label, ok) in found.items()]

    def verify(self, patient_id: str, receipt: str, opening: Optional[dict], steps: list[dict], labs=(),
               answer: Optional[str] = None) -> dict:
        """Independent replay against what was stored at commit time. -> {state, note, checks, first_discrepancy}"""
        with _LOCK:
            live, first, kinds = self._replay(patient_id, receipt, opening, steps, labs, answer)
            want, got = json.loads(receipt), live.case.private_receipt()
            trajectory = live.case.export_trajectory()["trajectory_sha"]
        digest = steps[-1]["digest"] if steps else opening["digest"]
        same = lambda *keys: all(got.get(k) == want.get(k) for k in keys)
        identity = ["patient_fingerprint", "engine", "seeds", "stream_keying", "scenario_version"]
        if same("platform"):
            identity += ["initial_state_digest", "effective_parameter_digest"]
        checks = [
            Check(code="same_build", label="Same simulator build", ok=same("code_digest")),
            Check(code="patient_and_start", label="Same patient and initial state", ok=same(*identity)),
            Check(code="recorded_result", label="Recorded result reproduced", ok="result" not in kinds),
            Check(code="requests_and_settings", label="Every request and applied setting reproduced",
                  ok="records" not in kinds),
            Check(code="samples", label="Every sensor slot reproduced, gaps included", ok="samples" not in kinds)]
        if not checks[0].ok:
            state = "build_differs"
        else:
            state = "matched" if all(c.ok for c in checks) and first is None else "mismatch"
        note = None
        if state == "matched":
            note = ("Replayed identically" if trajectory == digest
                    else "Replayed with rounding-level differences from another platform")
        sentence = first
        if state != "matched" and sentence is None:
            sentence = next(c.label for c in checks if not c.ok) + ": no."
        return {"state": state, "note": note, "checks": checks, "first_discrepancy": sentence, "digest": digest}


def _summary(series: list) -> dict:
    g = [x for x in series if x is not None]
    if not g:
        return dict(mean=None, min=None, max=None, tir=None, tbr=None, tar=None, n_obs=0, coverage=0.0)
    n = len(g)
    return dict(mean=sum(g) / n, min=min(g), max=max(g), tir=sum(70 <= x <= 180 for x in g) / n,
                tbr=sum(x < 70 for x in g) / n, tar=sum(x > 180 for x in g) / n, n_obs=n, coverage=n / len(series))


def _sentence(stored: dict, got: dict, bad: set[str]) -> str:
    turn = got["turn"]
    if "records" in bad:
        return f"Decision {turn}: the recorded request or applied setting differs."
    if "samples" in bad:
        slot = next((i for i, (a, b) in enumerate(zip(stored["series"], got["series"])) if a != b), 0)
        return f"Decision {turn}: sensor slot {slot + 1} of {SAMPLES} differs."
    return f"Decision {turn}: the recorded result differs."
