from __future__ import annotations

import hashlib
import json
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path

_REL = Path(__file__).resolve().parents[2]
if str(_REL) not in sys.path:
    sys.path.insert(0, str(_REL))

BUILDER_VERSION = "wm.v7.builder.4"
STREAM_KEYING_VERSION = "wm.v7.stream_keying.1"
STREAM_KEYINGS = ("patient_episode", "legacy")
DEFAULT_STREAM_KEYING = "patient_episode"
STREAM_VERSION = "wm.v7.streams.1"
NAMED_STREAMS = ("t0q_draw", "physiology", "initial_history", "event_schedule", "disturbances", "sensor", "policy")
ENGINES = {
    "v7": "v6_nonlinear + wm.v7.personalise.personal_overrides (flux susceptibility linked to H0 CV)",
    "v6_nonlinear": "experimental_b_v6(t0q=True, nonlinear=True, engine='real')",
    "b_v2": "experimental_b_v1(t0q=True, engine='real')  # flux.v2 reference",
    "a": "UnifiedT0QEnv(components=[], engine='real')  # Candidate A control",
    "v7_d3": "v6_nonlinear + dynamics preset d3 (afternoon/evening offset + recovery slowing wrapper)",
    "v7_c5": "v6_nonlinear + personalise preset c5 (personalise.personal_overrides + tau-capable flux)",
    "v7_c5_d3": "v6_nonlinear + C5 patient attributes + D3 wrapper in one composed flux component",
}
ENGINE_SPECS = {
    "v7": {"base": "v6_nonlinear", "personalise": True, "dynamics": None},
    "v6_nonlinear": {"base": "v6_nonlinear", "personalise": False, "dynamics": None},
    "b_v2": {"base": "b_v2", "personalise": False, "dynamics": None},
    "a": {"base": "a", "personalise": False, "dynamics": None},
    "v7_d3": {"base": "v6_nonlinear", "personalise": False, "dynamics": "d3"},
    "v7_c5": {"base": "v6_nonlinear", "personalise": "c5", "dynamics": None},
    "v7_c5_d3": {"base": "v6_nonlinear", "personalise": "c5", "dynamics": "d3"},
}
V7_RELEASE_NAME = "v7.0"
DEFAULT_ENGINE = "v6_nonlinear"
ENGINE_LABELS = {
    "v7_c5_d3": "experimental opt-in: confirmed on fresh patients, regresses on the stored panel (independent review: opt-in only)",
    "v7_c5": "experimental opt-in (personalisation c5)", "v7_d3": "experimental opt-in (dynamics d3)",
    "v7": "experimental opt-in (V6 + personal overrides)", "b_v2": "experimental opt-in (Candidate B flux.v2)",
    "a": "control (Candidate A)", "v6_nonlinear": "default"}


class V7Error(RuntimeError):
    pass


class CaseError(V7Error):
    def __init__(self, code: str, reason: str):
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason

    def __reduce__(self):
        return (self.__class__, (self.code, self.reason))


def plain(x):
    from collections.abc import Mapping
    if isinstance(x, Mapping):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    return x


_IMPUTER = {}


def imputer_status() -> dict:
    if not _IMPUTER:
        try:
            from wm.v7 import source as S
            S._engine()
            from diabetesgym.p0.enrich import promoted
            ok = "hba1c_t1d.v2" in promoted.load_default()
            md = getattr(promoted, "MODEL_DIR", None)
            _IMPUTER.update(ok=ok, reason=None if ok else
                            f"hba1c_t1d.v2.joblib not found in {md} (frozen enrich MODEL_DIR; set DG_ENRICH_MODELS to the directory "
                            "holding the three imputer .joblib files)")
        except Exception as e:
            _IMPUTER.update(ok=False, reason=f"{type(e).__name__}: {e}")
        if not _IMPUTER["ok"]:
            import logging
            logging.getLogger("wm.v7").warning("HbA1c estimator unavailable on this host (%s): fresh type-1 HbA1c will be "
                                               "'not available' and HbA1c requests are refused", _IMPUTER["reason"])
    return dict(_IMPUTER)


def apply_path_overrides() -> dict:
    import os
    import types
    from pathlib import Path
    from wm.t0_adapter import adapter as A, t0q as T
    changed = {}
    for var, mod, attr in (("DG_T0V1_PACKAGE", A, "PINNED_PACKAGE"), ("DG_T0Q_PACKAGE", T, "T0Q_PACKAGE")):
        new = os.environ.get(var)
        if not new:
            continue
        old, new = getattr(mod, attr), Path(new)
        if old == new:
            continue
        for m in (A, T):
            for k, v in list(vars(m).items()):
                if v == old and isinstance(v, Path):
                    setattr(m, k, new)
                elif isinstance(v, types.FunctionType) and v.__module__ == m.__name__:
                    if v.__defaults__:
                        v.__defaults__ = tuple(new if d == old else d for d in v.__defaults__)
                    if v.__kwdefaults__:
                        v.__kwdefaults__ = {a: (new if d == old else d) for a, d in v.__kwdefaults__.items()}
        if attr == "T0Q_PACKAGE":
            T.GOD_REPORT = new / "GOD_REPORT_T0Q.md"
        try:
            changed[var] = str(new)
        except Exception:
            pass
    return changed


apply_path_overrides()


_PATHLIKE = __import__("re").compile(r"^(?:[A-Za-z]:[\\/]|/)")


def portable(x):
    from collections.abc import Mapping
    if isinstance(x, Mapping):
        return {portable(str(k)) if isinstance(k, str) else k: portable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [portable(v) for v in x]
    if isinstance(x, str) and _PATHLIKE.match(x):
        p = x.replace("\\", "/")
        return "wm/" + p.split("/wm/")[-1] if "/wm/" in p else p.rsplit("/", 1)[-1]
    return x


def canon(x) -> str:
    return json.dumps(plain(x), sort_keys=True, separators=(",", ":"), default=str)


def sha(x) -> str:
    return hashlib.sha256((x if isinstance(x, bytes) else canon(x).encode("utf-8"))).hexdigest()


def derive_seeds(base_seed: int, fingerprint: str, episode_key: str = "ep0") -> dict:
    out = {}
    for s in NAMED_STREAMS:
        key = (f"{STREAM_VERSION}|{s}|{fingerprint}" if s in ("t0q_draw", "physiology", "initial_history")
               else f"{STREAM_VERSION}|{s}|{fingerprint}|{episode_key}|{int(base_seed)}")
        out[s] = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big")
    return out


_CODE_DIGEST = None


def code_digest() -> str:
    global _CODE_DIGEST
    if _CODE_DIGEST is None:
        root = _REL / "wm"
        rows = []
        for p in sorted(root.rglob("*.py")):
            rel = p.relative_to(root).as_posix()
            if "/tests/" in "/" + rel or "__pycache__" in rel:
                continue
            rows.append((rel, hashlib.sha256(p.read_bytes()).hexdigest()))
        _CODE_DIGEST = sha(rows)
    return _CODE_DIGEST


@dataclass(frozen=True)
class ShimDraw:
    fingerprint: str
    route: str
    true_class: str
    envelope: dict
    versions: dict
    draw_log: tuple
    seed: dict = field(repr=False, default_factory=dict)
    receipt: dict = field(repr=False, default_factory=dict)
    label: str = ""
    pool_index: int = -1


def pool_draw(index: int) -> ShimDraw:
    from wm.t0q_init.experiments import load_pool
    pool = load_pool()
    if not 0 <= index < len(pool):
        raise CaseError("pool_index_out_of_range", f"pool has {len(pool)} entries, asked for {index}")
    p = pool[index]
    q = p["receipt"]["qualification"]
    from wm.t0_adapter import t0q
    return ShimDraw(fingerprint=sha(p["seed"])[:16], route="stored_seed_test", true_class="type_1",
                    envelope=json.loads(json.dumps(q.get("envelope", {}))),
                    versions={"t0q_release": t0q.RELEASE_ID}, draw_log=({"pool_index": index},),
                    seed=p["seed"], receipt=p["receipt"], label="t0q:" + p["name"], pool_index=index)


def drawn_to_private(drawn) -> dict | None:
    from wm.v7 import source as S
    if not isinstance(drawn, S.DrawnCase):
        return None
    import dataclasses
    d = {f.name: plain(getattr(drawn, f.name)) for f in dataclasses.fields(drawn)}
    return {"patient": d, "sha256": sha(d)}


def drawn_from_private(blob: dict):
    from wm.v7 import source as S
    d = blob["patient"]
    if sha(d) != blob["sha256"]:
        raise CaseError("stored_patient_corrupt", "stored patient does not match its sha256 in the receipt")
    import dataclasses
    names = {f.name for f in dataclasses.fields(S.DrawnCase)}
    if set(d) != names:
        raise CaseError("stored_patient_schema", f"stored patient fields {sorted(d)} != DrawnCase fields {sorted(names)}")
    kw = {k: (S._freeze(v) if isinstance(v, (dict, list, tuple)) else v) for k, v in d.items()}
    return S.DrawnCase(**kw)


def pool_size() -> int:
    from wm.t0q_init.experiments import load_pool
    return len(load_pool())


_V6_SET = ("personalised_baseline_gb", "empirical_observation_sensor", "meal_absorption_scale",
           "absorption_rate_revision", "glucose_flux_disturbance", "counter_regulation")
EXPECTED_COMPONENTS = {"a": (), "b_v2": ("personalised_baseline_gb", "empirical_observation_sensor",
                                         "glucose_flux_disturbance", "counter_regulation")}
LAYOUT_NOTE = ("candidate_b/unified.py reads each component's fitted artifact from inside the wm package "
               "(wm/<component>/...): an unavailable component means its file is missing from this copy of wm")


def assert_components(engine: str, manifest: dict) -> list:
    exp = set(EXPECTED_COMPONENTS.get(engine, _V6_SET if ENGINE_SPECS[engine]["base"] == "v6_nonlinear" else ()))
    got = {c["name"]: c for c in manifest["components"]}
    missing = sorted(exp - set(got)); extra = sorted(set(got) - exp)
    off = sorted(n for n in exp & set(got) if not got[n].get("available"))
    if missing or extra or off:
        raise CaseError("component_set_mismatch", f"engine {engine!r}: missing {missing}, unexpected {extra}, "
                        f"unavailable {off}. {LAYOUT_NOTE}")
    return sorted(got)


def _keyed_class(base_cls):
    from wm.env.rng import RngStreams
    SCHEDULE = ("meals", "activity", "policy")

    class KeyedRng(RngStreams):
        noise_id = "sim"

        def key(self, stream, day=0, event_ix=0):
            k = super().key(stream, day, event_ix)
            if stream in SCHEDULE:
                return k
            return type(k)(k.run_seed, self.noise_id, stream, k.day, k.event_ix)

    class Keyed(base_cls):
        _noise_id = None

        def _setup_world(self):
            r = KeyedRng(self._run_seed, self._patient_id)
            r.noise_id = self._noise_id
            self.rng = r
            super()._setup_world()

        def checkpoint(self):
            import json as _j, zlib as _z
            d = _j.loads(_z.decompress(super().checkpoint()[5:]))
            d["v7_stream_keying"] = {"version": STREAM_KEYING_VERSION, "noise_id": self._noise_id}
            return b"WMCK1" + _z.compress(_j.dumps(d, sort_keys=True, separators=(",", ":")).encode(), 6)

        def restore(self, blob):
            import json as _j, zlib as _z
            d = _j.loads(_z.decompress(blob[5:]))
            sec = d.pop("v7_stream_keying", None)
            if sec is None or sec.get("version") != STREAM_KEYING_VERSION:
                raise CaseError("checkpoint_keying_mismatch", "checkpoint was not written by a patient_episode-keyed env")
            self._noise_id = sec["noise_id"]
            super().restore(b"WMCK1" + _z.compress(_j.dumps(d, sort_keys=True, separators=(",", ":")).encode(), 6))
    return Keyed


def key_streams(env, fingerprint: str):
    env.__class__ = _keyed_class(type(env))
    env._noise_id = "fp-" + str(fingerprint)
    return env


def build_env(engine: str, overrides: dict | None = None, wrapper: dict | None = None, tau: bool = False):
    if engine not in ENGINES:
        raise CaseError("unknown_engine", f"engine {engine!r} not in {sorted(ENGINES)}")
    base = ENGINE_SPECS[engine]["base"]
    from wm.candidate_b import unified as U
    if (overrides or wrapper or tau) and base != "v6_nonlinear":
        raise CaseError("scenario_needs_v6", f"builder overrides/dynamics are wired for v6-based engines only, not {engine!r}")
    if tau:
        from wm.v7 import personalise as P
        return P.build_env(dict(overrides or {}) or None, nonlinear=True, wrapper=wrapper)
    if wrapper:
        from wm.v7 import dynamics as D
        return D.build_env(dict(overrides or {}), wrapper, t0q=True, nonlinear=True, engine="real")
    if base == "v6_nonlinear":
        return U.experimental_b_v6(t0q=True, nonlinear=True, engine="real", overrides=dict(overrides or {}) or None)
    if base == "b_v2":
        return U.experimental_b_v1(t0q=True, engine="real")
    return U.UnifiedT0QEnv(components=[], engine="real")


def world_seed_of(drawn) -> dict:
    return drawn.world_seed_dict() if hasattr(drawn, "world_seed_dict") else (getattr(drawn, "seed", None) or {})


def engine_plugins(engine: str, drawn) -> dict:
    if engine not in ENGINES:
        raise CaseError("unknown_engine", f"engine {engine!r} not in {sorted(ENGINES)}")
    spec = ENGINE_SPECS[engine]
    out = {"attrs": {}, "overrides": {}, "wrapper": None, "provenance": {}, "tau": False}
    if spec["personalise"]:
        from wm.v7 import personalise as P
        preset = spec["personalise"] if isinstance(spec["personalise"], str) else None
        if preset is not None:
            if preset not in getattr(P, "PRESETS", ()):
                raise CaseError("ENGINE_NOT_READY", f"engine {engine!r} needs personalise preset {preset!r}, which is not "
                                "available/finalised yet; nothing was substituted")
            out["tau"] = True
        o = P.personal_overrides(world_seed_of(drawn), drawn.fingerprint, **({"preset": preset} if preset else {}))
        out["attrs"].update(o["patient_attributes"])
        out["provenance"]["personalise"] = o["provenance"]
    if spec["dynamics"]:
        from wm.v7 import dynamics as D
        try:
            d = D.v7_dynamics_overrides(preset=spec["dynamics"])
        except KeyError as e:
            raise CaseError("ENGINE_NOT_READY", f"dynamics preset {spec['dynamics']!r} unavailable: {e}") from e
        out["overrides"].update(d["overrides"])
        out["wrapper"] = d["wrapper"]
        out["provenance"]["dynamics"] = d["provenance"]
    return out


def initialise(drawn):
    from wm.t0q_init.init import initialise_patient
    seed = drawn.world_seed_dict() if hasattr(drawn, "world_seed_dict") else getattr(drawn, "seed", None)
    if not seed:
        raise CaseError("draw_has_no_t0q_seed", "the drawn case carries no T0Q world seed; cannot bind a patient")
    receipt = getattr(drawn, "receipt", None)
    if receipt:
        from wm.v7.source import thaw
        return initialise_patient(seed, thaw(receipt)) if hasattr(drawn, "world_seed_dict") else initialise_patient(seed, receipt)
    env = drawn.envelope_dict() if hasattr(drawn, "envelope_dict") else plain(getattr(drawn, "envelope"))
    return initialise_patient(seed, envelope=env)


REFERENCE_NAME = "stored_t0q_seeds_72"
REFERENCE_SIZE = 72
REFERENCE_QUANTILES = {("SI", 0.5): 0.0007987790886960632}


def reference_bounds(trait: str, quantile_range) -> tuple[float, float]:
    lo_q, hi_q = quantile_range
    try:
        return (float("-inf") if lo_q <= 0 else REFERENCE_QUANTILES[trait, lo_q],
                float("inf") if hi_q >= 1 else REFERENCE_QUANTILES[trait, hi_q])
    except KeyError:
        raise CaseError("eligibility_reference_missing", f"no stored threshold of the reference set {REFERENCE_NAME!r} "
                        f"for {trait} in {list(quantile_range)}") from None


def eligibility(recipe, drawn) -> dict | None:
    e = getattr(recipe, "eligibility", None)
    if not e or getattr(recipe, "neutral", False):
        return None
    from wm.v7 import scenarios as SC
    th = dict(initialise(drawn).world_seed["theta"])
    if "min" in e or "max" in e:
        eligible = SC.is_eligible(recipe, th, [])
        cond = {"min": e.get("min"), "max": e.get("max")}
        ref, nref = e.get("threshold_version", "fixed_threshold"), None
        text = f"[{e.get('min', '-inf')}, {e.get('max', 'inf')}]"
    else:
        cond = {"quantile_range": list(e["quantile_range"])}
        ref, nref = REFERENCE_NAME, REFERENCE_SIZE
        lo, hi = reference_bounds(e["trait"], e["quantile_range"])
        eligible = lo <= float(th[e["trait"]]) <= hi
        text = str(list(e["quantile_range"]))
    return {"eligible": bool(eligible), "trait": e["trait"],
            "value": float(th[e["trait"]]), **cond, "condition": text, "reference": ref, "n_reference": nref}


@dataclass
class Built:
    env: object
    engine: str
    init_obs: dict
    info: dict
    receipt_part: dict


def open_env(drawn, engine: str, env_seed: int, scenario_recipe=None, stream_keying: str = DEFAULT_STREAM_KEYING) -> Built:
    from wm.candidate_b.drive import PATIENT_LABEL_ATTR
    ip = initialise(drawn)
    plug = engine_plugins(engine, drawn)
    ov, attrs, options, private, sched_hash = dict(plug["overrides"]), dict(plug["attrs"]), {}, None, None
    if scenario_recipe is not None and not getattr(scenario_recipe, "neutral", False):
        if ENGINE_SPECS[engine]["base"] != "v6_nonlinear":
            raise CaseError("scenario_needs_v6", f"scenarios are wired for v6-based engines only, not {engine!r}")
        from wm.v7 import scenarios as SC
        ov, ev = SC.apply(scenario_recipe, ov, {"run_seed": int(env_seed), "patient_key": drawn.fingerprint},
                          patient_theta=dict(ip.world_seed["theta"]))
        attrs.update(ev["patient_attributes"])
        if ev["scenario_meals"] is not None:
            options["scenario"] = {"meals": ev["scenario_meals"]}
        private = ev["private"]
        sched_hash = sha({"meals": ev["scenario_meals"], "patient_attributes": ev["patient_attributes"], "overrides": ov})
    if stream_keying not in STREAM_KEYINGS:
        raise CaseError("unknown_stream_keying", f"stream_keying {stream_keying!r} not in {STREAM_KEYINGS}")
    env = build_env(engine, ov, plug["wrapper"], plug["tau"])
    if stream_keying == "patient_episode":
        key_streams(env, drawn.fingerprint)
    label = getattr(drawn, "label", "") or "t0q:" + drawn.fingerprint
    obs, info = env.reset(seed=int(env_seed), options={"t0q_patient": ip, **options,
                          "patient_attributes": {PATIENT_LABEL_ATTR: label, **attrs}})
    man = env.component_manifest()
    comp_list = assert_components(engine, man)
    eff = env._patient.to_dict()
    static_man = {k: man[k] for k in man if k not in ("drive_state", "runtime_calls", "total_calls")}
    eff_digest = sha(portable({"patient": eff, "components": static_man, "attributes": env._patient_attributes}))
    phys_digest = sha({"effective_parameter_digest": eff_digest, "engine": engine, "plugin_versions":
                       {k: (v.get("version") or v.get("variant")) for k, v in plug["provenance"].items()}})
    part = {
        "builder": BUILDER_VERSION, "v7_release": V7_RELEASE_NAME, "default_engine": DEFAULT_ENGINE, "engine_label": ENGINE_LABELS.get(engine), "engine": engine, "engine_constructor": ENGINES[engine],
        "env_class": type(env).__name__, "env_run_seed": int(env_seed), "patient_label": label,
        "flags": {"t0q": True, "nonlinear": ENGINE_SPECS[engine]["base"] == "v6_nonlinear", "dose_profile": "product_default",
                  "dose_range": None, "stored_seed_test_draw": getattr(drawn, "route", "") == "stored_seed_test"},
        "component_manifest_digest": sha(portable(static_man)),
        "physiology_digest": phys_digest,
        "components": comp_list, "layout_note": LAYOUT_NOTE,
        "stream_keying": {"mode": stream_keying, "version": STREAM_KEYING_VERSION if stream_keying == "patient_episode" else None,
                          "noise_streams": ["patient", "physiology", "sensor"] if stream_keying == "patient_episode" else "all (legacy: episode seed only)",
                          "schedule_streams": ["meals", "activity", "policy"]},
        "effective_parameter_digest": eff_digest,
        "engine_spec": dict(ENGINE_SPECS[engine]), "plugins": plug["provenance"], "plugin_versions": {k: (v.get("version") or v.get("variant")) for k, v in plug["provenance"].items()},
        "t0q_stamp": {k: env._t0q[k] for k in ("init_digest", "case_id", "seed_digest", "theta_seed")},
        "initial_state_digest": sha(obs),
        "scenario_schedule_hash": sched_hash,
        "scenario_realised": private,
        "scenario_builder_overrides": ov,
        "platform": {"python": platform.python_version(), "system": platform.system(), "machine": platform.machine()},
        "code_digest": code_digest(),
    }
    return Built(env, engine, obs, info, part)
