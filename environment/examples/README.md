# Examples

Six runnable scripts. Each uses only the installed `diabetesworld` package, needs no network, finishes in seconds and
gives the same output every time. Run one with `python 01_first_patient.py` from this folder (after
installing the wheel or running `pip install .` in the source tree).

The patients are synthetic. Nothing here is medical advice. The numbers below are the real output of these scripts on one
machine (Windows 11, Python 3.11, numpy 2.3.5). On Linux the sensor-based summaries match; hidden true glucose can differ in the
last digits (see [REPRODUCIBILITY](../docs/REPRODUCIBILITY.md)).

| Script | Shows |
|---|---|
| `01_first_patient.py` | Listing patients, `reset`, the patient report, one `step` |
| `02_inspect_observations.py` | The ten observation keys, `available_actions`, the `NO_EFFECT` rule |
| `03_full_14_day_simulation.py` | 28 decisions, `metrics()`, `export_trajectory()` |
| `04_compare_two_policies.py` | `compare()`: plans on forks of one episode, over several patients |
| `05_fork_and_replay.py` | `fork()`, saving a trajectory as JSON, `replay()` |
| `06_scripted_agent.py` | A policy function run with `run_episodes`, JSON Lines output |

Each script ends with a line `EXAMPLE_OK NN`. `tests/examples/test_examples.py` runs all six and checks it.

## `01_first_patient.py`

Open a patient, read the report, take one decision.

```text
50 stored patients; management cases: 42
management cases aged 60+: ['dw-t1d-001', 'dw-t1d-010', 'dw-t1d-016', 'dw-t1d-021', 'dw-t1d-034']

Patient dw-t1d-001: Adult with type 1 diabetes, 68 y, male, automated insulin delivery
68-year-old male, BMI 22.2 kg/m2, automated insulin delivery, total daily dose 46 U. CGM in the 14 days before assessment: mean 173 mg/dL, 53% in range 70-180, 2% below 70, 45% above 180.

Report task: management_only | decisions: 28 every 12 hours
14-day history: mean glucose 173.0 mg/dL, time in range 0.53
Setting now: {'basal_level': 2, 'meal_cover_level': 2, 'basal_U_h': 0.958, 'icr_g_per_U': 10.875}
Actions: ['MAINTAIN', 'BASAL_UP', 'BASAL_DOWN', 'MEAL_COVER_UP', 'MEAL_COVER_DOWN']

After BASAL_UP: APPLIED | turn 1 of 28 | terminated: False
Block mean glucose: 166.0 mg/dL; basal level now 3
EXAMPLE_OK 01
```

## `02_inspect_observations.py`

Every part of an observation, and what a request at a limit looks like.

```text
Keys: ['cgm_last', 'cgm_block_series', 'trend_qualified', 'last_block_summary', 'regimen', 'visible_history', 'clock', 'support_flags', 'available_actions', 'treatment_history']

cgm_block_series: 144 readings (one per 5 minutes), 0 dropout(s), range 95 to 181 mg/dL
cgm_last: 102.0 mg/dL
trend_qualified: {'label': 'flat', 'confidence': 0.52, 'slope_mgdl_per_min': 0.14}
last_block_summary: {'mean': 126.701, 'min': 95.0, 'max': 181.0, 'tir': 0.993, 'tbr': 0.0, 'tar': 0.007, 'n_obs': 144, 'coverage_frac': 1.0}
regimen: {'basal_level': 2, 'meal_cover_level': 2, 'basal_U_h': 2.371, 'icr_g_per_U': 4.394}
clock: {'t_min': 0, 'day': 0, 'hour': 0.0, 'block_index': 0} | support_flags.obs_source: warmup
visible_history entries: 0
would change something now: ['BASAL_UP', 'BASAL_DOWN', 'MEAL_COVER_UP', 'MEAL_COVER_DOWN']

Two decisions later
status: MEAL_COVER_UP APPLIED | turn 2
clock: {'t_min': 1440, 'day': 1, 'hour': 0.0, 'block_index': 2} | visible_history entries: 2
treatment_history: {'start_basal_level': 2, 'start_meal_cover_level': 2, 'basal_levels_from_start': 0, 'meal_cover_levels_from_start': 2, 'effective_changes_so_far': 2, 'clipped_requests_so_far': 0}
action_record.reason: applied: moved one neighbouring level

Third request in the same direction: NO_EFFECT | cap_hit: True | meal_cover level already at highest catalogue level
EXAMPLE_OK 02
```

## `03_full_14_day_simulation.py`

A full 14-day episode and its outcome summary.

```text
Patient: dw-t1d-001 | first block mean: 129.7 mg/dL
Mean glucose per day (mg/dL): [212.3, 194.2, 153.6, 159.5, 157.3, 145.2, 123.8, 148.7, 153.6, 119.2, 170.6, 145.5, 127.1, 124.2]
Ended: completed_14_days after 28 decisions

Outcome (sensor readings):
  n           3882
  mean_mg_dl  152.38
  sd_mg_dl    61.184
  tir_70_180  0.62
  tbr_lt70    0.081
  tbr_lt54    0.015
  tar_gt180   0.299
  tar_gt250   0.074

Step after the end: EpisodeOver episode_over
Trajectory keys: ['schema', 'environment_version', 'patient_id', 'task', 'engine', 'reset_options', 'labs_requested', 'diagnosis_submitted', 'actions', 'initial_observation', 'steps', 'terminated', 'truncated', 'terminal_reason', 'metrics', 'runtime', 'trajectory_sha', 'grid_minutes', 'observed_cgm_mg_dl']
Sensor series length: 4032 at 5 minutes
EXAMPLE_OK 03
```

## `04_compare_two_policies.py`

Three plans compared on the same patients from the same start.

```text
patient     plan       time 70-180  below 70  below 54  above 180    mean
dw-t1d-001  maintain         0.620     0.081     0.015      0.299   152.4
dw-t1d-001  basal_up         0.681     0.103     0.021      0.216   139.4
dw-t1d-001  cover_up         0.653     0.097     0.021      0.249   144.3
dw-t1d-002  maintain         0.871     0.036     0.002      0.093   129.1
dw-t1d-002  basal_up         0.897     0.053     0.005      0.049   118.4
dw-t1d-002  cover_up         0.868     0.054     0.004      0.078   121.9
dw-t1d-003  maintain         0.513     0.186     0.092      0.301   151.5
dw-t1d-003  basal_up         0.527     0.211     0.106      0.262   139.6
dw-t1d-003  cover_up         0.528     0.204     0.102      0.269   143.9

Per plan, mean over the three patients:
  maintain   time in range 0.668, below 70 0.101
  basal_up   time in range 0.702, below 70 0.122
  cover_up   time in range 0.683, below 70 0.118

Read time in range and time below 70 together: a plan can raise one by worsening the other.
EXAMPLE_OK 04
```

## `05_fork_and_replay.py`

Fork an episode, save a trajectory, replay it.

```text
Played 4 decisions; turn 4
  branch maintain   done=True  time in range 0.927  below 70 0.011
  branch basal_down done=True  time in range 0.845  below 70 0.005

Saved trajectory: diabetesworld.trajectory.1 | 28 actions | 28 steps
Replay identical: True | same platform: True | differs in a discrete value: False | largest float difference: 0.0
Replayed the first 4 actions: turn 4 | not done: True
EXAMPLE_OK 05
```

## `06_scripted_agent.py`

A rule-based agent over six cases, JSON Lines output.

```text
patient      agent TIR agent <70  keep TIR  keep <70  decisions
dw-t1d-001       0.591     0.081     0.620     0.081  28
dw-t1d-005       0.753     0.064     0.794     0.074  28
dw-t1d-010       0.868     0.030     0.888     0.035  28
dw-t1d-015       0.952     0.003     0.952     0.003  28
dw-t1d-020       0.790     0.006     0.804     0.003  28
dw-t1d-027       0.884     0.011     0.926     0.022  28
mean             0.806     0.032     0.831     0.036

6 JSON lines written to scripted_agent_results.jsonl; first line keys: ['actions', 'diagnosis_submitted', 'engine', 'environment_version', 'grid_minutes', 'initial_observation'] ...
Rerun identical: True
EXAMPLE_OK 06
```
