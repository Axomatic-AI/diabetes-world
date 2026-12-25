from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

import numpy as np

from wm import paths
from .query import TesterQuery, validate_query

SOURCE_VERSION = "wm.v7.source.v1"
ROUTES = ("pool", "fresh_t0q")
ACCEPTED_STATUS = ("ELIGIBLE", "ELIGIBLE_LIMITED")
CLASS_OF = {"type_1": "type_1", "type_2_proxy": "type_2", "prediabetes": "prediabetes",
            "screen_negative": "no_diabetes"}
MIX = (("type_1", 0.40), ("type_2", 0.30), ("prediabetes", 0.16), ("no_diabetes", 0.14))
LEGACY_NAMES = ("legacy", "world_builder", "fresh_builder", "builder")
LAB_FIELDS = ("hba1c_percent", "c_peptide_nmol_l")
PUBLIC_FIELD_KEYS = ("value", "unit", "timing")
RELEASE_ID = "rel-t0q-20261221T104312Z"
DEFAULT_GEN_SRC = paths.get("DG_V7_GEN_SRC")
DEFAULT_MODELS = paths.get("DG_P0_MODELS_DIR")
DEFAULT_POOL_DIR = Path.home() / "t0q_private" / "t0q-20261221T0933Z" / "cohort"


class SourceError(RuntimeError):
    def __init__(self, code: str, reason: str):
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason

    def __reduce__(self):
        return (self.__class__, (self.code, self.reason))


class ProvenanceError(SourceError):
    pass


def _freeze(x):
    if isinstance(x, Mapping):
        return MappingProxyType({k: _freeze(v) for k, v in x.items()})
    if isinstance(x, (list, tuple)):
        return tuple(_freeze(v) for v in x)
    return x


def thaw(x):
    if isinstance(x, Mapping):
        return {k: thaw(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [thaw(v) for v in x]
    return x


def _canon(x) -> str:
    return json.dumps(thaw(x), sort_keys=True, separators=(",", ":"), default=str)


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def stream(name: str, *parts) -> np.random.Generator:
    h = hashlib.sha256(("|".join([SOURCE_VERSION, name, *map(str, parts)])).encode()).digest()
    return np.random.default_rng(int.from_bytes(h[:16], "big"))


@dataclass(frozen=True)
class DrawnCase:
    fingerprint: str
    route: str
    true_class: str
    envelope: Mapping
    versions: Mapping
    draw_log: tuple
    assessment_only: bool
    slot: int = 0
    world_seed: Mapping = field(default_factory=dict, repr=False, compare=False)
    source_id: str = field(default="", repr=False, compare=False)
    receipt: Mapping = field(default_factory=dict, repr=False, compare=False)

    @property
    def envelope_hash(self) -> str:
        return _sha(_canon(self.envelope))

    def envelope_dict(self) -> dict:
        return thaw(self.envelope)

    def world_seed_dict(self) -> dict:
        return thaw(self.world_seed)


def assert_product_route(case: DrawnCase) -> None:
    v = case.versions
    stamp = v.get("provenance_stamp")
    core = {k: v.get(k) for k in ("route", "t0q_release", "source_kind", "policy_version", "case_digest")}
    if case.route not in ROUTES or v.get("route") != case.route:
        raise ProvenanceError("ROUTE_NOT_PRODUCT", f"route {case.route!r} is not one of {ROUTES}")
    if v.get("legacy_world_builder") is not False:
        raise ProvenanceError("LEGACY_ROUTE", "legacy world-builder provenance is not accepted")
    if stamp != _sha(_canon(core)):
        raise ProvenanceError("STAMP_MISMATCH", "provenance stamp missing or does not match its fields")
    if v.get("t0q_release") != RELEASE_ID:
        raise ProvenanceError("RELEASE_MISMATCH", f"t0q_release {v.get('t0q_release')!r} != {RELEASE_ID}")
    env = case.envelope
    if not env or env.get("requested_class") != case.true_class:
        raise ProvenanceError("LABEL_NOT_CORRECTED", "true_class does not equal envelope.requested_class")


def reject_legacy_route(name: str):
    if any(t in str(name).lower() for t in LEGACY_NAMES):
        raise ProvenanceError("LEGACY_ROUTE", f"{name!r}: the legacy world-builder fresh route is not a product route")


def public_history(case: DrawnCase, *, diagnosis_known: bool = False) -> dict:
    ws = case.world_seed
    o0 = (ws.get("O0") or {}).get("fields") or {}
    withheld = set(case.envelope.get("withheld") or ())
    fields = {}
    for name in sorted(o0):
        f = o0[name]
        if name in withheld or f.get("status") != "shown":
            continue
        fields[name] = {k: f[k] for k in PUBLIC_FIELD_KEYS if k in f}
    out = {"chart": fields,
           "requestable_fields": sorted(((ws.get("O0") or {}).get("policy") or {}).get("revealable") or ())}
    if diagnosis_known:
        out["established_diagnosis"] = "type_1_diabetes"
    return out


def _t0q_mod():
    from wm.t0_adapter import t0q
    return t0q


def _round_sig(x, n=9):
    if isinstance(x, bool) or not isinstance(x, float):
        return x
    return float(f"{x:.{n}g}")


def _imputed(ws, k) -> bool:
    prov = (((ws.get("evidence") or {}).get(k) or {}).get("provenance") or {})
    return str(prov.get("route") or "").startswith("imputer:")


def _stable_values(ws, mask_imputed: bool = False) -> dict:
    out = {}
    for g in ("C", "H0", "R0"):
        for k, f in sorted((ws.get(g) or {}).items()):
            if isinstance(f, Mapping):
                if mask_imputed and k in LAB_FIELDS and _imputed(ws, k):
                    out[f"{g}.{k}"] = ["unavailable", None]
                else:
                    out[f"{g}.{k}"] = [f.get("availability"), _round_sig(f.get("value"))]
    return out


def _identity_envelope_hash(env) -> str:
    e = thaw(env)
    imp = {x.get("field") for x in e.get("estimated") or [] if isinstance(x, dict) and x.get("field") in LAB_FIELDS
           and str(x.get("route") or "").startswith("imputer:")}
    if "use_limits" in e:
        e["use_limits"] = [u for u in e["use_limits"] or [] if not str(u).startswith("optional requested fields missing")]
    for k in ("estimated", "excluded_from_conditioning"):
        if k in e:
            e[k] = [x for x in e[k] or [] if (x.get("field") if isinstance(x, dict) else x) not in imp]
    return _sha(_canon(e))


def _fingerprint(true_class, env_hash, ws, mask_imputed: bool = False) -> str:
    return _sha(_canon({"fp": "v7.fp.v2", "class": true_class, "envelope": env_hash,
                        "values": _stable_values(ws, mask_imputed)}))[:32]


def bind_gate(world_seed: Mapping, envelope: Mapping) -> str | None:
    t = _t0q_mod()
    if envelope.get("requested_class") != "type_1":
        return "NOT_T1D"
    if envelope.get("proxy") or envelope.get("evidence_basis") != "source_supported_subtype":
        return "T1D_PROXY_OR_UNSUPPORTED_EVIDENCE"
    if (envelope.get("legacy") or {}).get("assigned_class") != "type_1" or \
            world_seed.get("readiness", {}).get("population") != "type_1":
        return "CLASS_DISAGREEMENT"
    cens = {c.get("field") for c in envelope.get("censored") or ()}
    if cens & set(t._USED_FIELDS):
        return "CENSORED_USED_FIELD"
    R0, C = world_seed.get("R0", {}), world_seed.get("C", {})
    def val(g, n):
        f = g.get(n)
        return f.get("value") if isinstance(f, Mapping) and f.get("availability") == "available" else None
    mod = val(R0, "delivery_modality")
    if mod not in t.T0Q_POLICY.modalities:
        return "MODALITY_UNSUPPORTED"
    if val(C, "weight_kg") is None or val(C, "age_years") is None:
        return "MISSING_ANCHOR_WEIGHT_OR_AGE"
    if val(R0, "tdd_u") is None and val(R0, "tdd_u_per_kg") is None:
        return "MISSING_ANCHOR_TDD"
    age = val(C, "age_years")
    if not (0 < age < 120) or not (5 < val(C, "weight_kg") < 400):
        return "UNITS_IMPLAUSIBLE"
    return None


def _age(ws) -> float | None:
    f = (ws.get("C") or {}).get("age_years")
    return f.get("value") if isinstance(f, Mapping) and f.get("availability") == "available" else None


def _hba1c_estimator_ok() -> bool:
    from wm.v7 import builder
    return builder.imputer_status()["ok"]


def _lab_status(ws) -> dict:
    out = {}
    for n in LAB_FIELDS:
        f = (ws.get("C") or {}).get(n) or {}
        if f.get("availability") == "available":
            out[n] = "available:" + str((((ws.get("evidence") or {}).get(n) or {}).get("provenance") or {}).get("route") or "sampled")
        else:
            out[n] = "unavailable:" + str(f.get("missing_reason"))
    return out


def models_release() -> dict:
    d = os.environ.get("DG_P0_MODELS_DIR")
    p = Path(d) / "RELEASE.json" if d else None
    if p is None or not p.is_file():
        return {"models_release_id": None, "models_release_manifest_sha256": None}
    raw = p.read_bytes()
    return {"models_release_id": json.loads(raw).get("release_id"),
            "models_release_manifest_sha256": hashlib.sha256(raw).hexdigest()}


def _make_case(route, source_kind, cls, ws, envelope, qual, receipt, source_id, slot, log, extra_versions) -> DrawnCase:
    t = _t0q_mod()
    seed_digest = (ws.get("meta") or {}).get("digest") or _sha(_canon(ws))
    env_hash = _sha(_canon(envelope))
    versions = {"route": route, "source_kind": source_kind, "t0q_release": t.RELEASE_ID,
                "policy_version": (qual or {}).get("policy_version") or t.POLICY_VERSION,
                "case_digest": seed_digest, "legacy_world_builder": False,
                "adapter": (ws.get("meta") or {}).get("adapter"), "source_module": SOURCE_VERSION,
                "labs": _lab_status(ws), **models_release(),
                **extra_versions}
    core = {k: versions.get(k) for k in ("route", "t0q_release", "source_kind", "policy_version", "case_digest")}
    versions["provenance_stamp"] = _sha(_canon(core))
    case = DrawnCase(fingerprint=(_fingerprint(cls, _identity_envelope_hash(envelope), ws, True) if route == "fresh_t0q"
                                 else _fingerprint(cls, env_hash, ws)), route=route, true_class=cls,
                     envelope=_freeze(copy.deepcopy(envelope)), versions=_freeze(versions),
                     draw_log=tuple(_freeze(e) for e in log), assessment_only=cls != "type_1", slot=slot,
                     world_seed=_freeze(copy.deepcopy(ws)), source_id=str(source_id),
                     receipt=_freeze(copy.deepcopy(receipt or {})))
    assert_product_route(case)
    return case


def _class_plan(q: TesterQuery) -> list[str]:
    if q.population != "mixed_assessment":
        return [CLASS_OF[q.population]] * q.patient_count
    rng = stream("class_mix", q.draw_key(), q.seed)
    names, p = zip(*MIX)
    return [str(names[i]) for i in rng.choice(len(names), size=q.patient_count, p=np.array(p))]


_ENGINE = None


def _engine():
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE
    for var in ("DG_P0_MODELS_DIR", "DG_ENRICH_MODELS"):
        try:
            os.environ[var] = str(paths.require_dir(var))
        except FileNotFoundError as e:
            raise SourceError("GENERATOR_UNAVAILABLE", str(e)) from None
    try:
        import diabetesgym.t0q.gen
    except ImportError:
        src = paths.get("DG_V7_GEN_SRC")
        if not (src / "diabetesgym").is_dir():
            raise SourceError("GENERATOR_UNAVAILABLE", f"diabetesgym.t0q.gen is not importable and {src} holds no "
                              "diabetesgym package (set DG_V7_GEN_SRC to the directory that contains it)")
        sys.path.insert(0, str(src))
    os.environ.setdefault("DG_P0_STORE", tempfile.mkdtemp(prefix="v7_t0q_store_"))
    from diabetesgym.p0.engine.core import Engine
    import diabetesgym.t0q.gen as g
    if "t0q" not in Path(g.__file__).parts:
        raise SourceError("GENERATOR_UNAVAILABLE", f"unexpected generator module path {g.__file__}")
    _ENGINE = Engine()
    return _ENGINE


def _draw_fresh(q: TesterQuery) -> list[DrawnCase]:
    eng = _engine()
    from diabetesgym.t0q.gen import draw as t0q_draw
    from diabetesgym.t0v1.world.adapter import to_world_seed
    out = []
    for slot, cls in enumerate(_class_plan(q)):
        gseed = int(stream("t0q_draw", q.draw_key(), q.seed, slot, cls).integers(0, 2 ** 31 - 1))
        tq = {"population": cls, "label_policy": "source_supported" if cls == "type_1" else "allow_proxy"}
        if cls == "type_1" and _hba1c_estimator_ok():
            tq["preferred"] = ["hba1c_percent"]
        if q.age_range:
            tq["constraints"] = {"age_years": {"min": q.age_range[0], "max": q.age_range[1]}}
        r = t0q_draw(tq, gseed, slot, eng=eng)
        if r["outcome"] != "ok":
            raise SourceError("T0Q_DRAW_" + str(r["outcome"]).upper(),
                              f"slot {slot} class {cls}: {r.get('reason_codes')} after {r.get('attempts')} attempts "
                              f"(cap {r.get('attempt_cap')}); the requested condition was not relaxed")
        qual = r["qualification"]
        ws = to_world_seed(eng.store.get_patient(r["case_id"])[0])
        log = [{"step": "t0q_draw", "slot": slot, "class": cls, "t0q_seed": gseed, "attempts": r["attempts"],
                "status": qual["status"], "reason_codes": list(r["reason_codes"]),
                "rejections": dict(r.get("rejections") or {}), "replay_digest": r.get("replay_digest")}]
        if cls == "type_1":
            why = bind_gate(ws, qual["envelope"])
            if why:
                raise SourceError("DRAWN_CASE_NOT_BINDABLE", f"slot {slot}: {why}")
        out.append(_make_case("fresh_t0q", "t0q_gen_fresh", cls, ws, qual["envelope"], qual, r, r["case_id"], slot, log,
                              {"gen_version": r.get("gen_version"), "replay": r.get("replay")}))
    return out


_INDEX_CACHE: dict = {}


def pool_dir() -> Path:
    return Path(os.environ.get("DG_V7_POOL_DIR", DEFAULT_POOL_DIR))


def _shards(d: Path) -> list[str]:
    return sorted(str(p) for p in d.rglob("part-*.parquet") if "QUARANTINE" not in p.name.upper())


def _pool_index(d: Path):
    key = str(d)
    if key not in _INDEX_CACHE:
        import pyarrow.parquet as pq
        sh = _shards(d)
        if not sh:
            raise SourceError("POOL_UNAVAILABLE", f"no cohort shards under {d} (the pool lives on the VM only; "
                              "set DG_V7_POOL_DIR, or pass fixture_dir= for the laptop fixture)")
        t = pq.read_table(sh, columns=["id", "scenario_class", "status", "corrected_digest", "policy_version",
                                       "pool_version"]).to_pylist()
        _INDEX_CACHE[key] = (sh, t)
    return _INDEX_CACHE[key]


def _allowlist():
    p = os.environ.get("DG_V7_POOL_ALLOWLIST")
    return set(Path(p).read_text().split()) if p else None


def _fetch_rows(shards, ids):
    import pyarrow.parquet as pq
    t = pq.read_table(shards, columns=["id", "patient_json", "envelope_json"], filters=[("id", "in", list(ids))])
    return {r["id"]: r for r in t.to_pylist()}


def _draw_pool(q: TesterQuery) -> list[DrawnCase]:
    d = pool_dir()
    shards, idx = _pool_index(d)
    allow = _allowlist()
    from diabetesgym.p0.contracts import PrivatePatient
    from diabetesgym.t0v1.world.adapter import to_world_seed
    plan = _class_plan(q)
    need = {c: plan.count(c) for c in set(plan)}
    chosen: dict[str, list[DrawnCase]] = {}
    for cls, n in need.items():
        cand = [r for r in idx if r["scenario_class"] == cls and r["status"] in ACCEPTED_STATUS
                and (allow is None or r["id"] in allow)]
        cand.sort(key=lambda r: _sha(f"{SOURCE_VERSION}|pool|{q.draw_key()}|{q.seed}|{r['id']}"))
        tally: dict[str, int] = {}
        got: list[DrawnCase] = []
        pos = 0
        while len(got) < n and pos < len(cand):
            batch = cand[pos:pos + 32]
            pos += len(batch)
            rows = _fetch_rows(shards, [r["id"] for r in batch])
            for r in batch:
                row = rows[r["id"]]
                env = json.loads(row["envelope_json"])
                if env.get("requested_class") != cls:
                    tally["LABEL_DISAGREES_WITH_INDEX"] = tally.get("LABEL_DISAGREES_WITH_INDEX", 0) + 1
                    continue
                ws = to_world_seed(PrivatePatient.model_validate_json(row["patient_json"]))
                a = _age(ws)
                if q.age_range and (a is None or not q.age_range[0] <= a <= q.age_range[1]):
                    tally["AGE_OUT_OF_RANGE"] = tally.get("AGE_OUT_OF_RANGE", 0) + 1
                    continue
                if cls == "type_1":
                    why = bind_gate(ws, env)
                    if why:
                        tally[why] = tally.get(why, 0) + 1
                        continue
                log = [{"step": "pool_pick", "class": cls, "rank": pos - len(batch) + batch.index(r),
                        "screened_rejections_so_far": dict(tally)}]
                got.append(_make_case("pool", "t0q_cohort_release2_pool", cls, ws, env, r, {}, r["id"], -1, log,
                                      {"pool_version": r.get("pool_version"), "pool_dir_kind": "vm_cohort"}))
                if len(got) == n:
                    break
        if len(got) < n:
            raise SourceError("POOL_SHORTFALL", f"class {cls}: wanted {n}, found {len(got)} after screening "
                              f"{pos} candidates; rejections {tally}. The requested condition was not relaxed")
        chosen[cls] = got
    nxt = {c: 0 for c in chosen}
    out = []
    for slot, cls in enumerate(plan):
        c = chosen[cls][nxt[cls]]
        nxt[cls] += 1
        out.append(_replace_slot(c, slot))
    return out


def _replace_slot(c: DrawnCase, slot: int) -> DrawnCase:
    from dataclasses import replace
    return replace(c, slot=slot)


def _draw_fixture(q: TesterQuery, fixture_dir: Path) -> list[DrawnCase]:
    fx = []
    for sp in sorted(Path(fixture_dir).glob("*.seed.json")):
        dp = sp.with_name(sp.name.replace(".seed.", ".draw."))
        if dp.exists():
            fx.append((sp, dp))
    if not fx:
        raise SourceError("FIXTURE_EMPTY", f"no *.seed.json/*.draw.json pairs in {fixture_dir}")
    plan = _class_plan(q)
    by_cls: dict[str, list] = {}
    for sp, dp in fx:
        seed = json.loads(sp.read_text(encoding="utf-8"))
        draw = json.loads(dp.read_text(encoding="utf-8"))
        qual = draw["qualification"]
        by_cls.setdefault(qual["envelope"]["requested_class"], []).append((seed, draw, qual))
    out, used = [], {}
    for slot, cls in enumerate(plan):
        cand = []
        for seed, draw, qual in by_cls.get(cls, []):
            a = _age(seed)
            if q.age_range and (a is None or not q.age_range[0] <= a <= q.age_range[1]):
                continue
            if qual["status"] not in ACCEPTED_STATUS:
                continue
            if cls == "type_1" and bind_gate(seed, qual["envelope"]):
                continue
            cand.append((seed, draw, qual))
        cand.sort(key=lambda t: _sha(f"{SOURCE_VERSION}|fixture|{q.draw_key()}|{q.seed}|{t[1]['case_id']}"))
        k = used.get(cls, 0)
        if k >= len(cand):
            raise SourceError("FIXTURE_SHORTFALL", f"fixture has {len(cand)} usable {cls} cases for the request")
        used[cls] = k + 1
        seed, draw, qual = cand[k]
        log = [{"step": "fixture_pick", "class": cls, "NOTE": "portable synthetic fixture, NOT the live T0Q pool"}]
        out.append(_make_case("fresh_t0q" if q.source == "fresh" else "pool", "portable_fixture_NOT_LIVE", cls, seed,
                              qual["envelope"], qual, draw, draw["case_id"], slot, log, {"fixture": True}))
    return out


def draw(query, *, fixture_dir: str | Path | None = None) -> list[DrawnCase]:
    q = query if isinstance(query, TesterQuery) else validate_query(query)
    if fixture_dir is not None:
        cases = _draw_fixture(q, Path(fixture_dir))
    elif q.source == "pool":
        cases = _draw_pool(q)
    elif q.source == "fresh":
        cases = _draw_fresh(q)
    else:
        reject_legacy_route(q.source)
        raise SourceError("UNSUPPORTED_SOURCE", q.source)
    fps = [c.fingerprint for c in cases]
    if len(set(fps)) != len(fps):
        raise SourceError("DUPLICATE_PATIENT", "the draw produced the same patient twice; refused, not deduplicated silently")
    for c in cases:
        assert_product_route(c)
    return cases


def export_fixture(out_dir: str | Path, src_dir: str | Path | None = None) -> int:
    src = Path(src_dir) if src_dir else paths.REFERENCE_SEEDS
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for sp in sorted(src.glob("*.seed.json")):
        dp = sp.with_name(sp.name.replace(".seed.", ".draw."))
        if dp.exists():
            (out / sp.name).write_bytes(sp.read_bytes())
            (out / dp.name).write_bytes(dp.read_bytes())
            n += 1
    return n
