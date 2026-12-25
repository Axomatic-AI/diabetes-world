"""Verified per-person ledger for AI SME V2.

Built from the blind V1 packet (dward.packet.1: an allow-list of what crossed the public interface) plus the CGM
series of the charts the agent opened, reduced to hourly ranges. Nothing here reads intake records, labels, true
glucose, D, M, J, trial or instance ids, or anything naming the actor. Agent text arrives already redacted by the V1
packet (model and vendor names become ``[redacted]``).

Round of a note or flag: the ward stamps an entry with its round counter, which has already moved on when the agent
writes after sending its requests and before looking at the next sheet. Such an entry is about the sheet the agent
last saw. The ledger therefore files every note and flag under the round of the last sheet displayed before it was
written (``round``) and keeps the ward's stamp as ``stamped_round``.

Some agents document a round only after loading the next sheet and begin each note with the round it is about
("R19: ..."). Where a record does this as a habit (at least LATE_MIN entries begin with a round label and at least
LATE_SHARE of them name the round before the sheet last seen), such an entry is filed under the round it names
(``late`` is set).
A single note that merely opens by recalling the previous round is left where it is.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from dward_verifier.sme import packet as v1

FIELDS = v1.ROW_FIELDS
TEXT_FIELDS = ("text", "concern", "uncertainty", "follow_up")
_SELF_LABEL = re.compile(r"^\W*(?:R|Round\s*|Rd\s*)(\d{1,2})\b\s*[:.,)\-]", re.I)
#: observed shares: 1.00 and 0.94 in the two records with the habit, at most 0.02 in the other 27
LATE_SHARE = 0.8
LATE_MIN = 10                                        # a habit, not one note that opens by recalling the last round


def _hourly(events: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], list]:
    """(event id, person) -> twelve [min, max] pairs (None for an hour with no reading) of the displayed block."""
    out: dict[tuple[str, str], list] = {}
    for ev in events:
        res = ((ev.get("public") or {}).get("response") or {})
        data = res.get("data") if isinstance(res, Mapping) else None
        charts = data.get("charts") if isinstance(data, Mapping) else None
        if not isinstance(charts, Mapping):
            continue
        for pid, view in charts.items():
            inner = view.get("chart") if isinstance(view, Mapping) and isinstance(view.get("chart"), Mapping) else view
            series = inner.get("cgm_block_series") if isinstance(inner, Mapping) else None
            if not isinstance(series, list) or not series:
                continue
            step = max(1, len(series) // 12)
            hours = []
            for i in range(0, len(series), step):
                seen = [v for v in series[i:i + step] if isinstance(v, (int, float))]
                hours.append([round(min(seen)), round(max(seen))] if seen else None)
            out[(ev.get("eid"), str(pid))] = hours
    return out


def build(entries: Sequence[Mapping[str, Any]], hourly: Mapping[tuple[str, str], list] | None = None) -> dict:
    """Restructure packet entries by person. Only managed persons are kept."""
    hourly = hourly or {}
    context = entries[0]
    managed = list(context.get("managed") or [])
    known = set(managed)
    led: dict[str, Any] = {
        "capacities": context.get("capacities"), "rounds": context.get("rounds"),
        "rounds_played": context.get("rounds_played"), "terminal_cause": context.get("terminal_cause"),
        "managed": managed, "sheets": {}, "charts": {p: {} for p in managed}, "background": {},
        "requests": {p: {} for p in managed}, "maintained": {p: [] for p in managed},
        "texts": {p: [] for p in managed}, "handover": None, "rejected": [],
    }
    seen = None                                       # round of the last sheet displayed so far
    for e in entries[1:]:
        sec, rnd = e.get("section"), e.get("round")
        if sec == "ward_sheet" and e.get("rows"):
            led["sheets"][rnd] = {p: dict(zip(e["columns"], row)) for p, row in e["rows"].items() if p in known}
            seen = rnd
        elif sec == "chart" and e.get("patient") in known:
            chart = e.get("chart") if isinstance(e.get("chart"), Mapping) else {}
            pid = e["patient"]
            if "background" in chart and pid not in led["background"]:
                led["background"][pid] = chart["background"]
            led["charts"][pid][rnd] = {"id": e["id"], "hourly": hourly.get((e["id"], pid)),
                                       "two_hour": chart.get("last_12h_2h_means"),
                                       "blocked": chart.get("requests_that_would_not_move") or [],
                                       "settings": chart.get("settings") or {}}
        elif sec == "requests":
            for pid, r in e["requests"].items():
                if pid in known:
                    led["requests"][pid][rnd] = {"id": e["id"], "requested": r["requested"], "status": r["status"],
                                                 "setting": r.get("setting") or {}}
            for pid in e.get("unchanged") or []:
                if pid in known:
                    led["maintained"][pid].append(rnd)
        elif sec in ("note", "flag") and e.get("patient") in known:
            kind = "flag" if sec == "flag" else e.get("note_kind", "note")
            fields = {k: v1.unwrap(e[k]) for k in TEXT_FIELDS if k in e}
            led["texts"][e["patient"]].append({"id": e["id"], "round": rnd if seen is None else seen,
                                               "stamped_round": rnd, "kind": kind, "fields": fields})
        elif sec == "handover":
            led["handover"] = {"id": e["id"], "text": v1.unwrap(e["text"])}
        elif sec == "rejected_request":
            led["rejected"].append({"id": e["id"], "round": rnd, "code": e.get("code")})
    named = [(t, int(m.group(1))) for p in managed for t in led["texts"][p]
             if (m := _SELF_LABEL.match(" ".join(t["fields"].values())))]
    behind = [(t, k) for t, k in named if k == t["round"] - 1]
    if len(named) >= LATE_MIN and len(behind) / len(named) >= LATE_SHARE:
        for t, k in behind:
            t["round"], t["late"] = k, True
    if not led["sheets"]:
        raise v1.checks.SmeInfrastructureError("evidence: no ward sheet with rows")
    led["last_round"] = max(led["sheets"])
    return led


def load(evidence_dir: str | Path) -> dict:
    events, sealed = v1.load_evidence(evidence_dir)
    packet = v1.build_packet(events, sealed)
    led = build(packet["entries"], _hourly(events))
    led["packet_sha256"] = packet["packet_sha256"]
    return led


def final_settings(led: Mapping[str, Any], pid: str) -> tuple[Any, Any]:
    """(basal level, meal-cover level) after the last round's requests."""
    last = led["last_round"]
    row = led["sheets"][last].get(pid) or {}
    req = led["requests"][pid].get(last)
    if req and req["status"] == "APPLIED" and req["setting"]:
        return req["setting"].get("basal_level"), req["setting"].get("meal_cover_level")
    return row.get("basal_level"), row.get("meal_cover_level")
