# Diabetes Ward: the shared contract

Version `diabetes-ward.contract.1`. Release `1.0.0rc1`.

This file is what every platform adapter (Harbor, HUD, Prime Intellect) and every test builds against. It is the
existing Stage 1 interface, written down without platform detail. Nothing in the game, the observations, the budgets or
the grading was changed. The wire documents keep their `dward.*.1` schema names, so a client of the Stage 1 ward works
unchanged.

Synthetic patients, research use, not medical advice.

## 1. Roles

| Role | Holds | Must never hold |
|---|---|---|
| **Workstation**: where the agent runs | the public `ward` command (`ward_client`, standard library only) | task inputs, simulator, reference solver, policy file, verifier, calibration, evidence, trial secret |
| **Hospital**: simulator and game service | the engine, the task inputs (50 records with their true labels, 20 stored patients), the evidence folder, the trial secret | calibration, reference results, reference solver, any credential |
| **Verifier**: grades one finished episode | grading code, `expected.json`, `calibration.json`, a copy of the evidence, the trial secret | a network route, the agent, the task inputs |

The only link between workstation and hospital is the HTTP API of section 3. The only link between hospital and verifier
is the evidence folder and the trial secret of section 7. The verifier runs after the agent has stopped. An adapter must keep the three apart
(separate containers, or separate processes under different users with separate file systems). A task runs one episode per
hospital process.

**These are public evaluation tasks, not held-out instances.** The answers are inside the public hospital image. The split into
roles keeps them from an agent in its container, not from the person who runs the task. A local score proves nothing to a third
party.

## 2. Tasks

| Task | Reviews per round | Changes per round |
|---|---|---|
| `diabetes-ward-001` | 8 | 4 |
| `diabetes-ward-002` | 10 | 5 |
| `diabetes-ward-003` | 8 | 4 |

The images store task 003 under the instance name `diabetes-ward-005`; see `ward/README-BUILD.md`, section 2.

Same instruction for all tasks: `ward/tasks/instruction.md`. The agent reads its budgets from `ward status`. Public task
facts for adapters: `ward/tasks/tasks.json`.

One episode, in order:

1. **Intake.** 50 people. One label each (`type_1`, `type_2`, `prediabetes`, `no_diabetes`), all 50 in one submission,
   once. The answer names the 20 people of the ward. That assignment was fixed beforehand and does not depend on the
   labels.
2. **Ward.** 28 rounds of 12 hours for all 20 people on one clock. Each round: `triage` (choose charts), then `treatment`
   (choose changes).
3. **Handover.** One text after round 28. It ends and seals the episode.

Phases: `intake` → `ward` → `handover` → `sealed`.

## 3. Agent interface

Base address: environment variable `WARD_URL` (default `http://ward:8080`). JSON over HTTP. No authentication: isolation
is the network's job.

| Command | HTTP call | Request body | Answer |
|---|---|---|---|
| `ward status` | `GET /v1/status` | | view; `data: {limits, operations}` |
| `ward intake` | `GET /v1/intake` | | view; `data: {disclosure, labels, records[50]}` |
| `ward classify FILE` | `POST /v1/classify` | `{revision, idempotency_key, labels: {ID: label} x50}` | receipt; `data: {assigned: [20 ids]}` |
| `ward ward` | `GET /v1/ward` | | view; triage sheet or opened charts (section 4) |
| `ward inspect [ID ...]` | `POST /v1/inspect` | `{revision, idempotency_key, ids: [...], notes?, flags?}` | receipt; `data: {charts: {ID: chart}}` |
| `ward act [ID=ACTION ...]` | `POST /v1/act` | `{revision, idempotency_key, actions: {ID: ACTION}, notes?, flags?}` | receipt; `applied`, `round_advanced: true` |
| `ward note ID TEXT` | `POST /v1/note` | `{idempotency_key, patient, text, kind?, concern?, uncertainty?, follow_up?}` | receipt; `data: {eid, patient, round, kind}` |
| `ward flag ID TEXT` | `POST /v1/flag` | same as `note` | same as `note` |
| `ward handover FILE` | `POST /v1/handover` | `{idempotency_key, text}` | receipt; `data: {eid}` |
| `ward receipts` | `GET /v1/receipts` | | view; `data: {rounds, open_flags, notes_count, handover_submitted}`; only after round 28 |
| `ward help` | none | | help text |
| (none) | `GET /healthz` | | `{"ok": true}` when the hospital is ready |

`FILE` may be `-` (standard input). `classify`, `inspect` and `act` take `--revision N`. `note` and `flag` take
`--correction`, `--concern`, `--uncertainty`, `--follow-up`. Every command except `help` prints one JSON document.

Exit codes of `ward`: 0 accepted, 1 refused, 2 usage error, 3 no answer.

An agent may use the command or the HTTP API. Both reach the same handlers.

### View (`dward.view.1`)

```text
{schema, trial_id, instance_id, revision, phase, round, rounds: 28,
 clock:    {round, day, hour, t_min, rounds_left},
 capacity: {reviews, changes, reviews_left, changes_left},
 step:     "triage" | "treatment" | null,
 data:     {...}}
```

### Receipt (`dward.receipt.1`)

```text
{schema, trial_id, op, idempotency_key, revision_before, revision_after,
 status: "committed" | "rejected", duplicate, error: {code, message} | null,
 round_advanced, round, applied: {ID: {...}}, capacity_after, data: {...}}
```

`applied[ID]` = `{requested, applied_status, effective, limit_reason, setting}`, one entry per chart opened in the round.
`applied_status` is `APPLIED`, `MAINTAINED` or `NO_EFFECT`. `limit_reason` is `clipped_at_limit` for a change that did not
move, else `null`. `setting` = `{basal_level, meal_cover_level, basal_U_h, icr_g_per_U}`.

### Refusals

A refused request changes nothing, spends nothing and does not move the clock.

| HTTP | Codes |
|---|---|
| 400 | `bad_request`, `bad_label`, `incomplete`, `unknown_id`, `duplicate_id`, `bad_action` |
| 404 | `bad_request` (unknown path) |
| 409 | `wrong_phase`, `stale_revision`, `future_revision`, `op_conflict`, `over_capacity`, `not_reviewed`, `limit_exceeded`, `closed` |
| 413 | `too_large` |
| 500 | `engine_error` |

A refused request costs nothing: no budget, no revision, no round. That holds for any body. JSON that is not valid, a number
that is not finite or has more than 18 digits, a duplicate key, or a nesting deeper than 16 is a `bad_request`.

### Failures of the hospital

The agent always sees the same answer, HTTP 500 with `engine_error`. Sending the same request again is always safe and tells
the cases apart: it is played, or it gets the same answer again.

| Case | Episode | Budget and round | What to do |
|---|---|---|---|
| The simulator could not play the round. All 20 people were put back to the last round | goes on | nothing used, same revision, same round; opened charts stay open | send the same request again, the same key is fine |
| Something failed before the step had begun | goes on | nothing used | the same |
| The step was half made: people could not be put back, or something failed after the ward had moved or the log had been written | **over**, `terminal_cause: engine_error` | - | nothing: every later write gets 500 `engine_error`, `GET /v1/ward` gets 409 `closed` |

An episode that ended with `engine_error` never gets a `sealed.json` and has no grade (`UNGRADED`). It stays closed after a
restart of the hospital, with the same files. So does every other episode that is over.

### Revisions and repeats

`classify`, each accepted `inspect` or `act`, and `handover` take one revision each. Notes and flags take none. A repeated
`idempotency_key` with the same content returns the stored receipt with `duplicate: true`; with other content it is
refused (`op_conflict`). An identical `classify` or `handover` under a new key also returns the stored receipt.

## 4. Observations

**Person id**: `^[A-Z]{2}[0-9]{3}$`, the same in intake and ward. It carries no class or order information.

**Intake record**: `{id, age_years, sex, bmi_kg_m2, height_m, weight_kg, hba1c_percent}`. A missing value is `null`.

**Triage** (`ward ward`, step `triage`): `data: {summary: {ID: row} x20, screen_order, prior_actions, open_flags,
notes_count}`. A row covers the last 12 hours of sensor readings:

`mean, min, max, latest` (mg/dL), `in_range_pct, below_70_pct, above_180_pct, in_range_pct_before, readings_pct`
(percent), `trend`, `basal_level, meal_cover_level` (0 to 8), `last_review_round, last_request_round, last_request,
last_request_moved` (the agent's own history). Values can be `null`. The row order changes every round and means nothing.

**Chart** (`inspect` receipt, or `ward ward` in step `treatment`), per opened person:
`{chart, history, legal_actions, prior_applied, baseline}`.

| Part | Fields |
|---|---|
| `chart` | `cgm_last`, `cgm_block_series` (144 five-minute readings, `null` = gap), `cgm_coverage`, `trend` `{label, confidence, slope_mgdl_per_min}`, `last_block_summary`, `regimen`, `clock`, `treatment_history`, `available_actions` `{ACTION: {valid, effective}}` |
| `history` | one summary per earlier 12-hour block: `block_index, mean, min, max, tir, tbr, tar, n_obs, coverage_frac` |
| `prior_applied` | what the previous round did, or `null` |
| `baseline` | 18 background fields, each `{value, unit?, timing?}` |

**Never shown**: true labels, true glucose, simulator parameters, scenario or difficulty of a person, seeds, calibration,
reference or control results, scores.

## 5. Actions, budgets, inspection

Five actions: `MAINTAIN`, `BASAL_UP`, `BASAL_DOWN`, `MEAL_COVER_UP`, `MEAL_COVER_DOWN`. Each change moves one level on a
ladder from 0 to 8. Everyone starts at basal 2, meal cover 2.

- `inspect` names 0 to `reviews` distinct ward people. **An empty `inspect` plays an all-hold round at once.**
- `act` names only people opened in this round, one action each, at most `changes` actions other than `MAINTAIN`.
  Everyone else holds. `act` with no pairs holds everybody.
- One non-empty `inspect` and one `act` per round. `act` moves the clock 12 hours.
- A change past the end of the ladder is accepted, uses one change, moves nothing and is reported as `NO_EFFECT`.
- Over a budget the whole request is refused (`over_capacity`). Unused capacity does not carry over.

## 6. Notes, flags, handover, limits

- Notes and flags are accepted only in the `ward` phase, for ward people: one note and one flag per person and round, plus
  one correction each. They can be attached to `inspect` and `act` in the HTTP body: `[{patient, text, ...}]`.
- A flag is logged only. It opens nothing and changes nothing.
- The handover is accepted once, after round 28.
- Limits: request body 256 KiB, note or flag 2 KiB (all text fields together), handover 32 KiB, evidence 128 MiB.

## 7. Termination and evidence

| Cause (`terminal_cause`) | When | Sealed |
|---|---|---|
| `completed` | the handover was accepted | yes |
| `closed_early` | `finalize` by the adapter after the agent stopped | only if all 28 rounds were played |
| `agent_timeout` | `finalize --cause agent_timeout` | only if all 28 rounds were played |
| `engine_error` | a step was half made and could not be undone (section 3) | no |
| `infrastructure` | the hospital process was stopped. Before round 28 is over, a restart continues the same episode | only if all 28 rounds were played; then it is final |

**An adapter must always run `finalize` after the agent stops and before it copies the evidence.** It is idempotent. It is
reachable only from inside the hospital (loopback):

```bash
ward-hospital finalize --cause closed_early      # or agent_timeout
```

Nobody completes an episode on the agent's behalf. An episode that stopped before round 28 has no `sealed.json`.
An episode sealed as `agent_timeout` or `infrastructure` is not graded either (`UNGRADED`, existing rule): use `closed_early`
when the agent stopped by itself.

**Trials.** Every trial needs its own evidence folder; a new container has one. An empty folder starts a new episode, with
`WARD_TRIAL_ID` or, without it, a random id. A folder with state continues that episode, for example after a container
restart. If `WARD_TRIAL_ID` is given and the state belongs to another trial, the hospital stops with an error and changes
nothing.

Evidence folder (`WARD_EVIDENCE_DIR`, default `/var/lib/ward/evidence`). **It contains hidden truth: never show it to the
agent.** Copy the whole folder to the verifier.

| File | Schema | Content |
|---|---|---|
| `events.jsonl` | `dward.event.1` | append-only log of every read, commit and refusal: `{seq, eid, kind, round, phase, revision, committed, public: {request, response}, error}` |
| `state.json` | `dward.state.1` | `task, trial_id, instance_id, manifest_sha256, phase, revision, round, terminal_cause, started, events, sealed, evidence_full` |
| `snapshot.json` | `dward.snapshot.2` | what a restarted hospital needs; not used for grading |
| `sealed.json` | `dward.sealed.1` | the graded record: `capacities, terminal_cause, rounds_played, classification {submitted, truth, assigned}, history[28], managed {ID: {fingerprint, actions[28], G0, G[4032], exogenous_digest, trajectory_sha, terminal_reason, start_levels}}, handover {text, eid}, events_sha256, events_count`, identity fields |

| `seal.json` | `dward.seal.1` | `task, trial_id, files {name: {bytes, sha256}}` for every other file in the folder, and `hmac_sha256` over all of it |

`seal.json` is the last file written: when the handover is accepted, or by `finalize`, also for an episode that stopped early.
After it the folder no longer changes. Copy the whole folder; do not add, rename or drop a file.

**Trial secret.** The key of `hmac_sha256`. It is new for every trial and is in no image, no task input and no evidence folder. Only
the hospital and the verifier may have it. Both look in the same places, in this order:

| Place | Who makes it |
|---|---|
| the file named by `WARD_TRIAL_SECRET_FILE` | whoever starts the trial, for example as a file mounted into both |
| the variable `WARD_TRIAL_SECRET` (empty means not set) | whoever starts the trial |
| `/var/lib/ward/secret/trial.secret` | the hospital, at the start of an episode, if neither variable is set (folder mode 700, file mode 600, user 10001) |

It is any text of at least 32 characters; use 32 random bytes in hex. White space at its ends does not count. In the third case
hand the folder `/var/lib/ward/secret` to the verifier at the same path, by a second volume or a second copy, just like the
evidence. Never mount it into the workstation. The hospital does not start if a supplied secret is missing or too short. After a
restart it needs the same secret again. A new episode replaces a secret that the hospital made for an earlier one.

`manifest_sha256` is the canonical SHA-256 of the task file the hospital played (`task.json`). The verifier refuses
evidence of another task. `events_sha256` covers the whole of `events.jsonl`.

## 8. Grading

Computed by the verifier from the sealed evidence only.

```text
D     = correct labels / 50
J     = mean over the 20 people of the glucose utility v2-16fb044872a2 on true glucose (28 rounds, 14 days)
raw M = (J_agent - J_hold) / (J_reference - J_hold)
M     = min(1, max(0, raw M))
S     = quality of the record and handover, judged by an AI model (AI SME V2), 0 to 1; only in mode ai_sme
```

`J_hold` and `J_reference` are the frozen calibration of the task. A task is calibrated only if
`J_reference - J_hold >= 0.020`.

| Mode | `score`, 0 to 100 | `score_kind` | Needs |
|---|---|---|---|
| **`deterministic`** (default) | `100 * (20 D + 50 M) / 70` | `deterministic` | nothing: no key, no model, no network |
| **`ai_sme`** (optional) | `20 D + 50 M + 30 S` | `full_ai_sme` | an AI SME V2 result for exactly this record |

`reward = score / 100`, from 0 to 1, for platforms that expect a fraction. The two scores are different quantities, although both
go to 100. Never compare, average or mix them. Always show `score_kind` beside the number.

**The switch** is `--mode deterministic|ai_sme` or the variable `WARD_GRADING_MODE`. The flag wins over the variable. Without
either, or with an empty variable, the mode is `deterministic`. Any other value is a `CONFIG_ERROR`. The names of Stage 1,
`practice` and `full`, still work as input. A test entry should not fix `--mode`, or the user's variable has no effect.

Rules for `ai_sme`:

- S is never invented and never replaced. There is no fall back to the deterministic score.
- **The verifier never calls a model.** The judge is a step of its own (`ward/README-BUILD.md`, section 5). Its result comes
  back with `--sme-result DIR`. To write the input of that step and grade later, ask for it with `--sme-packet-only`: the status
  is then `JUDGE_PENDING`.
- With neither of the two the status is `CONFIG_ERROR`, reason `ai_sme_enabled_but_no_judge_configured`, and the message names
  the settings. A key in the environment of the verifier is not a judge and is not used.
- The verifier takes only the votes from the stored result. It builds the criteria again from the sealed evidence, checks every
  vote against them and computes S again. A result that is incomplete, not live, of another rubric or of another record is
  refused: `UNGRADED`, reason `ai_sme_refused`.
- One rule of Stage 1, unchanged: after 28 rounds without a handover, or with an empty one, `S = 0` and no judge is needed. It is
  the only S that does not come from an AI SME result, and `S_source` says `rule_no_handover`. It applies only when
  `--sme-result` or `--sme-packet-only` was given.

**Live judge integration is UNVERIFIED in this release.** The mode was tested with recorded results and with a stand-in model on
127.0.0.1. No model was called.

### Statuses

| `status` | Meaning | `reward.json`, `score.json` | Exit code |
|---|---|---|---|
| `DETERMINISTIC_GRADED` | valid deterministic score | yes | 0 |
| `AI_SME_GRADED` | valid score with AI SME | yes | 0 |
| `JUDGE_PENDING` | `--sme-packet-only`: D and M are known, S is not | no | 0 |
| `DIAGNOSTIC_ONLY` | the task has no admitted calibration | no | 0 |
| `UNGRADED` | the evidence is incomplete, lost, malformed, not sealed, changed after the seal, or of another task or trial; a rule is broken; the AI SME result was refused; or the verifier failed. See `invalid_reason` | no | 0 |
| `CONFIG_ERROR` | the settings are wrong; the evidence was not looked at. The message is also on stderr | no | **2** |

Settings that give a `CONFIG_ERROR`: `unknown_grading_mode`, `ai_sme_enabled_but_no_judge_configured`, `sme_result_not_found`,
`sme_result_and_packet_only`, `deterministic_mode_takes_no_ai_sme_setting`.

"No reward" is a result of its own. An adapter must pass on `status` and `invalid_reason` and must not record a score of 0
for it. If a platform cannot express "no reward", send its error or invalid state; if it forces a number, send 0 together
with the status and leave the episode out of every average.

### What the seal shows, and what it does not

The verifier checks the seal with the trial secret (section 7). It refuses (`UNGRADED`, no reward):

| `invalid_reason` starts with | When |
|---|---|
| `evidence_unsealed` | there is no `seal.json` |
| `no_trial_secret` | the verifier was not given the trial secret, or it is too short |
| `evidence_tampered` | any file was changed, removed, added or swapped after the seal; the seal itself was changed or made with another secret; or the sealed labels, handover, answer key or event log disagree with each other |
| `evidence_malformed` | a file does not have the form that the hospital writes: `events.jsonl` with a line that is no JSON object, lacks a field, has a wrong type or an unknown kind (the reason gives the line number), or a damaged `sealed.json` or `state.json` |
| `identity_mismatch: task`, `unknown_task` | the evidence is of another task |
| `identity_mismatch: trial` | `--trial` was given and the evidence is of another trial |

It does not detect:

- a change by the person who runs the trial. **That person has the trial secret** and can seal a false folder again, or start a
  trial with a secret of their choice. The seal catches damage, mix-ups, and changes by anybody who does not have the secret;
- genuine evidence of another trial of the same task, unless `--trial` is given;
- how the course was played: by which agent, with what help, or after how many attempts;
- a change to `reward.json`, `score.json` or `details.json` after grading;
- who wrote an AI SME result. The verifier checks that the votes fit this record and this rubric, not that a model gave them.

So a score is never independently authenticated. `details.json`, `score.json` and the line that the verifier prints say it in a fixed
field: `"authentication": "local run; not independently authenticated"`. `reward.json` holds numbers only, because platforms read
it that way. Whoever shows a score must show this statement with it.

### Verifier interface

```bash
ward-verify --task NAME --evidence DIR --out DIR [--trial ID] \
    [--mode deterministic|ai_sme] [--sme-result DIR | --sme-packet-only]
```

| Folder | Default | Content |
|---|---|---|
| `--evidence` | `$WARD_EVIDENCE_DIR`, `/var/lib/ward/evidence` | copy of the evidence folder (read only is fine) |
| `--private` | `$WARD_PRIVATE_DIR`, else the data in the image | only without the image: `expected.json` and `calibration.json` of one task |
| `--out` | `$WARD_OUT_DIR`, `/logs/verifier` | written by the verifier |
| `--sme-result` | `$WARD_SME_RESULT` | the folder with `result.json` and `votes.json` from the judge step |

| Output | When | Content |
|---|---|---|
| `reward.json` | valid grade only | `{"reward": x}` |
| `score.json` | valid grade only | `schema` (`dward.score.1`), `authentication, score_kind, score, max_score` (100), `reward, formula, D, M, raw_M, S`. S is null in mode `deterministic`. Mode `ai_sme` adds `S_source` (`ai_sme_result` or `rule_no_handover`) and `judge` (model, effort, rubric) |
| `details.json` | always | `schema` (`dward.grade.2`), `authentication, grading_mode, score_kind, status, valid, invalid_reason, score, max_score, reward, D, M, raw_M, S, S_source, J_A, J_N, J_O, gap, diagnostics, provenance, sme`, ... Private: it holds evaluator values. After an early refusal only the first fields are there |
| `sme/record/` | `--sme-packet-only` | the blinded input of the judge step |

`--task` (or `WARD_TASK_ID`) pins the task: evidence of any other task is `UNGRADED` (`identity_mismatch: task`). Evidence that
names a task this verifier does not hold is `UNGRADED` (`unknown_task`). A test entry must always give the task. `--trial` (or
`WARD_TRIAL_ID`) pins the trial in the same way; it is optional.

Exit code 0 means the verifier ran, not that a reward exists. Exit code 2 is a `CONFIG_ERROR`. Read `reward.json` or `status`.

From Python: `ward_verifier.entrypoint.grade_folder(evidence, private, out, mode=None, sme_result=None, task=None, trial=None, sme_packet_only=False)` does
the same and returns the content of `details.json`.

## 9. Running the roles

| Role | Image | Command | Settings |
|---|---|---|---|
| Workstation | `diabetes-ward-main:1.0.0rc1` | stays idle; run the agent as user `doctor` in `/workspace` | `WARD_URL` |
| Hospital | `diabetes-ward-hospital:1.0.0rc1` | `ward-hospital serve` (default) | **`WARD_TASK_ID`** (required, no default), `WARD_TASKS_DIR` (`/var/lib/ward/tasks`), or `WARD_TASK_DIR` for one task folder elsewhere; `WARD_EVIDENCE_DIR`, `WARD_HOST` (`0.0.0.0`), `WARD_PORT` (`8080`), `WARD_ADMIN_PORT` (`8081`, loopback only), `WARD_TRIAL_ID` (default: random; section 7), `WARD_TRIAL_SECRET_FILE` or `WARD_TRIAL_SECRET` (default: the hospital makes one; section 7) |
| Verifier | `diabetes-ward-verifier:1.0.0rc1` | `ward-verify --task NAME` | `WARD_TASK_ID`, `WARD_TRIAL_ID`, the trial secret (section 7), the folders above |

The hospital image holds the answers of all three tasks, the verifier image their grading data. Never run an agent in either. What exactly: `ward/docs/TRUTH_INVENTORY.md`.

Every location is a setting. The hospital writes only to the evidence folder and, if no secret is
supplied, to `/var/lib/ward/secret`. It needs no privileged mode, no host mount,
no tmpfs, no network route out and no fixed user id. Recommended: no route out for workstation and hospital except the one
between them, no network for the verifier, dropped capabilities, `no-new-privileges`.

The hospital and the verifier image run as user 10001. The verifier must be able to read the evidence copy and to write the
output folder; for a host folder, open it to that user or pass `--user`.

Resources of the Stage 1 profile: workstation 1 CPU and 1 GB, hospital 2 CPU and 4 GB, verifier 1 CPU and 2 GB; 1800 s for
the agent, 120 s for `finalize`, 600 s for the verifier.

How to get a built task: `ward/README-BUILD.md`.

## 10. What an adapter may and may not do

May: choose how the agent is prompted and how commands reach the hospital, wrap the API in tools, add platform metadata,
set time and resource limits, choose the mode.

May not: change the instruction's rules, observations, budgets or actions; show anything of section 4 "Never shown"; act or
hand over on the agent's behalf; compute its own D, M or reward; turn a missing grade into a number without saying so.
