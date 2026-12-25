from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

_REL = Path(__file__).resolve().parents[2]
if str(_REL) not in sys.path:
    sys.path.insert(0, str(_REL))

from wm.env.env import T1DWorldEnv
from wm.t0q_init.init import T0QEnv

CANDIDATE_B_VERSION = "wm.candidate_b.unified.v1"
_WM = Path(__file__).resolve().parents[1]

ARTIFACTS = {
    "personalise": _WM / "personalise" / "B1_PARAMS.json",
    "calibration": _WM / "calib_b" / "B2_PARAMS.json",
    "residual":    _WM / "residual" / "B3_PARAMS.json",
    "behaviour":   _WM / "behaviour_b" / "B5_PARAMS.json",
    "sensor":      _WM / "sensor_b" / "B6_PARAMS.json",
    "flux":        _WM / "candidate_b" / "flux" / "FLUX_PARAMS.json",
}


def _sha256(p: Path) -> str | None:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


class ArtifactDriftError(RuntimeError):
    pass


class Component:
    name = "base"
    hook = None
    artifact_key = None

    def __init__(self, artifact: Path | None = None):
        self._artifact = artifact or (ARTIFACTS.get(self.artifact_key) if self.artifact_key else None)
        self._loaded = None
        self._pinned_bytes: bytes | None = None
        self._pinned_digest: str | None = None
        if self._artifact is not None:
            try:
                self._pinned_bytes = Path(self._artifact).read_bytes()
            except OSError:
                self._pinned_bytes = None
            if self._pinned_bytes is not None:
                self._pinned_digest = hashlib.sha256(self._pinned_bytes).hexdigest()

    def available(self) -> bool:
        return self._pinned_bytes is not None

    def verify_pinned(self) -> None:
        if self._pinned_bytes is None:
            return
        now = _sha256(Path(self._artifact))
        if now != self._pinned_digest:
            raise ArtifactDriftError(
                f"{self.name}: artifact {self._artifact} was pinned with sha256 {self._pinned_digest} "
                f"but is now {'MISSING' if now is None else now}; refusing to continue (or fall back "
                "to Candidate A) on an artifact that is not the one this component was built from")

    def load(self) -> dict | None:
        if self._loaded is None and self._pinned_bytes is not None:
            self._loaded = json.loads(self._pinned_bytes.decode("utf-8"))
        return self._loaded

    def status(self) -> str:
        if not self.available():
            return "ABSENT"
        d = self.load() or {}
        return str(d.get("status", "DEVELOPMENT_ONLY"))

    def digest(self) -> str | None:
        return self._pinned_digest

    def support(self) -> dict:
        return dict((self.load() or {}).get("support", {})) if self.available() else {}

    def describe(self) -> dict:
        return {"name": self.name, "hook": self.hook, "available": self.available(),
                "status": self.status(), "digest": self.digest(),
                "artifact": str(self._artifact) if self._artifact else None,
                "support": self.support()}


def _non_inert(out: dict) -> bool:
    if float(out.get("glucose_disturbance", 0.0)) != 0.0:
        return True
    cr = out.get("counter_regulation")
    nl = out.get("nonlinear_counter_regulation")
    return (cr is not None and float(cr[0]) != 0.0) or (nl is not None and float(nl[0]) != 0.0)


_HOOKS_WITH_NO_STEPPING_PATH = frozenset({"correct_interval"})


class UnifiedWorldEnv(T1DWorldEnv):
    KNOWN_RESET_OPTIONS = T1DWorldEnv.KNOWN_RESET_OPTIONS | {"patient_attributes"}

    def __init__(self, *, components: list[Component] | None = None,
                 _allow_unwired_hooks: bool = False, **kw):
        super().__init__(**kw)
        self._components = list(components or [])
        self._allow_unwired = _allow_unwired_hooks
        self._patient_attributes: dict = {}
        self._drive_state: dict = {}
        self._drive_calls: dict = {}
        self._drive_effective: dict = {}
        drivers = [c for c in self._components if c.hook == "drive_interval"]
        if len({c.name for c in drivers}) != len(drivers):
            raise ValueError("duplicate drive_interval component")
        for c in self._components:
            if c.hook not in ("apply_patient", "apply_observation", "correct_interval", "drive_interval"):
                raise ValueError(f"component {c.name!r} declares unknown hook {c.hook!r}")
            if c.hook in _HOOKS_WITH_NO_STEPPING_PATH and not _allow_unwired_hooks:
                raise ValueError(
                    f"component {c.name!r} declares hook {c.hook!r}, which this environment never "
                    f"calls during stepping, so the component would load its artifact and report "
                    f"itself active while having no effect on the world. Wire the hook into the "
                    f"stepping path before enabling it, or leave the component out.")

    def reset(self, seed=None, options=None):
        self._verify_components()
        self._patient_attributes = self._reset_attributes(options)
        return super().reset(seed, options)

    def _reset_attributes(self, options) -> dict:
        return dict((options or {}).get("patient_attributes") or {})

    def _verify_components(self) -> None:
        for c in self._components:
            c.verify_pinned()

    def _setup_world(self):
        for c in self.active("apply_patient"):
            prov = getattr(self._patient, "provenance", None)
            if isinstance(prov, dict) and c.name in prov:
                continue
            out = c.apply_patient(self._patient, self.rng, attributes=self._patient_attributes)
            if out is not None:
                self._patient = out
        super()._setup_world()
        self._drive_state = {c.name: c.init_state() for c in self.active("drive_interval")}
        for c in self.active("apply_observation"):
            c.apply_observation(self)

    def _interval_inputs(self, t, tau, day, idx):
        drivers = self.active("drive_interval")
        if not drivers:
            return super()._interval_inputs(t, tau, day, idx)
        flux, cr, nl = 0.0, None, None
        for c in drivers:
            out = c.drive_interval(self, self._drive_state[c.name], t, tau, day, idx)
            self._drive_calls[c.name] = self._drive_calls.get(c.name, 0) + 1
            if _non_inert(out):
                self._drive_effective[c.name] = self._drive_effective.get(c.name, 0) + 1
            flux += float(out.get("glucose_disturbance", 0.0))
            if "counter_regulation" in out:
                if cr is not None:
                    raise ValueError("two components provide counter_regulation")
                cr = tuple(float(x) for x in out["counter_regulation"])
            if "nonlinear_counter_regulation" in out:
                if nl is not None:
                    raise ValueError("two components provide nonlinear_counter_regulation")
                nl = tuple(float(x) for x in out["nonlinear_counter_regulation"])
        base = (flux, cr if cr is not None else super()._interval_inputs(t, tau, day, idx)[1])
        return base if nl is None else base + (nl,)

    def fork(self) -> "UnifiedWorldEnv":
        e = type(self)(components=self._components, _allow_unwired_hooks=self._allow_unwired,
                       engine=self.engine, sensor_params=self.sensor_params,
                       start_hour=self._start_min / 60.0, warmup_hours=self._warm_min / 60.0,
                       n_substeps=self._n_sub, evaluator_mode=self._evaluator_mode)
        e.restore(self.checkpoint())
        return e

    def _component_identity(self) -> dict:
        return {c.name: (c.identity() if hasattr(c, "identity") else {"digest": c.digest()})
                for c in self._components if c.available()}

    def checkpoint(self) -> bytes:
        import json as _json
        import zlib as _zlib
        d = _json.loads(_zlib.decompress(super().checkpoint()[5:]))
        d["candidate_b"] = {"version": CANDIDATE_B_VERSION, "components": self._component_identity()}
        if self._drive_state:
            d["candidate_b_drive"] = {"state": self._drive_state, "attributes": self._patient_attributes}
        return b"WMCK1" + _zlib.compress(
            _json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8"), 6)

    def restore(self, blob: bytes) -> None:
        import json as _json
        import zlib as _zlib
        self._verify_components()
        d = _json.loads(_zlib.decompress(blob[5:]))
        sec = d.pop("candidate_b", None)
        drive = d.pop("candidate_b_drive", None)
        mine = {"version": CANDIDATE_B_VERSION, "components": self._component_identity()}
        if sec is None:
            if mine["components"]:
                raise ValueError(
                    "this checkpoint has no candidate_b section: it was written by an env with no "
                    f"fitted components, but this env has {sorted(mine['components'])} live. "
                    "Continuing it here would change the dynamics mid-episode.")
        elif sec != mine:
            raise ValueError(
                f"checkpoint component set {sec.get('components', {}) and sorted(sec['components'])} "
                f"does not match this env's {sorted(mine['components'])}. Restore it into the env "
                "that wrote it.")
        super().restore(b"WMCK1" + _zlib.compress(
            _json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8"), 6))
        if drive is not None:
            self._patient_attributes = dict(drive["attributes"])
            self._drive_state = {k: dict(v) for k, v in drive["state"].items()}
        elif self.active("drive_interval"):
            raise ValueError("checkpoint carries no drive state but this env has drive components")

    def component_manifest(self) -> dict:
        comps_objs = self._components
        comps = [c.describe() for c in self._components]
        active = [c for c in comps if c["available"]]
        return {
            "version": CANDIDATE_B_VERSION,
            "components": comps,
            "n_declared": len(comps),
            "n_active": len(active),
            "runtime_calls": dict(self._drive_effective),
            "total_calls": dict(self._drive_calls),
            "drive_state": {k: dict(v) for k, v in self._drive_state.items()},
            "effective_drivers": sorted(self._drive_effective),
            "apply_patient_effect": {
                c.name: dict(((getattr(getattr(self, "_patient", None), "provenance", None) or {}).get(c.name)
                              or {"applied": None, "reason": "not run for this patient"}))
                for c in comps_objs if c.hook == "apply_patient"},
            "is_candidate_a_equivalent": len(active) == 0,
            "statuses": sorted({c["status"] for c in active}) or ["NONE_ACTIVE"],
            "weakest_status": (sorted({c["status"] for c in active})[0] if active else "NONE_ACTIVE"),
        }

    def active(self, hook: str) -> list[Component]:
        return [c for c in self._components if c.hook == hook and c.available()]


class UnifiedT0QEnv(T0QEnv, UnifiedWorldEnv):
    def reset(self, seed=None, options=None):
        options = dict(options or {})
        self._t0q_attributes = dict(options.pop("patient_attributes", None) or {})
        try:
            return T0QEnv.reset(self, seed, options)
        finally:
            self._t0q_attributes = {}

    def _reset_attributes(self, options) -> dict:
        return dict(getattr(self, "_t0q_attributes", {}))

    def fork(self) -> "UnifiedT0QEnv":
        return UnifiedWorldEnv.fork(self)


def make_candidate_b(components: list[Component] | None = None, **kw) -> UnifiedWorldEnv:
    return UnifiedWorldEnv(components=components, **kw)


def _instantiate(t0q: bool, comps: list, dose_range, kw: dict) -> UnifiedWorldEnv:
    if dose_range is None:
        return (UnifiedT0QEnv if t0q else UnifiedWorldEnv)(components=comps, **kw)
    from wm.candidate_b.dose_range import build_env
    return build_env(t0q, comps, dose_range, **kw)


def experimental_b_v2_nonlinear(*, t0q: bool = False, dose_range: str | None = None, **kw) -> UnifiedWorldEnv:
    from wm.candidate_b.drive import FLUX_V3_ARTIFACT, CounterRegulation, FluxDisturbance
    comps = discover() + [FluxDisturbance(FLUX_V3_ARTIFACT), CounterRegulation(FLUX_V3_ARTIFACT)]
    return _instantiate(t0q, comps, dose_range, kw)


def experimental_b_v4_daily(*, t0q: bool = False, nonlinear: bool = False, dose_range: str | None = None, **kw) -> UnifiedWorldEnv:
    from wm.candidate_b.drive import FLUX_V4_ARTIFACT, CounterRegulation, FluxDisturbance
    comps = discover() + [FluxDisturbance(FLUX_V4_ARTIFACT, nonlinear=nonlinear),
                          CounterRegulation(FLUX_V4_ARTIFACT, nonlinear=nonlinear)]
    return _instantiate(t0q, comps, dose_range, kw)


def experimental_b_v5(*, t0q: bool = False, nonlinear: bool = False, overrides: dict | None = None,
                      dose_range: str | None = None, **kw) -> UnifiedWorldEnv:
    from wm.candidate_b.drive import FLUX_V5_ARTIFACT, CounterRegulation, FluxDisturbance
    from wm.candidate_b.meal import MealAbsorptionScale
    ov = dict(overrides or {})
    meal_ov = {k: ov.pop(k) for k in list(ov) if k == "stomach_rate_scale"}
    comps = discover() + [MealAbsorptionScale(FLUX_V5_ARTIFACT, overrides=meal_ov),
                          FluxDisturbance(FLUX_V5_ARTIFACT, overrides=ov, nonlinear=nonlinear),
                          CounterRegulation(FLUX_V5_ARTIFACT, nonlinear=nonlinear)]
    return _instantiate(t0q, comps, dose_range, kw)


def experimental_b_v6(*, t0q: bool = False, nonlinear: bool = False, overrides: dict | None = None,
                      dose_range: str | None = None, **kw) -> UnifiedWorldEnv:
    from wm.candidate_b.drive import FLUX_V6_ARTIFACT, CounterRegulation, FluxDisturbance
    from wm.candidate_b.meal import AbsorptionRateRevision, MealAbsorptionScale
    ov = dict(overrides or {})
    meal_ov = {k: ov.pop(k) for k in list(ov) if k == "stomach_rate_scale"}
    abs_ov = {k: ov.pop(k) for k in list(ov) if k == "kabs_scale"}
    comps = discover() + [MealAbsorptionScale(FLUX_V6_ARTIFACT, overrides=meal_ov),
                          AbsorptionRateRevision(FLUX_V6_ARTIFACT, overrides=abs_ov),
                          FluxDisturbance(FLUX_V6_ARTIFACT, overrides=ov, nonlinear=nonlinear),
                          CounterRegulation(FLUX_V6_ARTIFACT, nonlinear=nonlinear,
                                            overrides={k: ov[k] for k in ("gain", "threshold_mgdl") if k in ov})]
    return _instantiate(t0q, comps, dose_range, kw)


def experimental_b_v1(*, t0q: bool = False, dose_range: str | None = None, **kw) -> UnifiedWorldEnv:
    from wm.candidate_b.drive import CounterRegulation, FluxDisturbance
    comps = discover() + [FluxDisturbance(), CounterRegulation()]
    return _instantiate(t0q, comps, dose_range, kw)


def discover(explicit: dict[str, Component] | None = None) -> list[Component]:
    from wm.candidate_b.components import REGISTRY

    found = []
    for key, path in ARTIFACTS.items():
        c = (explicit or {}).get(key)
        if c is not None:
            found.append(c)
        elif path.exists() and key in REGISTRY:
            c = REGISTRY[key]()
            if hasattr(c, "enabled_by_default") and not c.enabled_by_default():
                continue
            found.append(c)
        elif path.exists():
            raise RuntimeError(
                f"artifact for component {key!r} exists at {path} but no implementation is "
                f"registered. Register it in the caller's `explicit` map, or the component would be "
                f"silently inert while the release claims it is integrated.")
    return found


def assert_action_invariance(env_factory, *, seed: int = 7, n_steps: int = 6) -> dict:
    paths = {}
    for action in range(5):
        env = env_factory()
        env.reset(seed=seed)
        trace = []
        for _ in range(n_steps):
            env.step(action)
            for c in env.active("correct_interval"):
                trace.append(getattr(env, "_last_correction", None))
        paths[action] = hashlib.sha256(
            json.dumps(trace, sort_keys=True, default=str).encode()).hexdigest()
    digests = sorted(set(paths.values()))
    return {"per_action": paths, "n_distinct": len(digests),
            "action_invariant": len(digests) <= 1,
            "verdict": ("OK - correction does not depend on the action" if len(digests) <= 1
                        else "REJECTED - the correction varies by action, so it is conditioned on "
                             "something downstream of the action and is learning the controller")}
