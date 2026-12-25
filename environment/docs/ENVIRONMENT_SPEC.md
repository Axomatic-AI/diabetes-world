# Diabetes World Environment: specification

Version 0.1.0rc3. This page says exactly what the environment does: its episode, actions, observations, state
transitions, endings, patient selection, conditions and outcome measures. Limits are in [LIMITATIONS.md](LIMITATIONS.md).
The stored patients are in [CASE_LIBRARY.md](CASE_LIBRARY.md).

**Every patient is synthetic. Nothing here is medical advice.** The insulin settings are simulation values. They are
not dosing guidance for any person, and the simulated glucose must not be used to make a clinical decision.

## 1. What the environment is

A simulator of an adult with type 1 diabetes, seen by a doctor for 14 days. The doctor (a person or an AI agent)
changes one insulin setting every 12 hours. The simulator runs the next 12 hours and returns what a doctor could see:
sensor glucose readings, summaries and the current setting. The environment defines no reward. It gives outcome
measures that you can turn into a reward.

The simulated patient is a stored synthetic record. No patient is made while you use the environment. It runs on your
machine with numpy only and needs no network.

## 2. Episode structure

| Item | Value |
|---|---|
| Length | 14 days |
| Decisions | 28, one every 12 hours (00:00 and 12:00 on the simulated clock) |
| Simulation step | 5 minutes |
| Steps per decision | 144 |
| Steps per episode | 4,032 |
| Warm-up | 24 hours before decision 1, on the starting setting, with no action. It is not scored |
| Starting setting | basal level 2, meal-cover level 2 (the patient's reference values) |
| First observation | the last 144 sensor readings of the warm-up |

An episode has up to three phases.

| Phase | What happens | Time advances |
|---|---|---|
| Assessment | Read the patient report. In the diagnosis task, optionally ask for an HbA1c value and record a diagnosis | No |
| Management | 28 decisions. Each applies one action and runs 12 hours | 12 hours per decision |
| Finished | The episode ended. Only exports and metrics remain | |

## 3. Tasks

| Task | Meaning | Patients |
|---|---|---|
| `management_only` | The doctor is told the patient has type 1 diabetes. The episode is assessment, then 28 decisions | Adult type 1 patients |
| `diagnosis_then_management` | The diagnosis is withheld. The doctor reads a short report, may request HbA1c, records a diagnosis, then manages if the patient is in scope | Mixed patients (see [CASE_LIBRARY.md](CASE_LIBRARY.md)) |

In the diagnosis task the environment records the answer and changes nothing else: it does not alter the patient, the clock
or the random draws. Only type 1 patients are in scope for management. For any other patient the episode ends
right after the diagnosis is recorded, with terminal reason `assessment_complete_out_of_scope`.
Until a diagnosis is recorded, an action is refused with `diagnosis_required`, for every patient alike.

## 4. Actions

There are five actions. Use the names. A bare integer is refused with `action_not_named`.

| Action | Effect on the setting |
|---|---|
| `MAINTAIN` | No change. Always valid |
| `BASAL_UP` | Basal level up by one |
| `BASAL_DOWN` | Basal level down by one |
| `MEAL_COVER_UP` | Meal-cover level up by one (more insulin per gram of carbohydrate) |
| `MEAL_COVER_DOWN` | Meal-cover level down by one (less insulin per gram) |

An action moves one axis by at most one level. It never changes glucose directly. It changes the insulin the patient
receives for the next 12 hours, and the simulated physiology responds.

### 4.1 The two settings

Each axis has five levels, numbered 0 to 4. Both start at 2. The levels are fixed multipliers on each patient's own
reference values, so the limits differ in absolute terms from patient to patient.

| Level | 0 | 1 | 2 (start) | 3 | 4 |
|---|---|---|---|---|---|
| Basal rate, times the patient's reference basal (U/h) | 0.70 | 0.85 | 1.00 | 1.15 | 1.30 |
| Carbohydrate ratio, times the patient's reference ratio (g per unit) | 1.30 | 1.15 | 1.00 | 0.87 | 0.77 |

A lower carbohydrate ratio means more insulin per gram. So `MEAL_COVER_UP` lowers the ratio.

### 4.2 What the patient receives

Insulin delivery is fixed by the setting. The doctor does not control it any other way.

- Basal: the basal rate times 5 minutes, delivered in every step.
- Meal bolus: when the patient reports a meal, the bolus is the reported grams divided by the carbohydrate ratio,
  rounded to 0.05 units, delivered in the same step.
- The patient reports a carbohydrate amount that differs from what was eaten (log-normal error, standard deviation 0.15).
  The bolus uses the reported amount. Glucose responds to the eaten amount.
- There are no correction boluses, no insulin-on-board logic, no pump suspension and no reaction to glucose.

### 4.3 Limits: the `NO_EFFECT` rule

An action that would leave levels 0 to 4 is not an error. The setting stays as it was, the 12 hours still run, and the
result says so.

| Where | Value |
|---|---|
| `applied_status` | `APPLIED`, `MAINTAINED` or `NO_EFFECT` |
| `cap_hit` | true for `NO_EFFECT` |
| `action_note` | for example `basal level already at highest catalogue level` |
| `action_record` | the requested, previous, proposed and applied setting, the change, `no_op` and `boundary_reached` |

The check is per axis. A basal request at the basal limit does not block a meal-cover request.

Because each axis has only two steps up and two down from the start, a constant non-`MAINTAIN` policy reaches its limit
at decision 3 and then repeats a no-op 26 times. The observation says which actions would change something now
(`available_actions`).

### 4.4 Invalid actions

| Input | Result |
|---|---|
| An unknown name or a bare integer | Refused with `action_not_named`. Nothing changes, no time passes |
| An action before the diagnosis is recorded (diagnosis task) | Refused with `diagnosis_required` |
| An action for an out-of-scope patient | Refused with `out_of_scope` |
| An action after the episode ended | Refused with `episode_over` |

## 5. Observation

The observation is returned after reset (when management can start) and after every decision. It has ten keys in this order.

| Key | Type and unit | Meaning |
|---|---|---|
| `cgm_last` | number or null, mg/dL | The latest reading of the block. Null only if every reading is missing |
| `cgm_block_series` | 144 numbers or nulls, mg/dL | One reading per 5 minutes for the 12 hours just finished. Null is a sensor dropout. Whole numbers from 40 to 400 |
| `trend_qualified` | object | `label`: `unknown`, `rapidly_falling` (slope below -2 mg/dL per minute), `falling` (below -1), `flat`, `rising` (above 1), `rapidly_rising` (above 2). Also `confidence` (0 to 1) and `slope_mgdl_per_min` (absent when `unknown`). A straight-line fit over the last 7 readings (35 minutes); it needs 4 readings |
| `last_block_summary` | object | `mean`, `min`, `max` (mg/dL), `tir` (share of readings 70 to 180), `tbr` (below 70), `tar` (above 180), `n_obs`, `coverage_frac` (`n_obs` / 144). Computed over the readings that exist. The values are null when the block has no reading |
| `regimen` | object | `basal_level`, `meal_cover_level` (0 to 4), `basal_U_h` (units per hour), `icr_g_per_U` (grams per unit). The setting in force now |
| `visible_history` | list of objects | One block summary for each earlier block, same fields as `last_block_summary` plus `block_index`. The first entry is the warm-up block, with `block_index` -1 |
| `clock` | object | `t_min` (minutes since the episode start), `day`, `hour` (clock hour, 0 to 24), `block_index` (decisions made) |
| `support_flags` | object | `obs_source` (`warmup` before the first decision, then `episode`), `cgm_last_age_min`, `coverage_low` (true when coverage is below 0.7), `n_obs_last_block`, `profile_catalogue_version`, `truncated` |
| `available_actions` | object | For each action name: `valid` (always true), `effective` (true if it would move a level now), `reason` |
| `treatment_history` | object | `start_basal_level`, `start_meal_cover_level`, `basal_levels_from_start`, `meal_cover_levels_from_start`, `effective_changes_so_far`, `clipped_requests_so_far` |

The sensor reads tissue glucose at the end of each 5-minute step. It has noise, a small per-episode bias, dropouts
(gaps of one to many steps) and a range of 40 to 400 mg/dL. A reading of 40 means "40 or lower"; 400 means "400 or higher".

The observation never holds the true plasma glucose, the diagnosis label, the patient parameters, the seeds, the
scenario or any digest. A key check enforces this on every observation.

### 5.1 The result of a decision

Each decision also returns a status. These fields are the same for every task.

| Field | Meaning |
|---|---|
| `turn`, `turns_remaining` | Decisions made, and decisions left (28 in total) |
| `is_terminal` (terminated) and `truncated` | The episode ended, and whether it ended by numerical failure |
| `terminal_reason` | `completed_14_days`, `truncated_numerical`, or none |
| `requested_action`, `applied_status`, `cap_hit`, `action_note`, `action_record` | See section 4.3 |

## 6. Patient report

The patient report is available once the case is open, before any action. It is a dictionary.

Common keys: `task`, `diagnosis_status`, `baseline`, `requestable_labs`, `labs_returned`, `decisions_total` (28),
`decision_interval_hours` (12), `allowed_actions`. A management report also has `withheld` and, when in scope, `current`
(the first observation). An out-of-scope report has `scope_status` instead of `current`.

### 6.1 Management task, and the diagnosis task after the diagnosis for a type 1 patient

`baseline` holds 18 fields, each with a value, a unit and a timing label. The 14-day CGM values describe the history
before the episode. They set the simulated patient but the simulated glucose does not reproduce them exactly.

| Field | Unit |
|---|---|
| `age_years`, `sex`, `bmi_kg_m2`, `height_m`, `weight_kg` | years, text, kg/m2, m, kg |
| `delivery_modality` | `aid` (automated insulin delivery) or `pump` |
| `tdd_u`, `tdd_u_per_kg` | units per day, units per kg per day |
| `cgm_mean_mg_dl`, `cgm_sd_mg_dl`, `cgm_cv` | mg/dL, mg/dL, fraction |
| `cgm_tir_70_180`, `cgm_tar_180`, `cgm_tar_250`, `cgm_tbr_70`, `cgm_tbr_54` | fraction of time |
| `cgm_active_fraction` | fraction of time the sensor was active |
| `gmi_percent` | percent |

The management task offers no laboratory requests.

### 6.2 Diagnosis task before the diagnosis

One template is used for every patient. It shows five baseline fields (`age_years`, `sex`, `bmi_kg_m2`, `height_m`,
`weight_kg`) with the timing label `at assessment`. It names what is withheld until the diagnosis: glucose monitoring
summary, treatment regimen, delivery modality, total daily dose, current CGM block and blood pressure. `requestable_labs`
is `["hba1c_percent"]`.

### 6.3 Diagnosis task after the diagnosis for any other patient

`baseline` shows the fields that exist for that patient (for example blood pressure, with no CGM or insulin fields).
There is no `current`; `scope_status` is `assessment_only_out_of_scope`.

## 7. Laboratory requests

| Rule | Behaviour |
|---|---|
| Who | The diagnosis task only, before the diagnosis is recorded |
| What | `hba1c_percent`. Any other name is refused with `lab_not_requestable`. C-peptide is never available |
| Result | `value` (one decimal place), `unit`, `available`, `note`, `basis` |
| Estimate flags | Before the diagnosis, `estimated` and `estimate_method` are null and `basis` says the value may be a model estimate. After the diagnosis they are disclosed |
| Time | A request advances no time. Repeating it returns the same value |
| After the diagnosis | Refused with `labs_closed` |
| Management task | Refused with `labs_not_requestable` |

An HbA1c value can be a model estimate, not a measurement.

## 8. State transitions

The hidden state holds plasma and tissue glucose, insulin in three compartments, remote insulin action, food in the
stomach and gut, a delay line of recent insulin, a slow sensitivity drift, random glucose-appearance disturbances and the
sensor error state. None of it is shown.

Each 5-minute step runs in this order, using only past information:

1. Meals due at this tick happen.
2. The fixed controller turns the current setting and any reported meal into insulin.
3. The physiology advances 5 minutes (RK4 integration, one-minute sub-steps).
4. The sensor samples the end of the step (a reading or a dropout).
5. The step is logged.

Per decision: the action changes the setting (or records `NO_EFFECT`), 144 steps run, the new observation is built, and the
clock moves 12 hours.

| Event | Rule |
|---|---|
| Meals | Four templates per day: breakfast (07:30), lunch (12:30), dinner (19:00), snack (16:00, present on about half the days). Times and sizes vary randomly. About 3.5 meals a day. No night meals. The schedule depends on the episode seed, not on the patient or the actions |
| Activity | Logged only. It has no effect on glucose and is not shown |
| Random disturbance | A random glucose-appearance flux stands in for everything the model has no event for |
| Sensitivity drift | A slow random change of insulin sensitivity, with a one-day time scale |

## 9. Episode boundaries

| Ending | Terminal reason | Cause |
|---|---|---|
| Completed | `completed_14_days` | The 28th decision finished |
| Truncated | `truncated_numerical` | The physiology produced a non-finite value. The episode stops and says so |
| Assessment only | `assessment_complete_out_of_scope` | A diagnosis was recorded for a patient who is not in management scope |

Terminated and truncated are separate. `terminated` means the 28 decisions finished. `truncated` means a numerical failure. After the
end, `step` is refused with `episode_over`.

## 10. Patient selection

| Item | Behaviour |
|---|---|
| Patients | Stored synthetic cases only. See [CASE_LIBRARY.md](CASE_LIBRARY.md) |
| Choice | By case id, or at random among the cases that match your filters. Random choice uses the environment seed |
| Filters | `task`, `age_band`, `sex`, `bmi_band`, `scenario`, `tag` |
| Seed at reset | Changes the episode (meals, noise), never the patient |
| Condition override at reset | You may apply a scenario to a stored patient (section 11). It is refused if the patient is not eligible |

No patient is created or changed by the environment.

## 11. Conditions: profiles, scenarios, difficulty and engine

| Setting | Values |
|---|---|
| Profile | `REALISTIC` (no modification) or `CHALLENGE` (a scenario is applied). Other profile names are refused |
| Difficulty | `easy`, `medium`, `hard`. It sets severity (about 0.25, 0.5 and 0.75 of the scenario's range). Default `medium` |
| Engine | The default engine is used for every stored case. The engine layer also holds opt-in variants. They are experimental and not part of the supported surface |

A scenario changes causes, never outcomes: a trait, a meal schedule or a bounded disturbance. It forces no glucose value. The
doctor sees no scenario label.

| Id | Name | Status | What it does |
|---|---|---|---|
| S01 | Stable maintenance | Control | No modification. Used for `REALISTIC` |
| S02 | Sustained elevation | Confirmed | A positive glucose-appearance window lasting about 3 days (easy) to 6 days (hard), starting 1 to 6 days after the episode start, with an amplitude of about 0.7 (easy) to 1.2 (hard) mg/dL per minute |
| S04 | Low tendency | Confirmed | A larger response to random glucose disturbances (1.0 to 1.6 times) and a weaker counter-regulation reaction. Raises lows, and also highs. Needs a patient whose insulin sensitivity is at or above the reference median |
| S03, S05 to S08, S11, S12 | Meals, variability, routine, disruption | Provisional | Run, but not confirmed. They need an explicit opt-in |
| S09, S10 | Body weight | Provisional | Select light or heavy patients. S09 is unlikely to find an adult |

"Confirmed" means one check on unseen synthetic patients passed. It does not mean clinical validity. Provisional scenarios have
only development evidence. The library uses only S02 and S04.

## 12. Outcome measures

The environment defines no reward and no score. It gives two kinds of measures.

### 12.1 Glucose summary

Computed over the sensor readings that exist (dropouts excluded).

| Measure | Definition |
|---|---|
| `n` | Number of readings |
| `mean_mg_dl`, `sd_mg_dl` | Mean and standard deviation |
| `tir_70_180` | Share of readings from 70 to 180 mg/dL inclusive |
| `tbr_lt70`, `tbr_lt54` | Share below 70 and below 54 |
| `tar_gt180`, `tar_gt250` | Share above 180 and above 250 |
| `min_mg_dl`, `max_mg_dl` | Lowest and highest reading |

Report time in range and time below range together. A policy can raise time in range by running low (see
[LIMITATIONS.md](LIMITATIONS.md)).

### 12.2 Trajectory export

`export_trajectory()` returns plain JSON with the schema name `diabetesworld.trajectory.1`. `metrics()` returns the same
`metrics` block.

| Key | Content | Default | Hidden truth (`include_hidden=True`) |
|---|---|---|---|
| `schema`, `environment_version`, `runtime` | Format, package version, platform, Python and numpy versions | Yes | |
| `patient_id`, `task`, `engine`, `reset_options` | Which case, task, engine and `reset` overrides | Yes | |
| `labs_requested`, `diagnosis_submitted` | Laboratory names requested; the label submitted | Yes | |
| `actions` | Action names in order | Yes | |
| `initial_observation` | The first observation | Yes | |
| `steps` | One entry per decision: `turn`, `requested_action`, `applied_status`, `cap_hit`, `action_note`, `observation` | Yes | |
| `terminated`, `truncated`, `terminal_reason` | How the episode stands or ended | Yes | |
| `metrics` | `n_decisions`, `terminal_reason`, `observed_cgm` (glucose summary, section 12.1) | Yes | adds `true_glucose` (the same summary over true glucose) |
| `observed_cgm_mg_dl`, `grid_minutes`, `trajectory_sha` | Sensor series (null for dropouts), step size (5), SHA-256 of the computed series | Yes (once a decision was made) | |
| `hidden` | `reference_class`, `patient_fingerprint`; for a played episode also `true_glucose_mg_dl`, `basal_u`, `bolus_u`, `meal_g` (per step) | | Yes |

While a diagnosis is pending, the export has no series, so it looks the same for every case. Hidden truth must never be given
to the agent being tested.

## 13. Determinism and seeding

See also [REPRODUCIBILITY.md](REPRODUCIBILITY.md).

- The same case, seed and actions give the same episode on the same platform.
- Meals and the schedule depend on the episode seed only. Noise depends on the episode seed and the patient.
- A fork or a replay of the same actions reproduces the parent exactly. Two forks see the same future meals and noise.
- Different seeds give different episodes for the same patient.
- Results can differ in the last bits of the hidden glucose between Windows and Linux. Compare policies on one platform.
  Measured Windows against the pinned Linux container: every discrete result and every visible summary agree, and the hidden glucose differs by at most about 3e-14 mg/dL, which changes `trajectory_sha`. The container is the reference platform. Details: [REPRODUCIBILITY.md](REPRODUCIBILITY.md).

## 14. Error codes

Refusals carry a code. The SDK keeps these strings.

| Code | When |
|---|---|
| `action_not_named` | An action is not a member name |
| `diagnosis_required` | An action before the diagnosis (diagnosis task) |
| `out_of_scope` | An action for a patient that ends after assessment |
| `episode_over` | An action after the episode ended |
| `lab_not_requestable`, `labs_closed`, `labs_not_requestable` | Laboratory request rules (section 7) |
| `diagnosis_empty`, `diagnosis_already_submitted` | A blank diagnosis, or a second one |
| `diagnosis_not_requested` | A diagnosis for a management case |
| `cannot_fork` | Fork of a finished or out-of-scope episode |
| `patient_ineligible` | A scenario the patient does not qualify for |
| `scenario_*`, `SCENARIO_*` | Unknown, disabled or unsupported scenario |
| `stored_patient_corrupt` | The stored case does not match its hash |

The complete list of codes of the Python interface, with the error classes, is in [SDK_REFERENCE.md](SDK_REFERENCE.md) (Errors).
