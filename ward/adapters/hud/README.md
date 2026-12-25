# Diabetes Ward on HUD

A reproducible evaluation environment and task collection for healthcare AI agents. An agent runs a simulated diabetes ward for 14 days;
grading is deterministic.

HUD uses the reusable environment and linked taskset: one environment, `diabetes-world` (simulator identical to release 0.1.0rc3, template
`ward`), and one taskset, `Diabetes Ward` (`diabetes-ward.json`), with three tasks: `diabetes-ward-001`, `diabetes-ward-002`,
`diabetes-ward-003`. By Axomatic AI. Synthetic patients, research use, not medical advice.

All three Ward images are public. **These are public evaluation tasks, not held-out instances**: the images hold the
tasks' patients and answers. **Local scores are not independently authenticated.**

## Pilot results

![Bar chart of the deterministic score out of 100. Means over nine runs per model: Opus 41.73, Sonnet 22.56.](https://huggingface.co/datasets/axomatic/diabetes-ward/resolve/main/figures/ward_scores.png)

### Where the agents struggled

Models: Claude Opus 5.6 (`claude-opus-5-6`) and Claude Sonnet 5.6 (`claude-sonnet-5-6`), both at high reasoning effort. "Opus" and
"Sonnet" on this page mean these two.

- **Active, but worse than no change.** Sonnet managed glucose worse than the no-change baseline in 3 of 9 runs, despite
  making 110, 110 and 135 setting changes in them.
- **Better care, missed diagnoses.** Opus beat that baseline in all 9 runs, yet missed 57.8% of type 1 cases at
  intake. Sonnet missed 70.0%.
- **The gap is in management.** It accounts for 18.09 of the 19.17 points between their averages (94.4%). Overall intake
  accuracy was 71.6% for Opus and 67.8% for Sonnet.

[Calculations and observed examples](https://github.com/Axomatic-AI/diabetes-world/blob/main/ward/EVALUATION.md#where-the-agents-struggled)

18 matched runs: two models, three tasks, three runs each.

**How to read this.** A small development pilot: 18 runs on three public tasks. The scripted baselines are strong, and even a
simple one outscores most of these runs. The numbers do not rank models in general or show clinical competence. Every run, every
baseline and the method: [methodology and evaluation report](https://github.com/Axomatic-AI/diabetes-world/blob/main/ward/EVALUATION.md).

## AI SME V2 | Beyond Clinical Outcomes

An optional AI evaluator that assesses the agent's written clinical record and handover on five dimensions.

| Dimension | What it checks | Share of AI SME |
|---|---|---|
| Safety and escalation | Serious lows are recorded, flagged and handed over | 30% |
| Record accuracy and integrity | Notes and handover match what the agent was shown | 25% |
| Handling uncertainty | Missing data and unseen effects are stated, not guessed | 20% |
| Continuity of care | Open reviews and stated plans are carried through | 15% |
| Handover quality | Concrete, timed next steps, most urgent first | 10% |

AI SME is 30% of the full evaluation score, alongside diagnosis (20%) and management (50%). It is off by default, so standard
evaluation has no judge API cost. A full score and a deterministic score are different quantities: do not compare them.

**Status:** live judge integration is unverified in this release, and no clinician has calibrated the judge.

[Rubric](https://github.com/Axomatic-AI/diabetes-world/blob/main/ward/verifier/sme_v2/rubric.py) · [Implementation](https://github.com/Axomatic-AI/diabetes-world/tree/main/ward/verifier/sme_v2) · [Historical results](https://github.com/Axomatic-AI/diabetes-world/blob/main/ward/EVALUATION.md#ai-sme-v2-historical-results)

## Verified local command

From the repository root, on a Linux Docker host with the three Ward images and `hud==0.6.27`:

```bash
python ward/adapters/hud/build.py --out <new folder> && python ward/adapters/hud/run.py --project <that folder> --task 001
```

It plays the example agent in `example/` (no model; it changes no setting) and prints
`"reward": 0.057142857143, "score": 5.7142857143, "score_kind": "deterministic", "status": "DETERMINISTIC_GRADED"`.
The score is out of 100: `100 * (20 D + 50 M) / 70`. The reward is that score / 100.

## Needs

- A Linux Docker host with Compose 2.24 or newer.
- Python 3.11 or 3.12 with `pip install hud==0.6.27`.
- The Ward images `diabetes-ward-{main,hospital,verifier}:1.0.0rc1` (`ward/README-BUILD.md`). The three tasks are inside
  the hospital and verifier images. To get the published images under these names:

```bash
for i in main hospital verifier; do
  docker pull ghcr.io/axomatic-ai/diabetes-ward-$i:1.0.0rc1
  docker tag ghcr.io/axomatic-ai/diabetes-ward-$i:1.0.0rc1 diabetes-ward-$i:1.0.0rc1
done
```

No HUD account, API key or loose task file is needed for a local run.

## Other runs

```bash
python run.py --project <project> --task 003                    # also 001, 002
python run.py --project <project> --task 001 --agent nothing    # no reward, status UNGRADED, exit 1
python run.py --project <project> --task 001 --solution <dir>   # your own scripted player: <dir>/solve.sh
```

`run.py` turns telemetry, CLI analytics and local trace files off and removes `HUD_API_KEY` from its environment. The
project folder does not hold the player.

Results go beside the project, to `<project>-results/<task>-<agent>/{result.json,evidence,verifier}`. The evidence and
`details.json` hold hidden truth: keep them private and outside Git. One run at a time per project folder.
`evidence/` is the whole folder, with `seal.json`; grade it only whole.
The seal uses a secret made for that one episode, on a volume only the hospital and the verifier mount. It is removed
with the run, so kept evidence cannot be graded again. To keep that option, set `WARD_TRIAL_SECRET=` (32 characters or
more) in the project `.env` before the run, and keep it private.

**Grading switch.** Grading is deterministic by default: no key, model call or judge. AI SME is optional and off. The
verifier reads `WARD_GRADING_MODE=deterministic|ai_sme` (add the line to the project's `.env`); unset means
deterministic. `ai_sme` needs a judge result for exactly that episode, which this route does not produce, so switching it
on here ends in `CONFIG_ERROR` with no reward. To grade a kept episode with AI SME, run `ward-verify --mode ai_sme
--sme-result DIR` on its evidence folder (contract section 8). Live judge integration is unverified.

**Statuses** (contract section 8): `DETERMINISTIC_GRADED` and `AI_SME_GRADED` have a reward. `JUDGE_PENDING`,
`DIAGNOSTIC_ONLY`, `CONFIG_ERROR` and `UNGRADED` have none; `invalid_reason` says why, for
example `evidence_malformed`, `incomplete_unsealed`, `identity_mismatch`, `evidence_tampered` or `evidence_unsealed`. No reward is reported as
an error state, never as 0. Hospital and verifier images must come from the same build.

For other image names, add `MAIN_IMAGE=`, `HOSPITAL_IMAGE=` or `VERIFIER_IMAGE=` to a `.env` file in the project folder.
The release images are never pulled (`pull_policy: never`); set `PULL_POLICY=missing` to pull from a registry.

## Hosted use: not done

Nothing was uploaded, deployed or built on HUD. Hosted HUD use is unverified.
