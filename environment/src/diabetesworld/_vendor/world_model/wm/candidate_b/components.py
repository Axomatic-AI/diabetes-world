from __future__ import annotations

import math
import sys
from pathlib import Path

_REL = Path(__file__).resolve().parents[2]
if str(_REL) not in sys.path:
    sys.path.insert(0, str(_REL))

from wm.candidate_b.unified import ARTIFACTS, Component

SEED_PROVENANCE = "world_seed"


class DeclinedComponent(Component):
    DECLINED = ("DO_NOT_ENABLE_BY_DEFAULT", "DO_NOT_ENABLE", "DECLINED")
    DECLINED_MARKERS = ("NOT_BETTER_THAN", "UNSUPPORTED", "NOT_SUPPORTED")

    def recommendation(self) -> str:
        d = self.load() or {}
        explicit = str(d.get("recommendation") or "")
        if explicit:
            return explicit
        statuses = [str(d.get("status") or "")]
        for c in (d.get("components") or {}).values():
            if isinstance(c, dict):
                statuses.append(str(c.get("status") or ""))
        for st in statuses:
            if any(m in st.upper() for m in self.DECLINED_MARKERS):
                return f"DO_NOT_ENABLE_BY_DEFAULT (from status: {st})"
        return ""

    def enabled_by_default(self) -> bool:
        rec = self.recommendation().upper()
        return not any(flag in rec for flag in self.DECLINED)

    def describe(self) -> dict:
        d = super().describe()
        d["recommendation"] = self.recommendation()
        d["enabled_by_default"] = self.enabled_by_default()
        return d


class ResidualCorrection(DeclinedComponent):
    name = "residual_correction"
    hook = "correct_interval"
    artifact_key = "residual"

    def correct_interval(self, ctx):
        raise RuntimeError(
            f"{self.name} is registered but declined by its own lane "
            f"({self.recommendation()}); it is not wired into the stepping path. Enable it only "
            "behind an explicit experiment, never by default.")


class BehaviourEvents(DeclinedComponent):
    name = "behaviour_events"
    hook = "apply_patient"
    artifact_key = "behaviour"

    def apply_patient(self, patient, rng=None, **kw):
        raise RuntimeError(
            f"{self.name} is registered but not enabled by default ({self.recommendation()}). "
            "B5's fitted-behaviour env is not part of this repository.")


class PersonalisedBaseline(Component):
    name = "personalised_baseline_gb"
    hook = "apply_patient"
    artifact_key = "personalise"

    GB_MIN_MGDL = 60.0
    GB_MAX_MGDL = 300.0

    NO_COVARIATE_POLICIES = ("population_constant", "keep_builder")

    def __init__(self, artifact: Path | None = None, *, posteriors: dict | None = None,
                 no_covariate_policy: str = "population_constant"):
        super().__init__(artifact)
        if no_covariate_policy not in self.NO_COVARIATE_POLICIES:
            raise ValueError(f"no_covariate_policy must be one of {self.NO_COVARIATE_POLICIES}")
        self._posteriors = posteriors or {}
        self.no_covariate_policy = no_covariate_policy

    def has_covariates(self, attributes: dict | None = None, patient_key: str | None = None) -> bool:
        if patient_key and patient_key in self._posteriors:
            return True
        kept = list(((self.load() or {}).get("attribute_model") or {}).get("kept") or [])
        attrs = attributes or {}
        return bool(kept) and all(k in attrs and attrs[k] is not None for k in kept)

    def _population_gb(self) -> float | None:
        pop = (self.load() or {}).get("population", {})
        v = pop.get("engine_gb_mean_mg_dl")
        return float(v) if v is not None else None

    def predict_gb(self, attributes: dict | None = None, patient_key: str | None = None) -> float | None:
        d = self.load()
        if not d:
            return None
        if patient_key and patient_key in self._posteriors:
            return self._clip(float(self._posteriors[patient_key]))

        am = d.get("attribute_model") or {}
        kept = list(am.get("kept") or [])
        attrs = attributes or {}
        if kept and all(k in attrs and attrs[k] is not None for k in kept):
            z = float(am.get("intercept", 0.0))
            means, sds, coefs = am.get("means", {}), am.get("sds", {}), am.get("coef", [])
            for i, k in enumerate(kept):
                sd = float(sds.get(k) or 0.0)
                if sd <= 0 or i >= len(coefs):
                    continue
                z += float(coefs[i]) * ((float(attrs[k]) - float(means.get(k, 0.0))) / sd)
            offset = float(((d.get("population") or {}).get("engine_gb_offset_log") or {}).get("value", 0.0))
            return self._clip(math.exp(z + offset))
        return self._population_gb()

    def _clip(self, g: float) -> float:
        if not math.isfinite(g):
            raise ValueError(f"{self.name}: produced a non-finite Gb ({g!r})")
        return min(max(g, self.GB_MIN_MGDL), self.GB_MAX_MGDL)

    def apply_patient(self, patient, rng=None, *, attributes=None, patient_key=None):
        if not self.available():
            return patient
        theta = getattr(patient, "theta", None)
        if not isinstance(theta, dict):
            raise TypeError(f"{self.name}: expected patient.theta to be a dict, got {type(theta).__name__}")

        gb_origin = str((getattr(patient, "provenance", {}) or {}).get("Gb", ""))
        seed_supplied = theta.get("Gb") is not None and SEED_PROVENANCE in gb_origin
        if seed_supplied:
            prov = getattr(patient, "provenance", None)
            if isinstance(prov, dict):
                prov[self.name] = {"applied": False,
                                   "reason": f"seed already supplied Gb (provenance={gb_origin!r}); "
                                             "not re-shrunk, see docstring",
                                   "status": self.status(), "digest": self.digest()}
            return patient

        if self.no_covariate_policy == "keep_builder" and not self.has_covariates(attributes, patient_key):
            prov = getattr(patient, "provenance", None)
            if isinstance(prov, dict):
                prov[self.name] = {"applied": False, "effective": False,
                                   "reason": "no usable covariates; builder Gb kept (no_covariate_policy=keep_builder)",
                                   "Gb_kept": theta.get("Gb"), "status": self.status(), "digest": self.digest()}
            return patient

        gb = self.predict_gb(attributes=attributes, patient_key=patient_key)
        if gb is None:
            return patient
        before = theta.get("Gb")
        theta["Gb"] = float(gb)
        prov = getattr(patient, "provenance", None)
        if isinstance(prov, dict):
            prov[self.name] = {
                "applied": True, "Gb_before": before, "Gb_after": float(gb),
                "source": ("posterior" if patient_key and patient_key in self._posteriors
                           else "attribute_model" if attributes else "population"),
                "status": self.status(), "digest": self.digest(),
                "no_covariate_policy": self.no_covariate_policy,
                "claim": "mean-level personalisation; NOT a calibrated physiology claim",
            }
        return patient


class EmpiricalObservation(Component):
    name = "empirical_observation_sensor"
    hook = "apply_observation"
    artifact_key = "sensor"

    def __init__(self, artifact: Path | None = None, *, profile: str | None = None):
        super().__init__(artifact)
        self._profile = profile
        self._params = None
        if self.available():
            from wm.sensor_b.model import EmpiricalSensorParams
            self._params = (EmpiricalSensorParams.from_artifact(self._profile) if self._profile
                            else EmpiricalSensorParams.from_artifact())

    def params(self):
        return self._params

    def identity(self) -> dict:
        p = self.params()
        if p is None:
            return {}
        return {"profile": getattr(p, "profile", None),
                "artifact_digest": getattr(p, "artifact_digest", None),
                "params_digest": self.digest()}

    def apply_observation(self, env):
        if not self.available():
            return
        from wm.env.env import SENSOR_SESSION_DAY
        from wm.sensor_b.model import EmpiricalCGMSensor
        env._sensor = EmpiricalCGMSensor(self.params())
        sg = env.rng.fresh("sensor", SENSOR_SESSION_DAY, 0)
        env._sensor.start_session(float(sg.standard_normal()), float(sg.standard_normal()))


from wm.candidate_b.drive import FluxDisturbance

REGISTRY = {"personalise": PersonalisedBaseline, "sensor": EmpiricalObservation,
            "residual": ResidualCorrection, "behaviour": BehaviourEvents, "flux": FluxDisturbance}


def registered(explicit: dict | None = None) -> list[Component]:
    out = []
    for key, cls in REGISTRY.items():
        if (explicit or {}).get(key) is not None:
            out.append(explicit[key])
        elif ARTIFACTS.get(key) and ARTIFACTS[key].exists():
            c = cls()
            if hasattr(c, "enabled_by_default") and not c.enabled_by_default():
                continue
            out.append(c)
    return out


def reset_from_t0q(env, patient: dict, *, seed: int = 11, attributes: dict | None = None):
    from wm.t0q_init.init import NonCanonicalPathError, T0QEnv, initialise_patient
    if not isinstance(env, T0QEnv):
        raise NonCanonicalPathError(
            f"reset_from_t0q needs a T0Q-capable env (UnifiedT0QEnv), got {type(env).__name__}; a plain "
            "env would skip the world-seed stamp verification and checkpoint stamping")
    opts = {"t0q_patient": initialise_patient(patient["seed"], patient["receipt"])}
    if attributes:
        opts["patient_attributes"] = dict(attributes)
    return env.reset(seed=seed, options=opts)
