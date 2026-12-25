from __future__ import annotations

import contextlib
import hashlib
import json
import sys
import threading
import zlib
from pathlib import Path

_REL = Path(__file__).resolve().parents[2]
if str(_REL) not in sys.path:
    sys.path.insert(0, str(_REL))

import wm.env.env as _envmod
from wm.candidate_b.unified import (ArtifactDriftError, UnifiedT0QEnv, UnifiedWorldEnv,
                                    _sha256)
from wm.env.profiles import (BASAL_MULTIPLIERS, DEFAULT_BASAL_LEVEL, DEFAULT_MEAL_LEVEL,
                             ICR_MULTIPLIERS, N_LEVELS, Action, Regimen, _as_action)

DOSE_RANGE_VERSION = "wm.candidate_b.dose_range.v1"
BENCH_DIR = Path(__file__).resolve().parent / "bench"
DOSE_RANGE_ARTIFACTS = {"D1b": BENCH_DIR / "DOSE_RANGE_D1b.json"}
_DELTAS = {Action.MAINTAIN: (0, 0), Action.BASAL_UP: (1, 0), Action.BASAL_DOWN: (-1, 0),
           Action.MEAL_COVER_UP: (0, 1), Action.MEAL_COVER_DOWN: (0, -1)}
_LOCK = threading.RLock()
_CKPT_KEY = "candidate_b_dose_levels"


class DoseRangeProfile:
    def __init__(self, name: str | Path = "D1b", artifact: Path | None = None):
        if isinstance(name, DoseRangeProfile):
            self.__dict__.update(name.__dict__)
            return
        if artifact is None:
            if name not in DOSE_RANGE_ARTIFACTS:
                raise ValueError(f"unknown dose_range {name!r}; known: {sorted(DOSE_RANGE_ARTIFACTS)}")
            artifact = DOSE_RANGE_ARTIFACTS[name]
        self.name = str(name)
        self._artifact = Path(artifact)
        try:
            self._pinned_bytes = self._artifact.read_bytes()
        except OSError as e:
            raise FileNotFoundError(f"dose_range {self.name}: artifact {self._artifact} is missing; "
                                    "refusing to build a wide-range env without it") from e
        self._pinned_digest = hashlib.sha256(self._pinned_bytes).hexdigest()
        d = json.loads(self._pinned_bytes.decode("utf-8"))
        self._validate(d)
        self.data = d
        self.basal = tuple(float(x) for x in d["basal_multipliers"])
        self.icr = tuple(float(x) for x in d["icr_multipliers"])
        self.start = (int(d["start_levels"]["basal"]), int(d["start_levels"]["meal_cover"]))
        self.status = d["status"]

    def _validate(self, d: dict) -> None:
        n = self.name
        if d.get("schema") != DOSE_RANGE_VERSION:
            raise ValueError(f"dose_range {n}: schema {d.get('schema')!r} != {DOSE_RANGE_VERSION!r}")
        if d.get("name") != n:
            raise ValueError(f"dose_range {n}: artifact is for {d.get('name')!r}")
        if d.get("status") != "ACTIVE_EXPERIMENTAL":
            raise ValueError(f"dose_range {n}: status {d.get('status')!r} is not ACTIVE_EXPERIMENTAL")
        b, i = d["basal_multipliers"], d["icr_multipliers"]
        if len(b) != len(i) or len(b) <= N_LEVELS:
            raise ValueError(f"dose_range {n}: needs equal-length tables longer than the product's {N_LEVELS}")
        if tuple(b[:N_LEVELS]) != BASAL_MULTIPLIERS or tuple(i[:N_LEVELS]) != ICR_MULTIPLIERS:
            raise ValueError(f"dose_range {n}: levels 0-{N_LEVELS - 1} must equal the product multipliers exactly")
        if any(not (x > 0) for x in b + i):
            raise ValueError(f"dose_range {n}: multipliers must be > 0")
        if any(b[k + 1] <= b[k] for k in range(len(b) - 1)) or any(i[k + 1] >= i[k] for k in range(len(i) - 1)):
            raise ValueError(f"dose_range {n}: basal must increase and ICR multiplier decrease with level")
        s = d["start_levels"]
        if (s["basal"], s["meal_cover"]) != (DEFAULT_BASAL_LEVEL, DEFAULT_MEAL_LEVEL) or b[s["basal"]] != 1.0 or i[s["meal_cover"]] != 1.0:
            raise ValueError(f"dose_range {n}: start levels must be the product default (multiplier 1.0)")
        c = d["cover_factor"]
        if len(c) != len(i) or any(round(1.0 / c[k], 6) != i[k] for k in range(N_LEVELS, len(i))):
            raise ValueError(f"dose_range {n}: cover_factor inconsistent with icr_multipliers above the product levels")

    def digest(self) -> str:
        return self._pinned_digest

    def verify_pinned(self) -> None:
        now = _sha256(self._artifact)
        if now != self._pinned_digest:
            raise ArtifactDriftError(
                f"dose_range {self.name}: artifact {self._artifact} was pinned with sha256 {self._pinned_digest} "
                f"but is now {'MISSING' if now is None else now}; refusing to continue")

    @property
    def n_basal(self) -> int:
        return len(self.basal)

    @property
    def n_meal(self) -> int:
        return len(self.icr)

    def identity(self) -> dict:
        return {"profile": self.name, "version": DOSE_RANGE_VERSION, "digest": self._pinned_digest}

    def describe(self) -> dict:
        return {**self.identity(), "status": self.status, "artifact": str(self._artifact),
                "basal_multipliers": list(self.basal), "icr_multipliers": list(self.icr),
                "start_levels": list(self.start), "n_levels": [self.n_basal, self.n_meal],
                "provenance": self.data.get("provenance"), "known_limitations": self.data.get("known_limitations")}


class _DoseRangeMixin:
    def __init__(self, *, dose_range="D1b", **kw):
        super().__init__(**kw)
        self._dose = dose_range if isinstance(dose_range, DoseRangeProfile) else DoseRangeProfile(dose_range)
        self._dlev = tuple(self._dose.start)

    @contextlib.contextmanager
    def _virtual_regimen(self):
        b, m = self._dose.basal[self._dlev[0]], self._dose.icr[self._dlev[1]]
        with _LOCK:
            prev = _envmod.resolve
            _envmod.resolve = lambda profile, base_basal, base_icr: Regimen(float(base_basal) * b, float(base_icr) * m)
            try:
                yield
            finally:
                _envmod.resolve = prev

    def _verify_components(self) -> None:
        self._dose.verify_pinned()
        super()._verify_components()

    def reset(self, seed=None, options=None):
        self._verify_components()
        self._dlev = tuple(self._dose.start)
        return super().reset(seed, options)

    def _observation(self):
        with self._virtual_regimen():
            obs = super()._observation()
        obs["regimen"]["basal_level"], obs["regimen"]["meal_cover_level"] = int(self._dlev[0]), int(self._dlev[1])
        return obs

    def step(self, action):
        a = _as_action(action)
        old = self._dlev
        if a is None:
            with self._virtual_regimen():
                out = super().step(action)
            self._relabel(out[4].get("action_result"), None, old, old, "REJECTED")
            return out
        db, dm = _DELTAS[a]
        nb, nm = old[0] + db, old[1] + dm
        if a == Action.MAINTAIN:
            st, new = "MAINTAINED", old
        elif not (0 <= nb < self._dose.n_basal and 0 <= nm < self._dose.n_meal):
            st, new = "NO_EFFECT", old
        else:
            st, new = "APPLIED", (nb, nm)
        self._dlev = new
        try:
            with self._virtual_regimen():
                out = super().step(int(Action.MAINTAIN))
        except BaseException:
            self._dlev = old
            raise
        self._relabel(out[4].get("action_result"), a, old, new, st, out[4].get("execution_summary"))
        return out

    @staticmethod
    def _relabel(ar, a, old, new, status, execs=None) -> None:
        if not ar:
            return
        if a is not None:
            db, dm = _DELTAS[a]
            ar.update(action=int(a), name=a.name)
            if status == "MAINTAINED":
                reason = "profile persists"
            elif status == "NO_EFFECT":
                reason = (f"{'basal' if db else 'meal_cover'} level already at "
                          f"{'highest' if (db > 0 or dm > 0) else 'lowest'} catalogue level")
            else:
                reason = "moved one neighbouring level"
            ar.update(status=status, reason=reason)
            if "no_immediate_effect" in ar:
                nb_ = (execs or {}).get("n_meal_boluses", 0)
                ar["no_immediate_effect"] = bool(status == "APPLIED" and new[1] != old[1] and nb_ == 0)
                ar.pop("no_immediate_effect_reason", None)
                if ar["no_immediate_effect"]:
                    ar["no_immediate_effect_reason"] = ("meal-coverage level changed but no meal bolus occurred "
                                                        "in this block, executed insulin unchanged (logged, not a bug)")
        ar.update(basal_level_before=int(old[0]), basal_level_after=int(new[0]),
                  meal_level_before=int(old[1]), meal_level_after=int(new[1]))

    def _component_identity(self) -> dict:
        d = super()._component_identity()
        d["dose_range"] = self._dose.identity()
        return d

    def checkpoint(self) -> bytes:
        blob = super().checkpoint()
        d = json.loads(zlib.decompress(blob[5:]))
        d[_CKPT_KEY] = list(self._dlev)
        return b"WMCK1" + zlib.compress(json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8"), 6)

    def restore(self, blob: bytes) -> None:
        self._verify_components()
        d = json.loads(zlib.decompress(blob[5:]))
        lev = d.pop(_CKPT_KEY, None)
        if lev is None:
            raise ValueError("this checkpoint carries no dose-range level state: it was not written by a "
                             "dose-range env. Restoring it here would reset the dose ladder silently.")
        if not (len(lev) == 2 and 0 <= lev[0] < self._dose.n_basal and 0 <= lev[1] < self._dose.n_meal):
            raise ValueError(f"dose-range levels {lev} outside this profile's ladder")
        super().restore(b"WMCK1" + zlib.compress(json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8"), 6))
        self._dlev = (int(lev[0]), int(lev[1]))

    def fork(self):
        e = type(self)(components=self._components, _allow_unwired_hooks=self._allow_unwired,
                       dose_range=self._dose, engine=self.engine, sensor_params=self.sensor_params,
                       start_hour=self._start_min / 60.0, warmup_hours=self._warm_min / 60.0,
                       n_substeps=self._n_sub, evaluator_mode=self._evaluator_mode)
        e.restore(self.checkpoint())
        return e

    def component_manifest(self) -> dict:
        m = super().component_manifest()
        m["dose_range"] = self._dose.describe()
        m["is_candidate_a_equivalent"] = False
        return m


class DoseRangeUnifiedWorldEnv(_DoseRangeMixin, UnifiedWorldEnv):
    pass


class DoseRangeUnifiedT0QEnv(_DoseRangeMixin, UnifiedT0QEnv):
    pass


def build_env(t0q: bool, components, dose_range, **kw):
    cls = DoseRangeUnifiedT0QEnv if t0q else DoseRangeUnifiedWorldEnv
    return cls(components=components, dose_range=dose_range, **kw)
