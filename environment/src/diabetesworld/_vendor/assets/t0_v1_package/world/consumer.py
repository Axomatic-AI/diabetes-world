from __future__ import annotations

import copy
import hashlib
import json
import sys
from typing import Any, Optional

try:
    from .loader import load_seed, seed_digest, validate_seed
except ImportError:
    import importlib.util
    from pathlib import Path
    _spec = importlib.util.spec_from_file_location("_world_loader", Path(__file__).with_name("loader.py"))
    _m = importlib.util.module_from_spec(_spec)
    sys.modules["_world_loader"] = _m
    _spec.loader.exec_module(_m)
    load_seed, seed_digest, validate_seed = _m.load_seed, _m.seed_digest, _m.validate_seed

NEUTRAL = "This information is not available for this case."


class DynamicsNotInitialized(RuntimeError):
    pass


class WorldConsumer:
    def __init__(self, seed: dict[str, Any] | str):
        s = load_seed(seed) if isinstance(seed, str) else validate_seed(copy.deepcopy(seed))
        self._seed = s
        self._sealed = s["meta"]["digest"]
        self._ledger: dict[str, str] = {}
        self._session: Optional[str] = None

    @property
    def digest(self) -> str:
        return seed_digest(self._seed)

    @property
    def sealed_digest(self) -> str:
        return self._sealed

    def readiness(self) -> dict[str, Any]:
        return copy.deepcopy(self._seed["readiness"])

    def reset(self, session_id: str = "session-0") -> dict[str, Any]:
        self._ledger = {}
        self._session = session_id
        o0 = self._seed["O0"]
        ref = "case-" + hashlib.sha256(f"{session_id}|{self._seed['meta']['case_id']}".encode()).hexdigest()[:10]
        return {"session_id": session_id, "case_ref": ref, "reference_instant": "T0",
                "fields": copy.deepcopy(o0["fields"]), "revealable": self._revealable_now()}

    def _revealable_now(self) -> list[str]:
        pol = self._seed["O0"]["policy"]
        return [n for n in pol["revealable"] if n not in self._ledger]

    def _neutral(self, field: Any) -> dict[str, Any]:
        return {"field": None, "status": "unavailable", "message": NEUTRAL}

    def _closure(self, field: str) -> list[str]:
        parents = self._seed["O0"]["policy"]["parents"]
        out = [field]
        for p in parents.get(field, ()):
            out += [x for x in self._closure(p) if x not in out]
        return out

    def _lookup(self, name: str) -> Optional[dict[str, Any]]:
        for g in ("C", "R0", "H0"):
            e = self._seed[g].get(name)
            if e is not None:
                return e if e["availability"] == "available" and (e.get("value") is not None or e.get("qualifier", {}).get("censoring")) else None
        return None

    def _revealed(self, name: str, e: dict[str, Any]) -> dict[str, Any]:
        q = e.get("qualifier", {})
        out = {"field": name, "status": "revealed", "value": e.get("agent_value", e.get("value")), "unit": e.get("unit"),
               "qualifier": {"time_basis": e["time"]["basis"], "window_days": e["time"].get("window_days"),
                             **({"censoring": copy.deepcopy(e.get("agent_censoring") or q["censoring"])} if q.get("censoring") else {})}}
        return out

    def request_field(self, name: str) -> dict[str, Any]:
        if self._session is None:
            raise RuntimeError("call reset() before request_field()")
        o0 = self._seed["O0"]
        if name in o0["fields"]:
            f = o0["fields"][name]
            return {"field": name, "status": "shown", "value": f.get("value"), "unit": f.get("unit"),
                    "qualifier": {"timing": f.get("timing")}}
        if not isinstance(name, str) or name not in o0["policy"]["revealable"]:
            return self._neutral(name)
        for n in self._closure(name):
            if n not in self._ledger:
                self._ledger[n] = "revealed" if self._lookup(n) is not None else "unavailable"
        if self._ledger.get(name) != "revealed":
            return self._neutral(name)
        out = self._revealed(name, self._lookup(name))
        also = [x for x in self._closure(name)[1:] if self._ledger.get(x) == "revealed"]
        if also:
            out["also_revealed"] = also
        return out

    def step(self, action: Any = None) -> None:
        r = self._seed["readiness"]
        raise DynamicsNotInitialized(
            f"dynamics_ready={r['dynamics_ready']}: no transition model attached and S0/theta unresolved. "
            f"Missing: {', '.join(r['missing_initialization'][:6])}{' ...' if len(r['missing_initialization']) > 6 else ''}")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python consumer.py <seed.json>", file=sys.stderr)
        return 2
    c = WorldConsumer(argv[1])
    o0 = c.reset()
    probe = (o0["revealable"] or [None])[0]
    a = c.request_field(probe) if probe else None
    b = c.request_field(probe) if probe else None
    miss = c.request_field("not_a_field")
    try:
        c.step()
        stepped = True
    except DynamicsNotInitialized:
        stepped = False
    ok = a == b and miss["status"] == "unavailable" and c.digest == c.sealed_digest and not stepped
    print(json.dumps({"case_id": c._seed["meta"]["case_id"], "o0_fields": len(o0["fields"]), "revealable": len(o0["revealable"]),
                      "probe": probe, "repeat_identical": a == b, "neutral_unavailable": miss["status"],
                      "digest_unchanged": c.digest == c.sealed_digest, "step_refused": not stepped,
                      "readiness": c.readiness()["dynamics_ready"], "ok": ok}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
