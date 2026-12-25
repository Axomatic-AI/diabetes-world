# Diabetes Ward (Verifiers environment)

A reproducible evaluation environment and task collection for healthcare AI agents.

Diabetes Ward, powered by Diabetes World, by Axomatic AI. Synthetic patients, research use, not medical advice.

One combined package covering three agent tasks: `diabetes-ward-001`, `-002`, `-003`, on Diabetes World
(simulator identical to release 0.1.0rc3). The agent labels 50 intake records, manages 20 people for 14 days and hands over. The default grade is
deterministic: score out of 100 = `100 * (20 D + 50 M) / 70`. The reward is that score divided by 100. It needs no key,
model call or judge.

These are **public evaluation tasks, not held-out instances**: the images, with their synthetic patients and answers,
are public. **Scores you compute locally are not independently authenticated.** Each trial seals its evidence with a
fresh secret that the workstation never gets; this protects a run from the agent, not from whoever runs it.

**Grading switch.** `WARD_GRADING_MODE=deterministic|ai_sme`, set in the shell that runs `vf-run`, is passed to the
verifier. Unset means `deterministic`. `ai_sme` is optional and off by default. Without a configured judge it is a
configuration error: the rollout fails with `CONFIG_ERROR` and there is no reward or score. This package supplies no
judge and no credentials, and runs the verifier without a network. Live judge grading is unverified.

The package holds code and the public task descriptions. It holds no patient, label, calibration or control result.
The task data are in the hospital and verifier images.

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

## Needs

- Linux, Python 3.11 to 3.14, Docker Engine 28 or later with Compose v2.
- The images `diabetes-ward-main`, `diabetes-ward-hospital`, `diabetes-ward-verifier` at `1.0.0rc1`
  (`ward/README-BUILD.md`). To get the published images under these names:

```bash
for i in main hospital verifier; do
  docker pull ghcr.io/axomatic-ai/diabetes-ward-$i:1.0.0rc1
  docker tag ghcr.io/axomatic-ai/diabetes-ward-$i:1.0.0rc1 diabetes-ward-$i:1.0.0rc1
done
```

## Build and install

From the repository root (the build needs `uv`):

```bash
python ward/adapters/prime/build.py --out dist                  # wheel and source archive
python ward/adapters/prime/tests/test_package.py dist           # scans both for hidden truth and private paths
python -m venv venv && ./venv/bin/pip install dist/diabetes_ward-1.0.0rc1-py3-none-any.whl
```

`requirements.lock` lists the versions the local check ran with.

## Verified local command

From the repository root, after the install. No model and no key: the example agent labels every record `no_diabetes`,
changes nothing for 28 rounds and hands over, through the agent's shell tool.

```bash
./venv/bin/python ward/adapters/prime/examples/scripted_model.py --run --task diabetes-ward-001
```

It ends with `1/1 episodes ok, mean reward 0.057` (a low score is expected from this policy). The first run downloads
the chat loop's Python packages from PyPI. `--mode stop` plays nothing and must end with no reward. Other arguments are
passed to `vf-run`; results go to `outputs/`.

## Use it with a model

Your model and your OpenAI-compatible endpoint. This has not been run: no model was called.

```bash
./venv/bin/vf-run diabetes-ward -m MODEL --client.base-url URL --client.api-key-var YOUR_KEY_VAR \
  --env.agent.runtime.type subprocess -c 1
```

Always pass `--client.base-url`: without it `vf-run` calls Prime Inference.

## Settings

| Flag | Default | Meaning |
|---|---|---|
| `--env.taskset.tasks` | all three | task names |
| `--env.taskset.task.image-prefix` | empty (local images) | for example `registry.example/team/` |
| `--env.taskset.task.image-tag` | `1.0.0rc1` | tag of the three images |
| `--env.taskset.task.project-prefix` | `diabetes-ward` | start of container and network names |

## Results

`rewards.reward` is the verifier's `reward.json`. `metrics` holds `score`, `max_score`, `D`, `M`. `info.ward` holds
`status`, `grading_mode`, `score_kind` and `score`. A rollout without a valid grade is an error with its status (for example `UNGRADED`), not a 0.
Leave such rollouts out of averages. Never mix deterministic and `ai_sme` scores.

## What a public listing would need (none of this was done)

1. A Prime account, the `prime` CLI, `prime login`, an owning team, then `prime env push`.
2. The three images pushed to a public registry, and `--env.taskset.task.image-prefix` pointing there.
3. An evaluator with a local Docker daemon. This package drives Docker on the evaluator. Whether a Prime hosted
   evaluation can give it one is not verified; if not, a further adapter would have to run the three roles as Prime
   service VMs (Prime Compose rejects `tmpfs`, `pids_limit`, `cap_drop`, `security_opt` and network options).
4. A model endpoint and key for the policy. AI SME grading, if wanted, is a separate and unverified step.

No standalone Diabetes World listing is part of this package.
