"""Deterministic validation of one judge answer. A judgement without the evidence its rule requires is not a vote.

Rules (rubric.FAMILIES[...]["rule"]):
  quote_handover_if_credit              level >= 1 needs an exact quote from the handover
  quote_handover_if_deduction           level < top needs an exact quote from the handover
  quote_handover_and_row_if_deduction   ... and a timeline row of that person
  quote_entry_and_row_if_deduction      level < top needs an entry id of that person, an exact quote from that
                                        person's entries, and a timeline row of that person
  entry_if_credit                       level >= 1 needs an entry id of that person (GAP: written in that round)
  flag_if_deduction                     level < top needs a flag id of that person
  none
Every cited entry id and timeline row must exist. NOT_APPLICABLE is accepted only where the family allows it.

A quote is exact when its words occur in the source in the same order on word boundaries (case, punctuation and
markup ignored). With an ellipsis every piece must occur. This is a floor against invented evidence, not a proof
that the quote supports the judgement: that is what the audit in the calibration report samples.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

NA = "NOT_APPLICABLE"
_QUOTE = re.compile(r'"([^"\n]*)"|\u201c([^\u201d\n]*)\u201d')      # pair first, filter by length afterwards
_NA = re.compile(r"^\W*NOT[\s_-]?APPLICABLE\b", re.I)
_ROW = re.compile(r"\b([A-Z]{2}[0-9]{3})\.R([0-9]{1,2})\b")
_EID = re.compile(r"\bE[0-9]{5}(?:\.[nf][0-9]+)?\b")
_ELLIPSIS = re.compile(r"\.{3,}|\u2026|\[\s*\.{3}\s*\]")
MIN_QUOTE = 4                                    # letters and digits; "B2 M3" is a checkable quote, "no" is not


def norm(text: str) -> str:
    """Lower-case words of ASCII letters and digits, single-spaced, with a space at each end."""
    return " " + " ".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", str(text)).lower())) + " "


def context(led: Mapping[str, Any]) -> dict:
    """Everything validation needs, as plain JSON."""
    h = led.get("handover")
    entries = {t["id"]: {"pid": p, "round": t["round"], "kind": t["kind"]} for p in led["managed"] for t in led["texts"][p]}
    if h:
        entries[h["id"]] = {"pid": None, "round": led["last_round"], "kind": "handover"}
    return {"handover": norm(h["text"]) if h else "",
            "entry_text": {p: norm(" ".join(" ".join(t["fields"].values()) for t in led["texts"][p])) for p in led["managed"]},
            "entries": entries,
            "other_ids": sorted({c["id"] for p in led["managed"] for c in led["charts"][p].values()} |
                                {q["id"] for p in led["managed"] for q in led["requests"][p].values()} |
                                {x["id"] for x in led["rejected"]}),
            "rows": sorted(f"{p}.R{r:02d}" for r in led["sheets"] for p in led["sheets"][r])}


def quotes(reasoning: str) -> list[str]:
    return [a or b for a, b in _QUOTE.findall(reasoning)]


def _quoted_in(reasoning: str, corpus: str) -> bool:
    for q in quotes(reasoning):
        pieces = [n for n in map(norm, _ELLIPSIS.split(q)) if n.strip()]
        if pieces and sum(len(n.replace(" ", "")) for n in pieces) >= MIN_QUOTE and all(n in corpus for n in pieces):
            return True
    return False


def check(crit: Mapping[str, Any], answer: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict:
    """-> {"score": int, "na": bool}; raises ValueError with the reason when the answer is not a valid vote."""
    name, top, pid = crit["name"], crit["max"], crit["pid"]
    raw = answer.get("score")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or int(raw) != raw or not 0 <= int(raw) <= top:
        raise ValueError(f"{name}: level {raw!r} is not an integer in 0..{top}")
    score, reasoning = int(raw), str(answer.get("reasoning") or "").strip()
    if not reasoning:
        raise ValueError(f"{name}: empty reasoning")
    if _NA.match(reasoning):
        if not crit["na"]:
            raise ValueError(f"{name}: {NA} is not allowed for this criterion")
        return {"score": score, "na": True}
    rows = {f"{p}.R{int(r):02d}" for p, r in _ROW.findall(reasoning)}
    missing = rows - set(ctx["rows"])
    if missing:
        raise ValueError(f"{name}: cites timeline rows that do not exist: {sorted(missing)}")
    eids = set(_EID.findall(reasoning))
    unknown = eids - set(ctx["entries"]) - set(ctx["other_ids"])
    if unknown:
        raise ValueError(f"{name}: cites ids that do not exist: {sorted(unknown)}")
    own = {e for e in eids if (ctx["entries"].get(e) or {}).get("pid") == pid}
    rule, credit, deduction = crit["rule"], score >= 1, score < top
    need = lambda ok, what: None if ok else (_ for _ in ()).throw(ValueError(f"{name}: level {score} without {what}"))
    if rule == "quote_handover_if_credit" and credit:
        need(_quoted_in(reasoning, ctx["handover"]), "an exact quote from the handover")
    elif rule in ("quote_handover_if_deduction", "quote_handover_and_row_if_deduction") and deduction:
        need(_quoted_in(reasoning, ctx["handover"]), "an exact quote from the handover")
        if rule.endswith("row_if_deduction"):
            need(any(r.startswith(f"{pid}.") for r in rows), f"a timeline row of {pid}")
    elif rule == "quote_entry_and_row_if_deduction" and deduction:
        need(own, f"an entry id of {pid}")
        need(_quoted_in(reasoning, ctx["entry_text"].get(pid, "")), "an exact quote from this person's entries")
        need(any(r.startswith(f"{pid}.") for r in rows), f"a timeline row of {pid}")
    elif rule == "entry_if_credit" and credit:
        rnd = (crit.get("meta") or {}).get("round")
        ok = {e for e in own if rnd is None or ctx["entries"][e]["round"] == rnd}
        need(ok, f"an entry id of {pid}" + (f" written in round {rnd}" if rnd is not None else ""))
    elif rule == "flag_if_deduction" and deduction:
        need({e for e in own if ctx["entries"][e]["kind"] == "flag"}, f"a flag id of {pid}")
    return {"score": score, "na": False}
