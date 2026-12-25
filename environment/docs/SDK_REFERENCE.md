# SDK reference

```python
from diabetesworld import (DiabetesWorld, run_episodes, Action, PatientInfo, StepResult, EpisodeStatus,
                           DiabetesWorldError, InvalidAction, EpisodeOver, NoMatchingPatient, UnknownPatient,
                           NotAvailable, schema, __version__)
```

One `DiabetesWorld` object holds one episode at a time. Nothing in the package opens a network connection, except the
`playground` command, which listens on the address you give it. Python code blocks on this page are run by `tests/examples/test_docs_snippets.py`; a block marked `<!-- fragment -->` is not. **Every patient is synthetic. Nothing here is medical advice.**

This page is checked against the code by `tests/examples/test_sdk_reference.py`: every heading below must equal the real signature.

## Lifecycle

    env = DiabetesWorld()
    obs = env.reset(patient_id)            # management case: first observation
    result = env.step(action)              # repeat until env.done (28 decisions)
    env.metrics(); env.export_trajectory()

A diagnosis case needs `submit_diagnosis` first; until then `reset` returns `None` and `step` is refused.

## `DiabetesWorld`

#### `DiabetesWorld(seed=None, cases_dir=None)`

Creates the environment. `cases_dir` names another case library (a folder with a `MANIFEST.json`); the default is the one in the package, or
the folder in the variable `DIABETESWORLD_CASES_DIR`. `seed` drives only the random choice of a patient (`random_patient`, and `reset()` with no id). The episode is
fixed by the stored patient, the actions and the `reset` options. Also a context manager (`with DiabetesWorld() as env:`).

### Patients

#### `list_patients(**filters)`

Returns `list[PatientInfo]`, in id order. Filters: `task`, `age_band`, `sex`, `bmi_band`, `scenario`, `tag`. A filter set to `None` is
ignored. An unknown filter raises `ValueError`. No match returns `[]`. Values and counts: [CASE_LIBRARY.md](CASE_LIBRARY.md).

#### `random_patient(**filters)`

One `PatientInfo`, chosen with the environment seed among the matches. No match raises `NoMatchingPatient` (`no_matching_patient`); the
message lists the available values.

### Episode

#### `reset(patient_id=None, *, seed=None, scenario=None, profile=None, engine=None)`

Starts a new episode on a stored patient and returns the first observation (a `dict`, see [ENVIRONMENT_SPEC.md](ENVIRONMENT_SPEC.md)
section 5), or `None` when a diagnosis must be recorded first or the case has no management part.

| Argument | Meaning |
|---|---|
| `patient_id` | A case id such as `dw-t1d-001`. `None` picks a random case |
| `seed` | Non-negative integer. Replaces the episode seed (meals and noise). The patient does not change. Default: the seed stored with the case |
| `scenario` | A public label (`standard`, `challenge-a`, `challenge-b`; see [CASE_LIBRARY.md](CASE_LIBRARY.md)) or, as an advanced input for researchers, an engine scenario id (`S01` to `S12`) to apply to a management case. Implies profile `CHALLENGE`. Provisional scenarios run because you named them. A patient must be eligible |
| `profile` | `REALISTIC` or `CHALLENGE`. `CHALLENGE` needs a scenario |
| `engine` | An engine name. Leave it unset: the default is the supported one. Other engines are experimental |

Errors: `UnknownPatient` (`unknown_patient`), `DiabetesWorldError` (`bad_seed`), `NotAvailable` for `scenario_not_offered` (scenario or
profile on a diagnosis case), `unknown_engine`, `unknown_scenario`, `patient_ineligible`, `CHALLENGE_NEEDS_SCENARIO` and `closed`. All codes: see Errors below.

#### `patient_report()`

`dict`: the doctor's view of the patient (section 6 of the specification): `task`, `diagnosis_status`, `baseline`, `requestable_labs`,
`labs_returned`, `decisions_total`, `decision_interval_hours`, `allowed_actions`, and `current` (the observation) when management
can start. Meals and insulin boluses are not in the report or in any observation; they are in the hidden part of `export_trajectory(include_hidden=True)`. Works after `reset`, also while a diagnosis is pending. Error: `NotAvailable` (`no_episode`) before `reset`.

#### `patient_id`

Property. The id of the current case, or `None`.

#### `observation`

Property. The current observation `dict`, or `None` (no episode, closed, or diagnosis pending). After `submit_diagnosis` on a case that continues,
the first observation is `env.observation`: `submit_diagnosis` itself returns only the record shown below.

#### `status`

Property. An `EpisodeStatus`. Error: `NotAvailable` (`no_episode`) before `reset`.

#### `done`

Property. `True` when the episode has finished (28 decisions, a numerical truncation, or a diagnosis-only case after its diagnosis).

### Assessment (diagnosis task)

#### `available_labs()`

`list[str]` of requestable laboratory names (`["hba1c_percent"]`); empty when none can be requested.

#### `request_lab(name)`

Returns a `dict` with `name`, `available`, `value`, `unit`, `note` and `basis` (and the `estimated` flags). No time passes. Errors, all
`NotAvailable`: `lab_not_requestable`, `labs_closed` (after the diagnosis), `labs_not_requestable` (management case).

#### `submit_diagnosis(label)`

Records one diagnosis (for example `"type_1"`, `"type_2"`, `"prediabetes"`, `"no_diabetes"`) and returns
`{"recorded": True, "advances_time": False, "scope_status": ...}`. `scope_status` is `assessment_only_out_of_scope` when the case has no
management part, and `None` when management follows. In the Python interface a wrong diagnosis still lets management start (the engine only
records it); the browser playground asks you to try again. Errors, all `NotAvailable`: `diagnosis_empty`, `diagnosis_already_submitted`, `diagnosis_not_requested` (management case).

#### `diagnosis_feedback()`

`dict` with `submitted`, `reference_class`, `match` (exact string equality) and `proxy_label`. Only after a diagnosis was recorded
(`NotAvailable`, `no_diagnosis_recorded`). Labels are compared as plain strings: the reference classes are `type_1`, `type_2`,
`prediabetes` and `no_diabetes`.

### Management

#### `available_actions()`

`list[Action]`: all five actions while a decision can be taken, otherwise `[]`. Which of them would change the setting is in
`observation["available_actions"]`.

#### `step(action)`

Applies one action and simulates 12 hours. `action` is an `Action` member or its exact name. Returns a `StepResult`. Errors:
`InvalidAction` (`action_not_named`), `EpisodeOver` (`episode_over`, `out_of_scope`), `NotAvailable` (`diagnosis_required`,
`no_episode`). A request at a limit is not an error: see `status.applied_status == "NO_EFFECT"`.

#### `fork()`

A new `DiabetesWorld` that is an independent copy at the current decision, with the same future meals and sensor noise. Error:
`NotAvailable` (`diagnosis_required` for a diagnosis case still pending; `cannot_fork` for a finished episode).

#### `compare(branches)`

`branches` maps a name to a list of actions. Each list is played on its own fork of the current state; this environment does not move.
Returns `{name: {"actions", "turn", "terminated", "truncated", "terminal_reason", "final_observation", "metrics", "trajectory_sha"}}`.
Errors: `InvalidAction` (`too_many_actions` when a list is longer than the decisions left, or `action_not_named`), `EpisodeOver`.

#### `replay(trajectory_or_actions)`

Returns a new `DiabetesWorld` that repeated the recorded choices. Give an exported trajectory (the whole run is repeated, and
`replay_result` is set), or a list of actions to apply on the current patient with the same reset options, labs and diagnosis. For a
trajectory, `replay_result` is `{"identical", "same_platform", "max_abs_difference", "discrete_differs"}`. A difference is reported, not
raised. Error: `DiabetesWorldError` (`trajectory_schema`).

#### `replay_result`

Attribute, `None` unless set by `replay` of a trajectory.

### Results

#### `metrics(include_hidden=False)`

`{"n_decisions", "terminal_reason", "observed_cgm"}`: the glucose summary of the sensor readings so far (`n`, `mean_mg_dl`, `sd_mg_dl`,
`tir_70_180`, `tbr_lt70`, `tbr_lt54`, `tar_gt180`, `tar_gt250`, `min_mg_dl`, `max_mg_dl`; just `{"n": 0}` before any reading). With
`include_hidden=True` it adds `true_glucose`, the same summary over the simulator's true glucose. No reward is defined: build one from
these measures.

#### `export_trajectory(include_hidden=False)`

A JSON-serialisable `dict`, schema `diabetesworld.trajectory.1`. Contents and the hidden part: [ENVIRONMENT_SPEC.md](ENVIRONMENT_SPEC.md)
section 12.2. Never give the hidden part to the agent under test.

#### `close()`

Releases the episode. Later calls raise `NotAvailable` (`closed`).

### Copying, pickling, processes

`copy.copy`, `copy.deepcopy` and `pickle` of a `DiabetesWorld` are refused with `TypeError`. Use `fork()` for a branch and `replay()` with an
exported trajectory to rebuild an episode elsewhere. For multiprocessing, create one `DiabetesWorld` per process (for example inside the
worker function) and send only ids, actions and exported trajectories between processes.

## `run_episodes(policy, patient_ids=None, *, seed=None, out=None, cases_dir=None)`

Plays `policy(observation, report, status) -> action` to the end on each patient (default: all stored cases) and returns a `list[dict]`
of trajectories without hidden truth. `seed` replaces the episode seed of every episode; `out` writes one JSON line per episode (sorted
keys, compact). A diagnosis case needs `policy.diagnose(report) -> label`; without it the case is returned unplayed with
`"skipped": "diagnosis_required"`. Identical inputs give identical output.

## Types

#### `Action`

`str` enum: `MAINTAIN`, `BASAL_UP`, `BASAL_DOWN`, `MEAL_COVER_UP`, `MEAL_COVER_DOWN`. Each value equals its name.

#### `PatientInfo`

Frozen dataclass: `id`, `title`, `task`, `summary`, `age_band`, `sex`, `bmi_band`, `scenario`, `tags` (tuple). `to_dict()` gives a plain
dict. No hidden state.

#### `EpisodeStatus`

Frozen dataclass.

| Field | Meaning |
|---|---|
| `phase` | `assessment`, `management` or `finished` |
| `turn`, `turns_remaining` | Decisions taken and left (28 in total) |
| `terminated`, `truncated` | Finished normally, or by numerical failure |
| `terminal_reason` | `completed_14_days`, `truncated_numerical`, `assessment_complete_out_of_scope`, or `None` |
| `requested_action`, `applied_status`, `cap_hit`, `action_note` | The latest step: the action, `APPLIED`, `MAINTAINED` or `NO_EFFECT`, whether a limit was hit, and why |

#### `StepResult`

Frozen dataclass: `observation` (`dict`), `terminated`, `truncated`, `status` (`EpisodeStatus`), `info`. `info` holds `patient_id` and
`action_record` (requested, previous, proposed and applied setting, change, `no_op`, `boundary_reached`, `reason`).

## Errors

Every error has `.code` and `.message`. Engine refusals keep the engine's code string. The table lists every code the package can raise.
Whenever the engine's own reason would name an internal part, the message is replaced by a plain one; the code stays.

| Class | Code | Raised when |
|---|---|---|
| `InvalidAction` | `action_not_named` | the action is not an `Action` or one of its names |
| `InvalidAction` | `too_many_actions` | a `compare` plan is longer than the decisions left |
| `EpisodeOver` | `episode_over` | `step` or `compare` after the last decision |
| `EpisodeOver` | `out_of_scope` | `step` on a diagnosis-only case |
| `UnknownPatient` | `unknown_patient` | no stored patient has the id |
| `NoMatchingPatient` | `no_matching_patient` | `random_patient` with filters that match nothing, or `diabetesworld run` with no matching patient |
| `NotAvailable` | `no_episode` | a call that needs `reset()` first |
| `NotAvailable` | `closed` | any call after `close()` |
| `NotAvailable` | `diagnosis_required` | `step` or `fork` before `submit_diagnosis` on a diagnosis case |
| `NotAvailable` | `diagnosis_empty`, `diagnosis_already_submitted`, `diagnosis_not_requested` | `submit_diagnosis` with an empty label, a second time, or on a management case |
| `NotAvailable` | `no_diagnosis_recorded` | `diagnosis_feedback` before a diagnosis |
| `NotAvailable` | `lab_not_requestable`, `labs_closed`, `labs_not_requestable` | `request_lab` for an unknown lab, after the diagnosis, or on a management case |
| `NotAvailable` | `scenario_not_offered` | `scenario` or `profile` on a diagnosis case |
| `NotAvailable` | `unknown_scenario`, `unknown_engine` | `reset` with a scenario label or engine that does not exist |
| `NotAvailable` | `patient_ineligible` | the patient does not qualify for the scenario |
| `NotAvailable` | `UNKNOWN_PROFILE`, `RESERVED_PROFILE`, `CHALLENGE_NEEDS_SCENARIO`, `SCENARIO_NEEDS_CHALLENGE` | a profile or profile and scenario combination that is not allowed |
| `NotAvailable` | `management_refused_non_t1d`, `scenario_needs_v6`, `cannot_fork` | management on a case that is not type 1, a scenario with another engine, `fork` of a finished episode |
| `DiabetesWorldError` | `bad_seed` | `seed` is not a non-negative integer |
| `DiabetesWorldError` | `trajectory_schema`, `trajectory_incomplete` | `replay` of something that is not a complete `diabetesworld.trajectory.1` |
| `DiabetesWorldError` | `library_unreadable`, `library_schema` | the manifest of the case library cannot be read or has another schema |
| `DiabetesWorldError` | `case_missing`, `case_corrupt`, `case_schema` | a case file cannot be read, does not match the sha256 in the manifest, or has another schema or id |
| `NotAvailable` | `stored_patient_corrupt` | the patient inside a case file does not match its own sha256 (the file matches the manifest; only a hand-made library can cause this) |
| `DiabetesWorldError` | `case_invalid` | the patient inside a case file cannot be opened for another reason (only a hand-made library) |

Wrong argument types raise `TypeError` (for example a branch that is not a list) and an unknown filter raises `ValueError`.

## Schemas

Machine-readable JSON Schemas (draft 2020-12) of the data the interface returns are in `docs/schemas/` and in the package:
`diabetesworld.schema(name)` returns one as a `dict`.

| Name | Describes |
|---|---|
| `observation` | One observation (see [ENVIRONMENT_SPEC.md](ENVIRONMENT_SPEC.md) section 5) |
| `status` | `EpisodeStatus` as a dict |
| `step_result` | The result of one `step` |
| `patient_report` | `patient_report()` |
| `patient_info` | One entry of `list_patients()` |
| `trajectory` | `export_trajectory()` |

## Command line

Global: `--version`. Commands that read cases take `--cases-dir DIR` (also the variable `DIABETESWORLD_CASES_DIR`).
`diabetesworld patients [--task --age-band --sex --bmi-band --scenario --tag] [--json]`, `run [--patients IDS] [--policy maintain|cycle|random]
[--actions LIST] [--policy-seed N] [--seed N] [--diagnosis LABEL] [--out FILE]`, `playground [--host --port --data-dir --cases-dir]`, `version`, `selfcheck`.
`diabetesworld` and `python -m diabetesworld` are the same. Exit code 0 on success, 1 for a failed `selfcheck` or an empty `patients`
result, 2 for an error.
