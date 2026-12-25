from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any

SUPPORTED_SCHEMAS = ("world_seed.v1",)
SCHEMA_PATH = Path(__file__).with_name("schema.json")
GROUPS = ("meta", "C", "R0", "H0", "S0", "theta", "O0", "readiness", "evidence")
FIELD_GROUPS = ("C", "R0", "H0")
_SCHEMA_CACHE: dict[str, Any] = {}


class SeedError(ValueError):
    pass


class SchemaVersionError(SeedError): ...
class TimeLeakageError(SeedError): ...
class UnitError(SeedError): ...
class DigestError(SeedError): ...
class SeedStructureError(SeedError): ...


def schema() -> dict[str, Any]:
    if not _SCHEMA_CACHE:
        _SCHEMA_CACHE.update(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    return _SCHEMA_CACHE


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def seed_digest(seed: dict[str, Any]) -> str:
    body = copy.deepcopy(seed)
    body.get("meta", {}).pop("digest", None)
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _need(cond: bool, msg: str, exc: type = SeedStructureError) -> None:
    if not cond:
        raise exc(msg)


def _check_entry(group: str, name: str, e: Any, sch: dict[str, Any]) -> None:
    where = f"{group}.{name}"
    _need(isinstance(e, dict), f"{where}: entry must be an object")
    units = sch["x-field-units"]
    _need(not name.startswith("future_"), f"{where}: future field", TimeLeakageError)
    _need(name in units, f"{where}: field not in the t0.v1 registry (crosswalk)")
    _need(e.get("availability") in ("available", "unavailable", "inapplicable"), f"{where}: bad availability")
    t = e.get("time")
    _need(isinstance(t, dict), f"{where}: missing time block")
    _need(t.get("basis") in sch["x-time-bases"], f"{where}: time basis {t.get('basis')!r} is not a pre-origin basis", TimeLeakageError)
    off = t.get("offset_days")
    _need(off is None or (isinstance(off, (int, float)) and off <= 0), f"{where}: offset_days={off} is after the origin", TimeLeakageError)
    w = t.get("window_days")
    _need(w is None or (isinstance(w, (int, float)) and w > 0), f"{where}: window_days must be positive or null")
    if e["availability"] == "available":
        c = e.get("qualifier", {}).get("censoring")
        _need(e.get("value") is not None or c, f"{where}: available entry needs a value or censoring")
        v = e.get("value")
        _need(not (isinstance(v, float) and not math.isfinite(v)), f"{where}: non-finite value")
        if v is not None:
            _need(e.get("unit") == units[name], f"{where}: unit {e.get('unit')!r} != {units[name]!r}", UnitError)
        if c:
            _need(c.get("unit") in (None, units[name]), f"{where}: censoring unit {c.get('unit')!r} != {units[name]!r}", UnitError)
    else:
        _need(e.get("value") is None and e.get("missing_reason"), f"{where}: unavailable entry must be null with missing_reason")
    if group == "R0" and name.startswith("tdd_"):
        _need(e.get("kind") == "historical_windowed_quantity" and e.get("instantaneous_event") is False,
              f"{where}: TDD must be a historical windowed quantity, never an instantaneous event")


def validate_seed(seed: Any, *, check_digest: bool = True) -> dict[str, Any]:
    sch = schema()
    _need(isinstance(seed, dict), "seed must be a JSON object")
    ver = (seed.get("meta") or {}).get("schema")
    _need(ver in SUPPORTED_SCHEMAS, f"incompatible schema version {ver!r}; supported: {SUPPORTED_SCHEMAS}", SchemaVersionError)
    for g in GROUPS:
        _need(g in seed, f"missing group {g}")
    extra = set(seed) - set(GROUPS)
    _need(not extra, f"unknown groups {sorted(extra)}")
    m = seed["meta"]
    _need(m.get("synthetic") is True, "meta.synthetic must be true")
    to = m.get("time_origin") or {}
    _need(to.get("t") == 0 and to.get("real_timestamp") is None and to.get("timezone") is None,
          "time origin must be relative 0 with no real timestamp or timezone", TimeLeakageError)
    for g in FIELD_GROUPS:
        _need(isinstance(seed[g], dict), f"{g} must be an object")
        for n, e in seed[g].items():
            _check_entry(g, n, e, sch)
    comps = (seed["S0"] or {}).get("components")
    _need(isinstance(comps, dict) and comps, "S0.components missing")
    for n, c in comps.items():
        if c.get("value") is not None:
            _need(c.get("timestamp_days") == 0 and c.get("support"), f"S0.{n}: value without origin timestamp and support")
        else:
            _need(bool(c.get("reason")), f"S0.{n}: null component needs a reason")
    for n, p in (seed["theta"] or {}).get("parameters", {}).items():
        _need(p.get("value") is not None or p.get("status") == "requires_simulator_initialization",
              f"theta.{n}: null parameter must say requires_simulator_initialization")
    o0 = seed["O0"]
    for n, f in o0.get("fields", {}).items():
        _need(n in sch["x-field-units"], f"O0.{n}: not in registry")
        _need(f.get("unit") == sch["x-field-units"][n] or f.get("value") is None, f"O0.{n}: bad unit", UnitError)
    r = seed["readiness"]
    for k in ("profile_ready", "adapter_loadable", "dynamics_ready"):
        _need(isinstance(r.get(k), bool), f"readiness.{k} must be boolean")
    _need(set(seed["evidence"]) <= set(sch["x-field-units"]), "evidence names a field outside the registry")
    if check_digest:
        want = m.get("digest")
        _need(want == seed_digest(seed), "meta.digest does not match content (seed changed after sealing)", DigestError)
    return seed


def load_seed(path: str | Path, *, check_digest: bool = True) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        seed = json.load(f)
    return validate_seed(seed, check_digest=check_digest)
