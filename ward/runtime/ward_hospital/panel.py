"""The ward's people move together: one action map, one clock, all or nothing.

If a person's simulation fails inside a round, nobody has played it: everyone who already moved is rebuilt from the
committed actions (the engine is deterministic) and checked against the digest taken at the last committed round.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from ward_common import HOLD, sha256_of


class PanelBroken(RuntimeError):
    """The ward could not be returned to its last committed round. Operator-only text."""


class PanelStepFailed(RuntimeError):
    """The round was not played; everybody is back at the last committed round."""


class Panel:
    """``open_person(id)`` gives that person a fresh course at round 0."""

    def __init__(self, ids: "list[str]", open_person: Callable[[str], Any]):
        self._open = open_person
        self.cases = {k: open_person(k) for k in ids}
        self.actions: dict[str, list[str]] = {k: [] for k in ids}
        self.round = 0
        self._digests = {k: c.private_digest() for k, c in self.cases.items()}

    @property
    def digests(self) -> dict[str, str]:
        return dict(self._digests)

    def state_ref(self) -> str:
        return sha256_of([self.round, self._digests])

    def advance(self, requests: Mapping[str, str]) -> dict[str, Any]:
        """One round for everybody; a person not named holds. Returns id -> engine ``Applied``."""
        unknown = set(requests) - set(self.cases)
        if unknown:
            raise KeyError(f"not in this ward: {sorted(unknown)}")
        done: dict[str, Any] = {}
        try:
            for k, case in self.cases.items():
                done[k] = case.advance(requests.get(k, HOLD))
            if len({a.terminal for a in done.values()}) != 1 or any(c.turn != self.round + 1 for c in self.cases.values()):
                raise RuntimeError("people left the shared clock")
            fresh = {k: c.private_digest() for k, c in self.cases.items()}
        except Exception as e:
            self._restore()
            raise PanelStepFailed(f"{type(e).__name__}: {e}") from e
        for k in self.cases:
            self.actions[k].append(requests.get(k, HOLD))
        self.round, self._digests = self.round + 1, fresh
        return done

    def _restore(self) -> None:
        for k, case in self.cases.items():
            if case.turn == self.round and case.private_digest() == self._digests[k]:
                continue
            self.cases[k] = self._rebuild(k)

    def _rebuild(self, k: str) -> Any:
        try:
            case = self._open(k)
            for action in self.actions[k]:
                case.advance(action)
        except Exception as e:
            raise PanelBroken(f"{type(e).__name__}: {e}") from e
        if case.private_digest() != self._digests[k]:
            raise PanelBroken("a rebuilt course differs from the committed one")
        return case

    def seal(self) -> dict[str, dict]:
        """The true course of every person, each checked against the person and the actions it was played under."""
        out = {}
        for k, case in self.cases.items():
            s = case.seal()
            if s["actions"] != self.actions[k] or sha256_of([s["G0"], s["G"], s["actions"]]) != self._digests[k]:
                raise PanelBroken("a sealed course is not the one that was played")
            out[k] = s
        return out
