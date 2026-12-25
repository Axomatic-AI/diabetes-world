"""``DiabetesWorld``: the public environment, a thin layer over the engine's ``Case``."""
from __future__ import annotations

import contextlib
import copy
import json
import os
import platform
import random
import sys
from typing import Any, Iterable, Iterator, Mapping, Sequence

import numpy

from diabetesworld import _engine, cases
from diabetesworld.errors import (DiabetesWorldError, EpisodeOver, InvalidAction, NoMatchingPatient, NotAvailable,
                                  UnknownPatient)
from diabetesworld.types import Action, EpisodeStatus, PatientInfo, StepResult

TRAJECTORY_SCHEMA = "diabetesworld.trajectory.1"
_ERROR_TYPES = {"action_not_named": InvalidAction, "episode_over": EpisodeOver, "out_of_scope": EpisodeOver,
                "unknown_case": UnknownPatient}


@contextlib.contextmanager
def _translated(cases_dir: Any = None) -> Iterator[None]:
    """Engine refusals become DiabetesWorldError subclasses, keeping the engine's code string."""
    try:
        yield
    except _engine.REFUSALS as e:
        message = _engine.product_message(e.code, getattr(e, "reason", str(e)), cases_dir)
        raise _ERROR_TYPES.get(e.code, NotAvailable)(e.code, message) from None


def _name(action: Action | str) -> str:
    if isinstance(action, Action):
        return action.value
    if isinstance(action, str) and action in _engine.ACTIONS:
        return str(action)
    raise InvalidAction("action_not_named", f"actions are {list(_engine.ACTIONS)} (or Action members), got {action!r}")


def _plain(x: Any) -> Any:
    """A detached, JSON-serialisable copy (numpy scalars become Python numbers)."""
    return json.loads(json.dumps(x, allow_nan=False, default=lambda v: v.item()))


class DiabetesWorld:
    """One episode at a time on a stored synthetic patient: 28 decisions, 12 hours apart.

    ``seed`` only drives the random choice of a patient. The episode itself is determined by the stored patient,
    the actions and the optional ``reset`` overrides.

    ``cases_dir`` names another case library (default: $DIABETESWORLD_CASES_DIR, else the packaged one). Nothing is
    written to disk. An environment cannot be copied or pickled: branch it with ``fork()``, carry it elsewhere with
    ``export_trajectory()`` and ``replay()``, and give each process its own environment.
    """

    #: set on an environment returned by replay() of a trajectory; None otherwise
    replay_result: dict | None = None

    def __init__(self, seed: int | None = None, cases_dir: str | os.PathLike | None = None):
        self._cases_dir = cases.resolve_dir(cases_dir)
        self._rng = random.Random(seed)
        self._case: Any = None
        self._pid: str | None = None
        self._options: dict[str, Any] = {}
        self._closed = False
        self._new_episode()

    def _new_episode(self) -> None:
        self._last: Any = None          # engine Status of the latest step
        self._steps: list[dict] = []
        self._initial: dict | None = None
        self._dx: str | None = None

    # ---- patients -------------------------------------------------------------------------
    def list_patients(self, **filters: str | None) -> list[PatientInfo]:
        """Filters: task, age_band, sex, bmi_band, scenario, tag. An unknown filter raises ValueError."""
        return cases.patients(self._cases_dir, **filters)

    def random_patient(self, **filters: str | None) -> PatientInfo:
        found = cases.patients(self._cases_dir, **filters)
        if not found:
            wanted = {k: v for k, v in filters.items() if v is not None}
            raise NoMatchingPatient("no_matching_patient", f"no stored patient matches {wanted}; "
                                    f"available values: {cases.available_values(self._cases_dir)}")
        return self._rng.choice(found)

    # ---- episode --------------------------------------------------------------------------
    def reset(self, patient_id: str | None = None, *, seed: int | None = None, scenario: str | None = None,
              profile: str | None = None, engine: str | None = None) -> dict | None:
        """Start an episode. Returns the first observation, or None while a diagnosis is still required.

        ``seed`` changes the episode randomness (never the patient). ``scenario``/``profile`` apply a challenge
        scenario ("standard", "challenge-a", "challenge-b") and are offered for management-only cases.
        Advanced: engine registry ids (S01-S12) are accepted as ``scenario`` too.
        """
        self._check_open()
        if patient_id is None:
            patient_id = self.random_patient().id
        if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool) or seed < 0):
            raise DiabetesWorldError("bad_seed", f"seed must be a non-negative integer, got {seed!r}")
        for name, value in (("scenario", scenario), ("profile", profile), ("engine", engine)):
            if value is not None and not isinstance(value, str):
                raise TypeError(f"{name} must be a string or None, got {type(value).__name__}")
        options = {k: v for k, v in (("seed", seed), ("scenario", scenario), ("profile", profile),
                                     ("engine", engine)) if v is not None}
        if (scenario is not None or profile is not None) and \
                cases.load(patient_id, self._cases_dir)["public"]["task"] != "management_only":
            raise NotAvailable("scenario_not_offered", "scenario and profile apply to management-only cases")
        with _translated(self._cases_dir):
            try:
                case = _engine.open_case(patient_id, cases_dir=self._cases_dir, **options)
            except (DiabetesWorldError, *_engine.REFUSALS):
                raise
            except Exception as e:      # only a hand-made library can get here
                raise DiabetesWorldError("case_invalid", f"{patient_id}: the stored patient cannot be opened "
                                         f"({type(e).__name__})") from e
        if scenario is not None:      # recorded under the public label when there is one
            options["scenario"] = next((k for k, v in cases.scenario_labels(self._cases_dir).items() if v == scenario), scenario)
        self._case, self._pid, self._options = case, patient_id, options
        self._new_episode()
        self._initial = self.observation
        return copy.deepcopy(self._initial)

    def _check_open(self) -> None:
        if self._closed:
            raise NotAvailable("closed", "this environment is closed")

    def _live(self) -> Any:
        self._check_open()
        if self._case is None:
            raise NotAvailable("no_episode", "call reset() first")
        return self._case

    @property
    def patient_id(self) -> str | None:
        return self._pid

    def patient_report(self) -> dict:
        """The doctor's view of the patient: chart, requestable labs and the current observation."""
        with _translated(self._cases_dir):
            return self._live().doctor_report()

    @property
    def observation(self) -> dict | None:
        if self._case is None or self._closed:
            return None
        return self.patient_report().get("current")

    @property
    def status(self) -> EpisodeStatus:
        case = self._live()
        report = self.patient_report()
        st, turn = self._last, len(self._steps)
        if st is not None and st.is_terminal:
            phase, reason, truncated = "finished", st.terminal_reason, st.truncated
        elif report.get("scope_status") is not None:     # diagnosis recorded on a case with no management part
            phase, truncated = "finished", False
            reason = case.export_trajectory()["terminal_reason"]
        else:
            assessing = report["task"] == "diagnosis_then_management" and self._dx is None
            phase, reason, truncated = ("assessment" if assessing else "management"), None, False
        remaining = st.turns_remaining if st is not None else (0 if phase == "finished" else _engine.N_DECISIONS)
        return EpisodeStatus(
            phase=phase, turn=turn, turns_remaining=remaining, terminated=phase == "finished" and not truncated,
            truncated=truncated, terminal_reason=reason,
            requested_action=getattr(st, "requested_action", None), applied_status=getattr(st, "applied_status", None),
            cap_hit=bool(getattr(st, "cap_hit", False)), action_note=getattr(st, "action_note", None))

    @property
    def done(self) -> bool:
        return self._case is not None and not self._closed and self.status.phase == "finished"

    # ---- assessment -----------------------------------------------------------------------
    def available_labs(self) -> list[str]:
        return list(self.patient_report()["requestable_labs"])

    def request_lab(self, name: str) -> dict:
        with _translated(self._cases_dir):
            return self._live().request_lab(name)

    def submit_diagnosis(self, label: str) -> dict:
        """Record the diagnosis once (for example "type_1", "type_2", "prediabetes", "no_diabetes")."""
        case = self._live()
        if not isinstance(label, str) or not label.strip():
            raise NotAvailable("diagnosis_empty", "submit a non-empty diagnosis label; nothing was recorded")
        with _translated(self._cases_dir):
            answer = case.submit_diagnosis(label)
        self._dx = label
        self._initial = self.observation
        return answer

    def diagnosis_feedback(self) -> dict:
        """The stored reference class, only after a diagnosis was recorded. ``match`` is exact string equality."""
        case = self._live()
        if self._dx is None:
            raise NotAvailable("no_diagnosis_recorded", "feedback is given only after submit_diagnosis()")
        return {"submitted": self._dx, "reference_class": case._class, "match": self._dx == case._class,
                "proxy_label": bool(case._drawn.envelope.get("proxy"))}

    # ---- management -----------------------------------------------------------------------
    def available_actions(self) -> list[Action]:
        """All five actions while a step is possible, else []. observation["available_actions"] says which of
        them would change anything."""
        if self._case is None or self._closed or self.status.phase != "management":
            return []
        return list(Action)

    def step(self, action: Action | str) -> StepResult:
        case = self._live()
        name = _name(action)
        if self.done:
            raise EpisodeOver("episode_over", "the episode has ended; call reset()")
        with _translated(self._cases_dir):
            observation, st = case.advance(name)
        self._last = st
        self._steps.append({"turn": st.turn, "requested_action": name, "applied_status": st.applied_status,
                            "cap_hit": st.cap_hit, "action_note": st.action_note,
                            "observation": copy.deepcopy(observation)})
        status = self.status
        return StepResult(observation=observation, terminated=status.terminated, truncated=status.truncated,
                          status=status, info={"patient_id": self._pid, "action_record": st.action_record})

    # ---- branching and replay -------------------------------------------------------------
    def fork(self) -> "DiabetesWorld":
        """An independent copy at the current decision. Both see the same future events."""
        case = self._live()
        if self.status.phase == "assessment":    # the same refusal for every case
            raise NotAvailable("diagnosis_required", "submit_diagnosis() before forking a diagnosis case")
        with _translated(self._cases_dir):
            branch = case.fork()
        other = DiabetesWorld(cases_dir=self._cases_dir)
        other._rng.setstate(self._rng.getstate())
        other._case, other._pid, other._options = branch, self._pid, dict(self._options)
        other._last, other._dx = self._last, self._dx
        other._steps, other._initial = copy.deepcopy(self._steps), copy.deepcopy(self._initial)
        return other

    def compare(self, branches: Mapping[str, Sequence[Action | str]]) -> dict:
        """Play each named action sequence on its own fork of the current state; this environment is unchanged."""
        here = self.status
        if not isinstance(branches, Mapping):
            raise TypeError(f"compare() takes a mapping {{name: [actions]}}, got {type(branches).__name__}")
        for key, actions in branches.items():
            if isinstance(actions, (str, Mapping)) or not isinstance(actions, Iterable):
                raise TypeError(f"compare(): branch {key!r} must be a list of actions, got {type(actions).__name__}")
        if here.phase == "finished":
            raise EpisodeOver("episode_over", "the episode has ended; compare() needs a decision still to take")
        plan = {key: [_name(a) for a in actions] for key, actions in branches.items()}
        for key, names in plan.items():
            if len(names) > here.turns_remaining:
                raise InvalidAction("too_many_actions", f"branch {key!r} has {len(names)} actions but only "
                                    f"{here.turns_remaining} decisions remain; call reset() to compare "
                                    "full-episode plans")
        out = {}
        for key, names in plan.items():
            branch = self.fork()
            for n in names:
                if branch.done:
                    break
                branch.step(n)
            end, traj = branch.status, branch.export_trajectory()
            out[key] = {"actions": traj["actions"][here.turn:], "turn": end.turn, "terminated": end.terminated,
                        "truncated": end.truncated, "terminal_reason": end.terminal_reason,
                        "final_observation": branch.observation, "metrics": traj["metrics"],
                        "trajectory_sha": traj.get("trajectory_sha")}
        return out

    def replay(self, trajectory_or_actions: Mapping | Sequence[Action | str]) -> "DiabetesWorld":
        """A new environment that has repeated the recorded choices.

        Takes an exported trajectory, or a list of actions applied to the current patient (with its reset options,
        labs and diagnosis). For a trajectory, ``replay_result`` of the returned environment says how the replay
        compares: ``identical`` (exact equality, claimed only on the same platform, Python and numpy),
        ``same_platform``, ``max_abs_difference`` over floating point values and ``discrete_differs``. A difference
        is reported, never raised: the last digits of floating point results can differ between platforms.
        """
        if isinstance(trajectory_or_actions, Mapping):
            t = trajectory_or_actions
            pid, options, labs, dx, actions = _recorded(t)
        elif isinstance(trajectory_or_actions, (str, bytes)) or not isinstance(trajectory_or_actions, Iterable):
            raise TypeError("replay() takes an exported trajectory or a list of actions, "
                            f"got {type(trajectory_or_actions).__name__}")
        else:
            labs = self._live().export_trajectory()["labs_requested"]
            pid, options, dx, actions = self._pid, self._options, self._dx, trajectory_or_actions
        names = [_name(a) for a in actions]
        other = DiabetesWorld(cases_dir=self._cases_dir)
        other.reset(pid, **options)
        for lab in labs:
            other.request_lab(lab)
        if dx is not None:
            other.submit_diagnosis(dx)
        for n in names:
            other.step(n)
        if isinstance(trajectory_or_actions, Mapping):
            other.replay_result = _comparison(trajectory_or_actions, other.export_trajectory("hidden" in t))
        return other

    # ---- results --------------------------------------------------------------------------
    def metrics(self, include_hidden: bool = False) -> dict:
        """Glucose summary of the episode so far: of the sensor readings, and with ``include_hidden`` also of the
        simulator's true glucose."""
        return self._result(include_hidden)["metrics"]

    def export_trajectory(self, include_hidden: bool = False) -> dict:
        """Everything needed to analyse or replay the episode. Hidden simulator truth only on request."""
        return _plain(self._result(include_hidden))

    def _result(self, include_hidden: bool) -> dict:
        case = self._live()
        engine_result = case.export_trajectory()
        status = self.status
        # While a diagnosis is pending, the result must look the same for every case.
        seen = status.phase != "assessment" and "observed_cgm_mg_dl" in engine_result
        metrics = {"n_decisions": status.turn, "terminal_reason": status.terminal_reason,
                   "observed_cgm": engine_result["observed_summary"] if seen else {"n": 0}}
        out = {"schema": TRAJECTORY_SCHEMA, "environment_version": _version(), "patient_id": self._pid,
               "task": engine_result["task"], "engine": engine_result["engine"], "reset_options": dict(self._options),
               "labs_requested": engine_result["labs_requested"], "diagnosis_submitted": self._dx,
               "actions": engine_result["actions"], "initial_observation": self._initial, "steps": self._steps,
               "terminated": status.terminated, "truncated": status.truncated,
               "terminal_reason": status.terminal_reason, "metrics": metrics, "runtime": _runtime()}
        if seen:
            out.update(trajectory_sha=engine_result["trajectory_sha"], grid_minutes=engine_result["grid_minutes"],
                       observed_cgm_mg_dl=engine_result["observed_cgm_mg_dl"])
        if include_hidden:
            hidden = {"reference_class": case._class, "patient_fingerprint": engine_result["patient_fingerprint"]}
            if "private_hidden_glucose_mg_dl" in engine_result:
                true = engine_result["private_hidden_glucose_mg_dl"]
                metrics["true_glucose"] = _engine_summary(true)
                hidden.update(true_glucose_mg_dl=true, basal_u=engine_result["basal_U"],
                              bolus_u=engine_result["bolus_U"], meal_g=engine_result["meal_g"])
            out["hidden"] = hidden
        return out

    # ---- lifetime -------------------------------------------------------------------------
    def __reduce__(self):
        raise TypeError("a DiabetesWorld cannot be copied or pickled: use fork() for a branch, or "
                        "export_trajectory() and replay() to repeat it elsewhere")

    def close(self) -> None:
        self._case, self._closed = None, True

    def __enter__(self) -> "DiabetesWorld":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _recorded(t: Mapping) -> tuple:
    """The choices stored in a trajectory, checked."""
    if t.get("schema") != TRAJECTORY_SCHEMA:
        raise DiabetesWorldError("trajectory_schema", f"not a {TRAJECTORY_SCHEMA} trajectory")
    needed = {"patient_id": str, "reset_options": Mapping, "labs_requested": list,
              "diagnosis_submitted": (str, type(None)), "actions": list}
    bad = [k for k, kind in needed.items() if k not in t or not isinstance(t[k], kind)]
    if bad:
        raise DiabetesWorldError("trajectory_incomplete", f"the trajectory lacks usable field(s) {bad}")
    extra = sorted(set(t["reset_options"]) - {"seed", "scenario", "profile", "engine"})
    if extra:
        raise DiabetesWorldError("trajectory_incomplete", f"unknown reset option(s) {extra} in the trajectory")
    return tuple(t[k] if k != "reset_options" else dict(t[k]) for k in needed)


def _runtime() -> dict:
    """What a trajectory was computed on. Exact equality of two results is expected only when these agree."""
    return {"sys_platform": sys.platform, "machine": platform.machine(), "python": platform.python_version(),
            "numpy": numpy.__version__, "package": _version()}


#: the parts of a trajectory that the simulation computes
_COMPUTED = ("actions", "labs_requested", "initial_observation", "steps", "terminated", "truncated", "terminal_reason",
             "metrics", "grid_minutes", "observed_cgm_mg_dl", "hidden")


def _differences(a: Any, b: Any) -> tuple[float, bool]:
    """(largest absolute difference between floating point values, whether anything else differs)."""
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b), False
    if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
        parts = [_differences(a[k], b[k]) for k in a]
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        parts = [_differences(x, y) for x, y in zip(a, b)]
    else:
        return 0.0, type(a) is not type(b) or a != b
    return max((p[0] for p in parts), default=0.0), any(p[1] for p in parts)


def _comparison(recorded: Mapping, replayed: dict) -> dict:
    a = _plain({k: recorded.get(k) for k in _COMPUTED})
    b = _plain({k: replayed.get(k) for k in _COMPUTED})
    largest, discrete = _differences(a, b)
    same_platform = recorded.get("runtime") == replayed["runtime"]
    exact = a == b and recorded.get("trajectory_sha") == replayed.get("trajectory_sha")
    return {"identical": same_platform and exact, "same_platform": same_platform, "max_abs_difference": largest,
            "discrete_differs": discrete}


def _engine_summary(glucose: list[float]) -> dict:
    from wm.v7.report import glucose_summary     # importable once _engine has loaded
    return glucose_summary(glucose)


def _version() -> str:
    from diabetesworld import __version__
    return __version__
