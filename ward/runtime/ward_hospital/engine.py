"""The one binding of the hospital to the simulator: the generator-free engine of the `diabetesworld` package.

A person is opened from a stored record (`diabetesworld.case.1` file). Nobody is ever drawn or generated: the generator
is not part of this product. The engine's own mathematics is untouched. The Ward plays on the engine's nine-level dose
ladder (profile D1b), which the `diabetesworld` package leaves out because its own product uses five levels. The two
engine files that define it are carried here in `engine_ext/`: same program and same numbers, without research notes.

Engine entry points used:
  diabetesworld._engine.open_case                     open a stored person (checks file, record and provenance hashes)
  wm.v7.api.Case                                      doctor_report, advance, export_trajectory, private_receipt
  wm.v7.api.Case._env / ._drawn / ._terminal          private log, summary, engine identity (evaluator side only)
  wm.v7.action_audit.n_levels_of                      size of the ladder in force
  wm.candidate_b.unified.experimental_b_v6            the engine's own constructor, asked for dose_range="D1b"
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from diabetesworld import _engine as dw

import wm.candidate_b as _candidate_b
from wm.candidate_b import unified as _unified
from wm.v7 import action_audit as _audit

from ward_common import ACTIONS, N_INTERVALS, ROUNDS

from . import public_view

ENGINE = "v6_nonlinear"
LADDER, LEVELS, START_LEVELS = "D1b", 9, (2, 2)
COMPLETED = "completed_14_days"
EXTENSION = Path(__file__).resolve().parent / "engine_ext"
_LOCK = threading.RLock()

if str(EXTENSION) not in _candidate_b.__path__:
    _candidate_b.__path__.append(str(EXTENSION))          # wm.candidate_b.dose_range, imported by the engine on demand


class EngineError(RuntimeError):
    """The simulator refused, or is not the one this task was made for. Operator-only text."""


def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@functools.lru_cache(maxsize=1)
def fingerprint() -> str:
    """One value for the simulator in this process: every file of the packaged engine and of `engine_ext`, by content.
    A task file names the value it was calibrated with; another engine is refused."""
    rows = sorted((f"{name}/{p.relative_to(root).as_posix()}", hashlib.sha256(p.read_bytes()).hexdigest())
                  for name, root in (("engine", dw.VENDOR), ("extension", EXTENSION)) for p in root.rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts)
    return _digest({"engine": ENGINE, "ladder": LADDER, "files": rows})


@contextlib.contextmanager
def _ward_ladder():
    """The engine offers its nine-level ladder only as an argument of its own constructor, which the public opening call
    does not pass on. For one opening, under a lock, that argument is fixed; `_verify` then checks the result."""
    with _LOCK:
        original = _unified.experimental_b_v6
        _unified.experimental_b_v6 = functools.partial(original, dose_range=LADDER)
        try:
            yield
        finally:
            _unified.experimental_b_v6 = original


@dataclass(frozen=True)
class Applied:
    """What the engine did with one request. ``public`` may be shown; the rest is for the game rules."""
    requested: str
    status: str
    no_op: bool
    public: dict
    terminal: bool
    terminal_reason: Optional[str]


class Case:
    """One person's course: 28 decisions of 12 hours, five actions."""

    def __init__(self, case: Any):
        self._case, self._last = case, None

    @property
    def turn(self) -> int:
        return len(self._case.actions)

    @property
    def terminal(self) -> bool:
        return bool(self._case._terminal)

    @property
    def fingerprint(self) -> str:
        return self._case.private_receipt()["patient_fingerprint"]

    def baseline(self) -> dict:
        return public_view.baseline(self._case.doctor_report())

    def observe(self) -> dict:
        if self.terminal:
            raise EngineError("the course has ended")
        return public_view.turn(self._case.doctor_report()["current"], round_index=self.turn, levels=LEVELS,
                                prior_applied=self._last)

    def advance(self, action: str) -> Applied:
        if action not in ACTIONS:
            raise EngineError("not one of the five action names")
        try:
            _, status = self._case.advance(action)
        except dw.REFUSALS as e:
            raise EngineError(f"{e.code}: {e.reason}") from e
        status = asdict(status)
        self._last = public_view.applied(status, levels=LEVELS)
        return Applied(requested=action, status=status["applied_status"], no_op=self._last["no_op"], public=self._last,
                       terminal=bool(status["is_terminal"]), terminal_reason=status["terminal_reason"])

    # ---- evaluator side --------------------------------------------------------------------------------------------
    def private_digest(self) -> str:
        """Binds a person to the course played so far: true glucose and actions."""
        log = self._case._env.private_log()["S"]
        return _digest([log["G0"], log["G"], [a.name for a in self._case.actions]])

    def seal(self) -> dict:
        """The true course of one finished person. Anything but a clean complete course is refused."""
        env = self._case._env
        export, log, summary = self._case.export_trajectory(), env.private_log(), env.summary()
        G0, G = log["S"].get("G0"), log["S"]["G"]
        if type(G0) is not float or G != export["private_hidden_glucose_mg_dl"]:
            raise EngineError("the private log and the export disagree on the true course")
        if summary["engine_fallback_reason"] or summary["truncated"]:
            raise EngineError("the engine did not complete the course cleanly")
        if (len(export["actions"]), export["terminal_reason"], len(G)) != (ROUNDS, COMPLETED, N_INTERVALS):
            raise EngineError(f"incomplete course: {len(export['actions'])} decisions, {len(G)} intervals")
        return {"fingerprint": self.fingerprint, "actions": list(export["actions"]), "G0": G0, "G": list(G),
                "exogenous_digest": self._exogenous_digest(log), "trajectory_sha": export["trajectory_sha"],
                "terminal_reason": export["terminal_reason"], "start_levels": list(START_LEVELS)}

    def _exogenous_digest(self, log: dict) -> str:
        """Equal for every policy on one task: who the person is and what no action can move (meals, activity, the
        sensitivity path, sensor gaps). Insulin and glucose are excluded."""
        receipt = self._case.private_receipt()
        return _digest({
            "version": "dw.exogenous.v1",
            **{k: receipt.get(k) for k in ("patient_fingerprint", "env_run_seed", "initial_state_digest", "scenario_id",
                                           "scenario_schedule_hash", "scenario_realised")},
            "cho_g": log["E"]["cho_g"], "announced_g": log["E"]["announced_g"], "events": log["E"]["events"],
            "si_mult": log["S"]["si_mult"], "cgm_gap": [x is None for x in log["O"]["cgm"]]})


def _verify(case: Any) -> None:
    """Refuse anything but the declared engine, a stored type 1 person and the nine-level ladder."""
    env, receipt = case._env, case.private_receipt()
    profile = getattr(env, "_dose", None)
    got = {"engine": (case._engine, receipt.get("engine")), "route": case._drawn.route, "class": case._drawn.true_class,
           "fallback": env.engine.fallback_reason or None, "ladder": None if profile is None else profile.name,
           "levels": tuple(int(n) for n in _audit.n_levels_of(env))}
    want = {"engine": (ENGINE, ENGINE), "route": "fresh_t0q", "class": "type_1", "fallback": None, "ladder": LADDER,
            "levels": (LEVELS, LEVELS)}
    if got != want:
        raise EngineError(f"the opened course is not the declared one: {got}")
    shown = case.doctor_report()["current"]
    if (shown["regimen"]["basal_level"], shown["regimen"]["meal_cover_level"]) != START_LEVELS:
        raise EngineError("the first observation does not report the start levels")


def open_case(person: str, patients_dir: "str | os.PathLike") -> Case:
    """The stored person ``person`` at round 0. ``patients_dir`` is a `diabetesworld` case folder."""
    try:
        with _ward_ladder():
            case = dw.open_case(person, engine=ENGINE, cases_dir=patients_dir)
    except dw.REFUSALS as e:
        raise EngineError(f"{e.code}: {e.reason}") from e
    _verify(case)
    return Case(case)
