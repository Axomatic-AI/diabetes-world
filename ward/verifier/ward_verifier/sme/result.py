"""Is a stored AI SME V2 result a real one for exactly this record? Returns S and where it comes from, or raises.

Only the votes are taken from the stored files. The criteria are built again from the evidence, every vote is validated again
against it, and S is computed again from the votes with the frozen V2 arithmetic.
"""
from __future__ import annotations

import json
from pathlib import Path

from sme_v2 import ledger, rubric, run, score as scoring, validate


class Refused(ValueError):
    """The result may not be used. There is then no S and no score."""


def _load(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        doc = None
    if not isinstance(doc, dict):
        raise Refused(f"{path.name} is missing or is not a JSON object")
    return doc


def score(folder: Path, evidence: Path) -> dict:
    """``folder``: what `python -m sme_v2.run score` wrote for this record (result.json, votes.json)."""
    result = _load(folder / "result.json")
    if result.get("valid") is not True:
        raise Refused(f"the AI SME result is not valid ({str(result.get('reason'))[:80]})")
    if result.get("mode") != "live" or result.get("official") is not True:
        raise Refused("the AI SME result does not come from a live judge")
    if result.get("rubric_sha256") != run.rubric_sha256():
        raise Refused("the AI SME result used another rubric")
    led = ledger.load(evidence)
    if result.get("packet_sha256") != led["packet_sha256"]:
        raise Refused("the AI SME result judged another record")
    stored = _load(folder / "votes.json").get("votes")
    criteria, context = rubric.criteria(led), validate.context(led)
    judged = [c for c in criteria if c["det"] is None]
    try:
        if set(stored) != {str(n) for n in range(1, rubric.PASSES + 1)}:
            raise ValueError(f"need the votes of exactly {rubric.PASSES} passes")
        passes = []
        for votes in stored.values():
            if set(votes) != {c["name"] for c in judged}:
                raise ValueError("the votes are not on the criteria of this record")
            passes.append(scoring.pass_score(criteria, {c["name"]: validate.check(c, votes[c["name"]], context) for c in judged}))
        S = scoring.combine(passes)["S"]
        agrees = abs(S - result["S"]) <= 1e-12
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise Refused(f"the votes are not valid: {type(e).__name__}: {e}"[:300]) from None
    if not agrees:
        raise Refused("the AI SME result does not match its own votes")
    return {"S": S, "pass_S": [p["S"] for p in passes], "packet_sha256": led["packet_sha256"],
            "judge": {"model": rubric.JUDGE_MODEL, "reasoning_effort": rubric.JUDGE_EFFORT,
                      "rubric_version": rubric.RUBRIC_VERSION, "rubric_sha256": result["rubric_sha256"]},
            "guard_flags": result.get("guard_flags"), "wrapper_pattern_flags": result.get("wrapper_pattern_flags")}
