from __future__ import annotations

import math
import sys
from pathlib import Path

_REL = Path(__file__).resolve().parents[2]
if str(_REL) not in sys.path:
    sys.path.insert(0, str(_REL))

from wm.candidate_b.drive import FLUX_V5_ARTIFACT, FLUX_V6_ARTIFACT, FLUX_VERSION_V5, FLUX_VERSION_V6
from wm.candidate_b.unified import Component
from wm.t0q_init.init import _THETA_KEYS

MEAL_KEYS = ("kgri", "kempt")


class MealAbsorptionScale(Component):
    name = "meal_absorption_scale"
    hook = "apply_patient"
    artifact_key = None

    def __init__(self, artifact: Path | None = None, *, overrides: dict | None = None):
        super().__init__(artifact or FLUX_V5_ARTIFACT)
        if not self.available():
            raise FileNotFoundError(f"{self.name}: artifact {self._artifact} is missing; refusing to fall back")
        d = self.load()
        if d.get("version") not in (FLUX_VERSION_V5, FLUX_VERSION_V6):
            raise ValueError(f"{self.name}: artifact version {d.get('version')!r} is not {FLUX_VERSION_V5} or {FLUX_VERSION_V6}")
        if "meal_absorption" not in d:
            raise ValueError(f"{self.name}: artifact lacks 'meal_absorption'")
        m = dict(d["meal_absorption"])
        m.update({k: v for k, v in (overrides or {}).items() if k in m})
        self.overrides = dict(overrides or {})
        s = m.get("stomach_rate_scale")
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s) or s <= 0:
            raise ValueError(f"{self.name}: invalid stomach_rate_scale={s!r}")
        rng = m.get("documented_range_per_min")
        if not isinstance(rng, dict) or set(rng) != set(MEAL_KEYS):
            raise ValueError(f"{self.name}: documented_range_per_min must list exactly {MEAL_KEYS}")
        for k, (lo, hi) in rng.items():
            if not (isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and 0 < lo < hi):
                raise ValueError(f"{self.name}: invalid documented range for {k}: {(lo, hi)!r}")
        assert not set(MEAL_KEYS) & set(_THETA_KEYS), "meal absorption must not touch a stamped T0Q key"
        self._scale = float(s)
        self._range = {k: (float(v[0]), float(v[1])) for k, v in rng.items()}

    def identity(self) -> dict:
        return {"digest": self.digest(), "overrides": self.overrides}

    def describe(self) -> dict:
        d = super().describe()
        d["provenance"] = self.load().get("provenance")
        d["overrides"] = self.overrides
        d["stomach_rate_scale"] = self._scale
        return d

    def apply_patient(self, patient, rng=None, **kw):
        theta = getattr(patient, "theta", None)
        if not isinstance(theta, dict):
            raise TypeError(f"{self.name}: expected patient.theta to be a dict")
        before, after = {}, {}
        for k in MEAL_KEYS:
            v = float(theta[k]) * self._scale
            lo, hi = self._range[k]
            if not (lo <= v <= hi):
                raise ValueError(f"{self.name}: {k} {theta[k]!r} x {self._scale} = {v:.6g} is outside the documented "
                                 f"range {lo}..{hi} 1/min (physiology/PARAMETERS.csv); refusing, not clipping")
            before[k], after[k] = float(theta[k]), v
        theta.update(after)
        prov = getattr(patient, "provenance", None)
        if isinstance(prov, dict):
            prov[self.name] = {"applied": True, "scale": self._scale, "before": before, "after": after,
                               "status": self.status(), "digest": self.digest(),
                               "claim": "population-level slower gastric chain; NOT a per-patient or identified quantity"}
        return patient


class AbsorptionRateRevision(Component):
    name = "absorption_rate_revision"
    hook = "apply_observation"
    artifact_key = None
    REVISION_ID = "wm.candidate_b.absorption_rate_revision.v1"

    def __init__(self, artifact: Path | None = None, *, overrides: dict | None = None):
        super().__init__(artifact or FLUX_V6_ARTIFACT)
        if not self.available():
            raise FileNotFoundError(f"{self.name}: artifact {self._artifact} is missing; refusing to fall back")
        d = self.load()
        if d.get("version") != FLUX_VERSION_V6:
            raise ValueError(f"{self.name}: artifact version {d.get('version')!r} is not {FLUX_VERSION_V6}")
        if "absorption_revision" not in d:
            raise ValueError(f"{self.name}: artifact lacks 'absorption_revision'")
        m = dict(d["absorption_revision"])
        m.update({k: v for k, v in (overrides or {}).items() if k in m})
        self.overrides = dict(overrides or {})
        s = m.get("kabs_scale")
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s) or s <= 0:
            raise ValueError(f"{self.name}: invalid kabs_scale={s!r}")
        rng = m.get("documented_range_per_min")
        if not isinstance(rng, dict) or set(rng) != {"kabs"}:
            raise ValueError(f"{self.name}: documented_range_per_min must list exactly kabs")
        lo, hi = rng["kabs"]
        if not (isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and 0 < lo < hi):
            raise ValueError(f"{self.name}: invalid documented range for kabs: {(lo, hi)!r}")
        if m.get("owner_ruling") != "N5":
            raise ValueError(f"{self.name}: absorption_revision.owner_ruling must be 'N5'")
        self._scale = float(s)
        self._range = (float(lo), float(hi))

    def identity(self) -> dict:
        return {"digest": self.digest(), "overrides": self.overrides}

    def describe(self) -> dict:
        d = super().describe()
        d["provenance"] = self.load().get("provenance")
        d["overrides"] = self.overrides
        d["kabs_scale"] = self._scale
        d["revises_stamped_parameter"] = "kabs"
        d["owner_ruling"] = "N5"
        return d

    def apply_observation(self, env):
        import dataclasses
        theta = env._patient.theta
        stamped = float(theta["kabs"])
        revised = stamped * self._scale
        lo, hi = self._range
        if not (lo <= revised <= hi):
            raise ValueError(f"{self.name}: kabs {stamped!r} x {self._scale} = {revised:.6g} is outside the documented "
                             f"range {lo}..{hi} 1/min (physiology/PARAMETERS.csv); refusing, not clipping")
        env._params0 = dataclasses.replace(env._params0, kabs=revised)
        prov = env._patient.provenance
        base = str(prov["kabs"]).split("+")[0]
        prov["kabs"] = f"{base}+revised_by:{self.REVISION_ID}"
        prov[self.name] = {"applied": True, "revision": self.REVISION_ID, "owner_ruling": "N5", "scale": self._scale,
                           "kabs_stamped": stamped, "kabs_revised": revised, "status": self.status(),
                           "digest": self.digest(),
                           "claim": "population-level revision of a T0Q-stamped parameter AFTER initialisation; "
                                    "NOT per-patient and NOT identified from real data"}
