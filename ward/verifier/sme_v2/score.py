"""Exact arithmetic of AI SME V2. No vote is ever invented: a missing vote is an error, not a zero."""
from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from typing import Any, Mapping, Sequence

from . import rubric


def pass_score(crits: Sequence[Mapping[str, Any]], verdicts: Mapping[str, Mapping[str, Any]]) -> dict:
    """One pass. verdicts: criterion name -> {"score", "na"} for every criterion that has no deterministic level."""
    by_family: dict[str, list[Fraction]] = defaultdict(list)
    counts = {"deterministic": 0, "judged": 0, "not_applicable": 0}
    for c in crits:
        if c["det"] is not None:
            level = c["det"]
            counts["deterministic"] += 1
        else:
            if c["name"] not in verdicts:
                raise KeyError(f"no vote for {c['name']}")
            v = verdicts[c["name"]]
            if v.get("na"):
                counts["not_applicable"] += 1
                continue
            level = int(v["score"])
            counts["judged"] += 1
        if not 0 <= level <= c["max"]:
            raise ValueError(f"{c['name']}: level {level} outside 0..{c['max']}")
        by_family[c["family"]].append(Fraction(level, c["max"]))
    families = {f: sum(v, Fraction(0)) / len(v) for f, v in by_family.items()}
    dims: dict[str, Fraction | None] = {}
    for d, (_, fams) in rubric.DIMENSIONS.items():
        live = {f: Fraction(str(w)) for f, w in fams.items() if f in families}
        dims[d] = sum(w * families[f] for f, w in live.items()) / sum(live.values()) if live else None
    shares = {d: Fraction(rubric.DIMENSIONS[d][0]) for d, v in dims.items() if v is not None}
    if not shares:
        raise ValueError("no applicable criterion")
    S = sum(shares[d] * dims[d] for d in shares) / sum(shares.values())
    return {"S": float(S), "dimensions": {d: (None if v is None else float(v)) for d, v in dims.items()},
            "families": {f: float(v) for f, v in sorted(families.items())},
            "family_n": {f: len(v) for f, v in sorted(by_family.items())}, "counts": counts}


def combine(passes: Sequence[Mapping[str, Any]]) -> dict:
    """S = arithmetic mean of the pass scores; dimensions and families likewise (over the passes where they exist)."""
    if len(passes) != rubric.PASSES:
        raise ValueError(f"need exactly {rubric.PASSES} passes, got {len(passes)}")
    mean = lambda xs: float(sum(Fraction(str(x)) for x in xs) / len(xs)) if xs else None
    dims = {d: mean([p["dimensions"][d] for p in passes if p["dimensions"][d] is not None]) for d in rubric.DIMENSIONS}
    fams = sorted({f for p in passes for f in p["families"]})
    return {"S": mean([p["S"] for p in passes]), "pass_S": [p["S"] for p in passes], "dimensions": dims,
            "families": {f: mean([p["families"][f] for p in passes if f in p["families"]]) for f in fams}}


def final_score(D: float, M: float, S: float) -> float:
    """Final score out of 100 = 20 D + 50 M + 30 S."""
    return float(20 * Fraction(str(D)) + 50 * Fraction(str(M)) + 30 * Fraction(str(S)))
