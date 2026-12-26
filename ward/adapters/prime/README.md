![Diabetes Ward by Axomatic AI: reproducible evaluation for healthcare AI agents](https://huggingface.co/datasets/axomatic/diabetes-ward/resolve/main/figures/social-ward.png)

# Diabetes Ward

A reproducible evaluation environment and task collection for healthcare AI agents, by Axomatic AI. It runs on Diabetes World, our
simulator of insulin decisions.

An agent takes over a simulated diabetes ward. It labels 50 people at intake, looks after 20 of them for 14 days and writes a handover.
Chart reviews and dose changes are limited in every round, and patients respond to each decision.

**Synthetic patients, research use, not medical advice.**

![Diagram of one episode: intake of 50 records, 28 ward rounds of 12 hours in which the agent reads the sheet of 20 people, reviews 8 or 10 charts and makes 4 or 5 dose changes, then a handover. Agent, hospital and verifier are separate containers.](https://huggingface.co/datasets/axomatic/diabetes-ward/resolve/main/figures/ward-episode.png)

**It runs on your own machine.** This Verifiers environment starts three Docker containers next to the evaluator. Prime hosted
evaluations are not verified.

## Tasks

| Task | Chart reviews per round | Dose changes per round |
|---|---|---|
| `diabetes-ward-001` | 8 | 4 |
| `diabetes-ward-002` | 10 | 5 |
| `diabetes-ward-003` | 8 | 4 |

One episode has three steps:

1. **Intake.** Label 50 people as type 1, type 2, prediabetes or no diabetes. One submission, final.
2. **Ward care.** Manage 20 people with type 1 diabetes for 28 rounds of 12 hours.
3. **Handover.** Write what the next doctor needs to know.

## Quickstart

Three steps. No model, no API key, no Prime account and no Python setup needed. It works on **Windows** (inside WSL2) and **Linux**. Mac is
not tested.

### Step 1. Prepare your computer

**On Windows 10 or 11.** The package needs Linux, and Windows can run Linux in a window of its own. This is called WSL2. Set it up once:

1. Right-click the Start button and open **Terminal (Admin)** or **PowerShell (Admin)**. Type this, then restart the computer:

   ```powershell
   wsl --install
   ```

   If it only prints help text, WSL is already there. Then type `wsl --install -d Ubuntu`.

2. Open **Ubuntu** from the Start menu. The first time, choose a user name and a password. Nothing appears while you type the password.
   That is normal: type it and press Enter.
3. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it.
4. In Docker Desktop open **Settings > Resources > WSL Integration**, turn on **Ubuntu** and click **Apply**.

From here on, type every command in the **Ubuntu** window, not in PowerShell.

**On Linux.** Install Docker Engine 28 or later with Compose v2.

**Check it.** This must print a version number of 28 or higher:

```bash
docker version --format '{{.Server.Version}}'
```

### Step 2. Install Diabetes Ward

Copy and paste these lines. `uv` is a small installer that also brings the right Python. On a slow connection this takes several minutes:

```bash
cd ~
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env
uv tool install prime
prime env pull axomatic/diabetes-ward --target diabetes-ward
cd diabetes-ward
uv venv --python 3.12 venv
uv pip install --python venv .
```

### Step 3. Run your first ward

A small scripted agent plays one full task, so you can see that everything works:

```bash
./venv/bin/python examples/scripted_model.py --run --task diabetes-ward-001 \
  --env.taskset.task.image-prefix ghcr.io/axomatic-ai/
```

The first run also downloads three Docker images. It worked if the last line starts with:

```text
1/1 episodes ok, mean reward 0.057
```

That is a score of 5.71 out of 100. It is low on purpose: this agent labels everyone `no_diabetes` and changes nothing for 28 rounds.

### If something goes wrong

| You see | Do this |
|---|---|
| `The command 'docker' could not be found in this WSL 2 distro` | Turn on **Ubuntu** in Docker Desktop (Step 1, point 4), wait a few seconds and try again |
| `Cannot connect to the Docker daemon` | Start Docker Desktop and wait until it says it is running |
| `permission denied` and `docker.sock` | Windows: close every Ubuntu window and open a new one. Linux: add your user to the `docker` group and sign in again |
| `parameter name 'LsSf'` or `No module named 'fcntl'` | You are in PowerShell. Use the Ubuntu window |
| `0x80370102` when Ubuntu starts | Turn on virtualization in the BIOS settings of your computer, then restart |
| `uv: command not found` or `prime: command not found` | Run `source ~/.local/bin/env` |
| `./venv/bin/python: No such file or directory` | Run `cd ~/diabetes-ward` first |

## Use it with your model

You need a model with tool calling behind an OpenAI-compatible endpoint, and you pay its cost. Replace three words:

- `YOUR_KEY`: your API key
- `MODEL`: the model name your provider uses
- `URL`: your provider's API address, for example `https://api.openai.com/v1`

```bash
cd ~/diabetes-ward
export MY_KEY=YOUR_KEY
./venv/bin/vf-run diabetes-ward -m MODEL --client.base-url URL --client.api-key-var MY_KEY \
  --env.agent.runtime.type subprocess -c 1 --env.taskset.task.image-prefix ghcr.io/axomatic-ai/
```

This runs all three tasks. For one task, add `--env.taskset.tasks diabetes-ward-001`.

Always pass `--client.base-url`: without it `vf-run` calls Prime Inference, which bills your account. We tested this package with the
scripted example agent, not with a live model.

## Score

`100 * (20 D + 50 M) / 70`, deterministic: no model call, no key. The reward is the score divided by 100.

- **D** is the share of correct intake labels.
- **M** is the glucose result between "change nothing" (0) and a scripted reference clinician (1), limited to that range.
- An incomplete or invalid episode gets **no reward**, which is not a zero. Leave it out of averages.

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

## AI SME V2 historical results

AI SME V2 read the written records of the same 18 pilot runs in December 2026. The full score is `20 D + 50 M + 30 S`, where S is the
AI SME result from 0 to 1. **It is a different quantity from the deterministic score: do not compare them.**

| Mean over 9 runs | Opus | Sonnet |
|---|---|---|
| Diagnosis (of 20) | 14.31 | 13.56 |
| Management (of 50) | 14.90 | 2.23 |
| AI SME (of 30) | 28.12 | 28.31 |
| **Full score (of 100)** | **57.33** | **44.10** |

To request AI SME, set `WARD_GRADING_MODE=ai_sme`. This package supplies no judge, so a run then stops with `CONFIG_ERROR` and gets no
score.

## Settings and results

| Flag | Default | Meaning |
|---|---|---|
| `--env.taskset.tasks` | all three | task names |
| `--env.taskset.task.image-prefix` | empty (local images) | where the images come from, for example `ghcr.io/axomatic-ai/` |
| `--env.taskset.task.image-tag` | `1.0.0rc1` | tag of the three images |
| `--env.taskset.task.project-prefix` | `diabetes-ward` | start of container and network names |

`rewards.reward.score` holds the reward. `metrics` holds `score`, `max_score`, `D` and `M`. `info.ward` holds the status and the grading mode.
Results are saved in `outputs/`.

## Limits

- **Public tasks, not held-out ones:** the answers are inside the hospital and verifier images. The agent in a run cannot see them.
- **A score from your own machine is not independently authenticated.**
- **Only the built-in tool-only chat loop is accepted.** Another harness could run code next to the hidden results, so it is refused.
- **Release candidate:** package 1.0.0rc2 with Ward 1.0.0rc1, with a simulator identical to Diabetes World release 0.1.0rc3, tested with `verifiers==0.5.2`.

## Links

[GitHub: code and playground](https://github.com/Axomatic-AI/diabetes-world) ·
[Evaluation report](https://github.com/Axomatic-AI/diabetes-world/blob/main/ward/EVALUATION.md) ·
[Hugging Face: Ward](https://huggingface.co/datasets/axomatic/diabetes-ward) ·
[Diabetes World](https://huggingface.co/spaces/axomatic/diabetes-world) ·
[Diabetes Data](https://huggingface.co/datasets/axomatic/diabetes-data) ·
[Harbor](https://hub.harborframework.com/datasets/axomatic/diabetes-ward-v1)
