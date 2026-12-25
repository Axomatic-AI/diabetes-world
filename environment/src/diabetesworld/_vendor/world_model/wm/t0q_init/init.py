from __future__ import annotations

import hashlib
import json
import math

from wm.env.env import T1DWorldEnv
from wm.t0_adapter import t0q as _t0q

INIT_VERSION = "wm.t0q_init.v1"
_THETA_KEYS = ("BW", "Gb", "SI", "SG", "kabs", "VG", "VI")
_ALLOWED_OPTIONS = {"t0q_patient", "scenario", "patient_id"}


class NonCanonicalPathError(TypeError):
    pass


class SilentIgnoreError(RuntimeError):
    pass


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stamp(core: dict) -> str:
    return hashlib.sha256((INIT_VERSION + "|" + _canon(core)).encode()).hexdigest()


class CanonicalWorldSeed(dict):
    stamp: str = ""
    core: dict

    def verify(self) -> None:
        if not self.stamp or _stamp(self.core) != self.stamp:
            raise NonCanonicalPathError("world_seed carries no valid T0Q init stamp")
        plain = {"theta": dict(self["theta"]), "basal_U_h": self["basal_U_h"],
                 "icr_g_per_U": self["icr_g_per_U"]}
        if plain != self.core["world_seed"]:
            raise NonCanonicalPathError("world_seed was modified after the T0Q init stamp was made")


class InitialisedPatient:
    treatment_effect_evidence = False

    def __init__(self, world_seed: CanonicalWorldSeed, receipt: dict, binding, theta_seed: int):
        self.world_seed, self.receipt, self.binding, self.theta_seed = world_seed, receipt, binding, theta_seed
        self.case_id = receipt["case"]["case_id"] if "case" in receipt else binding.case_id
        self.seed_digest = binding.seed_digest
        self.init_digest = world_seed.stamp
        self.permitted_uses = tuple(_t0q.PERMITTED_USES)
        self.prohibited_uses = tuple(_t0q.PROHIBITED_USES)

    def describe(self) -> dict:
        return {"init_version": INIT_VERSION, "case_id": self.case_id, "seed_digest": self.seed_digest,
                "init_digest": self.init_digest, "theta_seed": self.theta_seed,
                "t0q_release_id": _t0q.RELEASE_ID, "t0v1_pin": _a_pin(),
                "world_seed": dict(self.world_seed), "treatment_effect_evidence": False,
                "permitted_uses": list(self.permitted_uses), "prohibited_uses": list(self.prohibited_uses)}


def _a_pin() -> str:
    return _t0q.verify_pin()


def initialise_patient(seed: dict, draw_receipt: dict | None = None, *, envelope: dict | None = None,
                       theta_seed: int = 0, run_seed: int = 0, source: str = "fresh_local_generation",
                       warmup_hours: float = 24.0) -> InitialisedPatient:
    if isinstance(theta_seed, bool) or not isinstance(theta_seed, int):
        raise NonCanonicalPathError("theta_seed must be an int (None would collapse the parameter prior)")
    if (draw_receipt is None) == (envelope is None):
        raise NonCanonicalPathError("supply exactly one of draw_receipt / envelope (T0Q needs its envelope)")
    t = (_t0q.T0QSeed.from_draw_receipt(seed, draw_receipt, source) if draw_receipt is not None
         else _t0q.T0QSeed.from_envelope_json(seed, envelope, source))
    b = _t0q.bind_t0q(t, run_seed=run_seed, warmup_hours=warmup_hours)
    ws = _t0q.env_world_seed(b, theta_seed=theta_seed)
    core = {"init_version": INIT_VERSION, "t0q_release": _t0q.RELEASE_ID, "t0q_tree": _t0q.TREE_DIGEST,
            "t0v1_pin": _a_pin(), "seed_digest": b.seed_digest, "theta_seed": theta_seed, "world_seed": ws}
    cws = CanonicalWorldSeed(ws)
    cws.core, cws.stamp = core, _stamp(core)
    rec = _t0q.binding_receipt(b)
    return InitialisedPatient(cws, rec, b, theta_seed)


def _check_applied(patient, ws: dict, info: dict) -> None:
    if info.get("unsupported_reason"):
        raise SilentIgnoreError(f"env could not map world_seed keys: {info['unsupported_reason']}")
    th = patient.theta
    for k in _THETA_KEYS:
        want = ws["theta"][k]
        got = th[k]
        ok = (got <= want * (1 + 1e-12) and "admissibility_cap" in patient.provenance.get("SI", "")) \
            if k == "SI" and got != want else math.isclose(got, want, rel_tol=1e-12, abs_tol=0)
        if not ok:
            raise SilentIgnoreError(f"theta.{k}: env has {got!r}, T0Q init stamped {want!r}")
    if not math.isclose(patient.base_basal_U_h, ws["basal_U_h"], rel_tol=1e-12) or \
            not math.isclose(patient.base_icr_g_per_U, ws["icr_g_per_U"], rel_tol=1e-12):
        raise SilentIgnoreError("basal_U_h / icr_g_per_U not applied")
    bad = [k for k in _THETA_KEYS if patient.provenance.get(k, "").split("+")[0] != "world_seed"]
    if bad:
        raise SilentIgnoreError(f"parameters not provenance=world_seed: {bad}")


class T0QEnv(T1DWorldEnv):
    def reset(self, seed=None, options: dict | None = None):
        options = dict(options or {})
        extra = set(options) - _ALLOWED_OPTIONS
        if extra:
            raise NonCanonicalPathError(
                f"T0QEnv.reset: unsupported option(s) {sorted(extra)}; a raw 'world_seed' is refused - "
                f"use initialise_patient() and pass options={{'t0q_patient': patient}}")
        p = options.pop("t0q_patient", None)
        if not isinstance(p, InitialisedPatient):
            raise NonCanonicalPathError(
                f"T0QEnv.reset needs options['t0q_patient'] from initialise_patient(), got {type(p).__name__}")
        p.world_seed.verify()
        ws = {"theta": dict(p.world_seed["theta"]), "basal_U_h": p.world_seed["basal_U_h"],
              "icr_g_per_U": p.world_seed["icr_g_per_U"]}
        obs, info = super().reset(seed, {**options, "world_seed": ws})
        _check_applied(self._patient, ws, info)
        self._t0q = {"init_digest": p.init_digest, "case_id": p.case_id, "seed_digest": p.seed_digest,
                     "theta_seed": p.theta_seed, "world_seed": ws}
        info["t0q_init"] = {k: v for k, v in self._t0q.items() if k != "world_seed"}
        info["treatment_effect_evidence"] = False
        return obs, info

    def checkpoint(self) -> bytes:
        import zlib
        blob = super().checkpoint()
        d = json.loads(zlib.decompress(blob[5:]))
        d["t0q_init"] = self._t0q
        return b"WMCK1" + zlib.compress(json.dumps(d, sort_keys=True, separators=(",", ":")).encode(), 6)

    def restore(self, blob: bytes) -> None:
        import zlib
        d = json.loads(zlib.decompress(blob[5:])) if blob.startswith(b"WMCK1") else {}
        t = d.get("t0q_init")
        if t is None:
            raise NonCanonicalPathError("checkpoint carries no t0q_init section: not made by T0QEnv")
        super().restore(blob)
        _check_applied(self._patient, t["world_seed"], {})
        self._t0q = t

    def fork(self) -> "T0QEnv":
        e = T0QEnv(engine=self.engine, sensor_params=self.sensor_params, start_hour=self._start_min / 60.0,
                   warmup_hours=self._warm_min / 60.0, n_substeps=self._n_sub, evaluator_mode=self._evaluator_mode)
        e.restore(self.checkpoint())
        return e


def make_env(**kw) -> T0QEnv:
    return T0QEnv(**kw)
