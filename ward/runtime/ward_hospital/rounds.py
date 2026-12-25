"""The rules of the 28 ward rounds: triage, then treatment, then one shared 12-hour step for all 20 people.

Two accepted requests per round: ``review`` (which charts) and ``treat`` (one action map). An empty ``review`` plays the
round at once and everybody holds. ``revision`` counts accepted requests, not rounds. Requests arrive validated.
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any, Mapping, Optional

from ward_common import ACTIONS, HOLD, ROUNDS

from .panel import Panel, PanelBroken

TRIAGE, TREATMENT = "triage", "treatment"


def _percent(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(100.0 * x, 1)


def _one(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 1)


def triage_row(turn: Mapping[str, Any], log: Mapping[str, Any]) -> dict:
    """One line of the triage sheet: the last 12 hours plus the agent's own reviews and requests."""
    chart = turn["chart"]
    s = chart["last_block_summary"]
    before = turn["visible_history"][-1] if turn["visible_history"] else None
    return {
        "mean": _one(s["mean"]), "min": _one(s["min"]), "max": _one(s["max"]), "in_range_pct": _percent(s["tir"]),
        "below_70_pct": _percent(s["tbr"]), "above_180_pct": _percent(s["tar"]),
        "readings_pct": _percent(s["coverage_frac"]), "latest": chart["cgm_last"], "trend": chart["trend"]["label"],
        "in_range_pct_before": None if before is None else _percent(before["tir"]), **log,
        "basal_level": chart["regimen"]["basal_level"], "meal_cover_level": chart["regimen"]["meal_cover_level"]}


def screen_order(ids, order_ref: str, round_index: int) -> list[str]:
    """Row order of one round: fixed by the task, the round and the id, and by nothing about the person."""
    return sorted(ids, key=lambda k: hashlib.sha256(f"f03.order|{order_ref}|{round_index}|{k}".encode()).digest())


class Rounds:
    def __init__(self, panel: Panel, order_ref: str):
        self.panel, self.order_ref = panel, order_ref
        self.revision, self.step = 0, TRIAGE
        self.reviewed: tuple[str, ...] = ()
        self.logs = {k: {"last_review_round": None, "last_request_round": None, "last_request": None,
                         "last_request_moved": None} for k in panel.cases}
        self.history: list[dict] = []                      # one record per played round
        self.broken = False
        self._baselines = {k: c.baseline() for k, c in panel.cases.items()}
        self._read()

    @property
    def over(self) -> bool:
        return self.panel.round >= ROUNDS

    def _read(self) -> None:
        self._turns = {} if self.over else {k: c.observe() for k, c in self.panel.cases.items()}

    # ---- what the agent sees -----------------------------------------------------------------------------------------
    def order(self) -> list[str]:
        return (screen_order(self.panel.cases, self.order_ref, self.panel.round) if self.step == TRIAGE
                else list(self.reviewed))

    def summary(self) -> dict:
        return {k: triage_row(self._turns[k], self.logs[k]) for k in self.order()}

    def charts(self) -> dict:
        """The full chart of every person opened this round, in the order asked for."""
        return {k: {"chart": t["chart"], "history": t["visible_history"], "legal_actions": list(ACTIONS),
                    "prior_applied": t["prior_applied"], "baseline": self._baselines[k]}
                for k, t in ((k, self._turns[k]) for k in self.reviewed)}

    # ---- the two requests --------------------------------------------------------------------------------------------
    def review(self, ids: "list[str]") -> "dict | None":
        """Open charts. Returns None, or the applied map ({}) when nobody was named and the round was played."""
        if not ids:
            applied = self._play({})
        else:
            for k in ids:
                self.logs[k]["last_review_round"] = self.panel.round + 1
            self.reviewed, self.step, applied = tuple(ids), TREATMENT, None
        self.revision += 1
        return applied

    def treat(self, actions: Mapping[str, str]) -> dict:
        applied = self._play(dict(actions))
        self.revision += 1
        return applied

    def _play(self, actions: dict[str, str]) -> dict:
        """``PanelStepFailed``: nothing moved, the same request may be sent again. ``PanelBroken``: the end."""
        try:
            done = self.panel.advance(actions)
        except PanelBroken:
            self.broken = True
            raise
        played, applied = self.panel.round, {}             # 1-based number of the round just played
        for k in self.reviewed:
            a = done[k]
            applied[k] = {"requested": actions.get(k), "applied_status": a.status, "effective": not a.no_op,
                          "limit_reason": "clipped_at_limit" if a.no_op and a.requested != HOLD else None,
                          "setting": a.public["applied_setting"]}
            if a.requested != HOLD:
                self.logs[k].update(last_request_round=played, last_request=a.requested, last_request_moved=not a.no_op)
        changes = {k: a for k, a in actions.items() if a != HOLD}
        self.history.append({"round": played, "reviewed": list(self.reviewed), "changes": changes,
                             "moved": sorted(k for k in changes if not done[k].no_op)})
        self.reviewed, self.step = (), TRIAGE
        self._read()
        return applied

    # ---- restart -----------------------------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        return copy.deepcopy({"revision": self.revision, "step": self.step, "reviewed": list(self.reviewed),
                              "logs": self.logs, "history": self.history, "actions": self.panel.actions,
                              "round": self.panel.round, "state_ref": self.panel.state_ref()})

    @classmethod
    def restore(cls, panel: Panel, order_ref: str, snap: Mapping[str, Any]) -> "Rounds":
        """Replay the committed actions on a fresh panel and refuse anything that is not the same state."""
        for i in range(snap["round"]):
            panel.advance({k: a[i] for k, a in snap["actions"].items()})
        if panel.state_ref() != snap["state_ref"]:
            raise PanelBroken("the rebuilt ward differs from the snapshot")
        out, snap = cls(panel, order_ref), copy.deepcopy(dict(snap))
        out.revision, out.step, out.reviewed = snap["revision"], snap["step"], tuple(snap["reviewed"])
        out.logs, out.history = snap["logs"], snap["history"]
        return out
