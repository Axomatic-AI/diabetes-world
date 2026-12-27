![Diabetes Ward by Axomatic AI: reproducible evaluation for healthcare AI agents](../docs/assets/ward_banner.png)

# Diabetes Ward

by Axomatic AI. Version 1.0.0rc1 (release candidate).

A reproducible evaluation environment and task collection for healthcare AI agents.

**Synthetic patients, research use, not medical advice.** Not a clinical validation.

An agent takes over a simulated diabetes ward. It labels 50 intake records, manages 20 people for 28 rounds of 12 hours,
and hands over.

| Task | Charts the agent may open per round | Dose changes per round |
|---|---|---|
| `diabetes-ward-001` | 8 | 4 |
| `diabetes-ward-002` | 10 | 5 |
| `diabetes-ward-003` | 8 | 4 |

![Diagram of one episode: intake of 50 records, 28 ward rounds of 12 hours in which the agent reads the sheet of 20 people, reviews 8 or 10 charts and makes 4 or 5 dose changes, then a handover. Agent, hospital and verifier are separate containers.](../docs/assets/ward_episode.png)

## What you get

- **A realistic long task.** One episode is 50 intake diagnoses, 28 rounds of care for 20 people over 14 simulated days, notes and a
  handover. Chart reviews and dose changes are limited in every round, so the agent must decide who needs attention.
- **Patients that respond.** Every dose change feeds a glucose simulator, Diabetes World. Today's decision shapes tomorrow's ward.
- **Grading you can repeat.** The default score is deterministic: no model call, no key, no network. The same record always gets
  the same score.
- **Separated roles.** Agent, hospital and verifier run in three containers. The agent never sees the true glucose or the answers,
  and each trial's evidence is sealed with a fresh secret.
- **One verifier, three frameworks.** Harbor, HUD and Prime Intellect packages use the same tasks, images and grading.

## Quickstart

Three steps. No model, no API key and no Python setup needed. It works on **Windows** (inside WSL2) and **Linux**. Mac is not tested.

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

### Step 2. Install Harbor and get the tasks

Copy and paste these lines. `uv` is a small installer that also brings the right Python. On a slow connection this takes several minutes:

```bash
cd ~
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env
uv tool install --python 3.12 harbor==0.31.0
git clone https://github.com/Axomatic-AI/diabetes-world
```

### Step 3. Run your first ward

A small example agent plays one full task, so you can see that everything works. No model and no API key:

```bash
cd ~/diabetes-world/ward/harbor
PYTHONPATH=../examples harbor run -p tasks -i diabetes-ward-001 -a hold_agent:HoldAgent -e docker
```

The first run also downloads three Docker images. It worked if the result shows `Mean: 0.057`. That is a score of 5.71 out of 100. It is
low on purpose: this agent labels everyone `no_diabetes` and changes nothing for 28 rounds.

### Use it with your model

Harbor connects the agent for you: `-a` names the agent, `-m` the model. Your key, your cost.

Claude Code:

```bash
export ANTHROPIC_API_KEY=YOUR_KEY
harbor run -p tasks -i diabetes-ward-001 -a claude-code -m anthropic/claude-opus-5-6 -e docker
```

Any other model, for example from OpenAI, with Harbor's own agent `terminus-2`:

```bash
export OPENAI_API_KEY=YOUR_KEY
harbor run -p tasks -i diabetes-ward-001 -a terminus-2 -m openai/MODEL -e docker
```

Replace `YOUR_KEY` and `MODEL`. For all three tasks, leave out `-i diabetes-ward-001`
and add `-n 1`.

The agent has internet only while Harbor installs it. While it plays, it reaches the ward and the API of its own model, nothing else.
`claude-code` and `terminus-2` were checked with a stand-in model, not with a paid one. Harbor's other agents are not tested.

The images `ghcr.io/axomatic-ai/diabetes-ward-{main,hospital,verifier}:1.0.0rc1` are published.
The task folders name them; Docker pulls them at the first run.

### If something goes wrong

| You see | Do this |
|---|---|
| `The command 'docker' could not be found in this WSL 2 distro` | Turn on **Ubuntu** in Docker Desktop (Step 1, point 4), wait a few seconds and try again |
| `Cannot connect to the Docker daemon` | Start Docker Desktop and wait until it says it is running |
| `permission denied` and `docker.sock` | Windows: close every Ubuntu window and open a new one. Linux: add your user to the `docker` group and sign in again |
| `parameter name 'LsSf'` | You are in PowerShell. Use the Ubuntu window |
| `0x80370102` when Ubuntu starts | Turn on virtualization in the BIOS settings of your computer, then restart |
| `harbor: command not found` | Run `source ~/.local/bin/env` |
| `No module named 'hold_agent'` | Run `cd ~/diabetes-world/ward/harbor` first |

**These are public evaluation tasks, not held-out instances.** All three images are public. The task patients and answers
are not files of this repository: they are distributed inside the public hospital image (grading data in the verifier
image), so anyone can read them. **Do not give an agent access to Docker.**

No image holds a key: a fresh secret is made for each trial. It guards the evidence files during a run; it does not
authenticate a score.

## Write your own agent

The agent works inside the task's container and uses one command, `ward`. Every command prints JSON; `ward help` lists them.

| File | What it is |
|---|---|
| [tasks/instruction.md](tasks/instruction.md) | The text the agent is given |
| [CONTRACT.md](CONTRACT.md) | The agent interface: commands, observations, budgets, grading rules |
| [examples/hold_agent.py](examples/hold_agent.py) | A complete minimal Harbor agent. It labels everyone `no_diabetes`, holds every setting and hands over |
| [runtime/ward_client](runtime/ward_client/cli.py) | The source of the `ward` command (standard library only) |

The agent has internet only while Harbor installs it. While it plays, it reaches the ward and the API of its own model, nothing else.
An agent has 1800 seconds per task.

## Reference points

Two of the baselines; all of them are in the [evaluation report](EVALUATION.md#scripted-baselines).

| Player | Task 001 | Task 002 | Task 003 | Distributed |
|---|---|---|---|---|
| Example agent (holds every setting), observed | 5.71 | 5.71 | 5.71 | yes |
| Scripted reference rule, reported | 91.43 | 90.29 | 92.57 | no |

## HUD

Step by step, with help for errors: [Diabetes Ward on HUD](adapters/hud/README.md#quickstart). In short, after Steps 1 and 2 above, with
Compose 2.24 or newer:

```bash
cd ~/diabetes-world
uv venv --python 3.12 venv
uv pip install --python venv hud==0.6.27
for i in main hospital verifier; do
  docker pull ghcr.io/axomatic-ai/diabetes-ward-$i:1.0.0rc1
  docker tag ghcr.io/axomatic-ai/diabetes-ward-$i:1.0.0rc1 diabetes-ward-$i:1.0.0rc1
done
```

```bash
./venv/bin/python ward/adapters/hud/build.py --out ~/ward-hud
./venv/bin/python ward/adapters/hud/run.py --project ~/ward-hud --task 001
```

It plays the public example agent. The environment is also deployed on HUD ([taskset](https://www.hud.ai/tasksets/f08c7ff2-6494-48f7-b4fd-f1bef032b43c)); no task has been played there yet.

## Source and images

| Folder | Content |
|---|---|
| [runtime](runtime) | The `ward` command and the hospital (simulator) |
| [verifier](verifier) | The grader, including the optional AI record review |
| [images](images) | The three Dockerfiles ([how they are built](README-BUILD.md)). The hospital and verifier builds need task files that are not in this repository, so they cannot be rebuilt from it alone |
| [adapters/hud](adapters/hud/README.md), [adapters/prime](adapters/prime/README.md) | HUD and Prime Intellect packaging. Hosted runs are not verified |

Registry digests of the release images start with: main `6d00e0d27c48`, hospital `c8d438b1fa5c`,
verifier `19e942000159`.

## The result

For each trial, in `jobs/<job>/<trial>/verifier/`:

| File | Content |
|---|---|
| `reward.json` | The score divided by 100. **No file means no valid grade, not 0** |
| `details.json` | Status, score, D, M and checks. It holds evaluator values: do not show it to an agent |

Grading is **deterministic** by default: offline, no AI judge, no key.

    score = 100 * (20 * D + 50 * M) / 70

D is the share of the 50 intake labels that are right. M is where the glucose course of the 20 managed people falls between
"change nothing" (0) and a scripted reference clinician (1). The notes and the handover are required but their quality is not
scored. The example agent gets D = 0.2 and M = 0, a score of 5.71.

The [AI SME V2](#ai-sme-v2--beyond-clinical-outcomes) review of the written record is optional and off by default (`--mode ai_sme` on the verifier, with your own judge and
key). **Its live judge integration is unverified.** Its score is a different quantity: never compare it with a deterministic
one. See [CONTRACT.md](CONTRACT.md).

## Results of a small pilot

<img src="../docs/assets/ward_scores.png" width="860" alt="Bar chart of the deterministic score out of 100. Means over nine runs per model: Opus 41.73, Sonnet 22.56.">

### Where the agents struggled

Models: Claude Opus 5.6 (`claude-opus-5-6`) and Claude Sonnet 5.6 (`claude-sonnet-5-6`), both at high reasoning effort. "Opus" and
"Sonnet" on this page mean these two.

- **Active, but worse than no change.** Sonnet managed glucose worse than the no-change baseline in 3 of 9 runs, despite
  making 110, 110 and 135 setting changes in them.
- **Better care, missed diagnoses.** Opus beat that baseline in all 9 runs, yet missed 57.8% of type 1 cases at
  intake. Sonnet missed 70.0%.
- **The gap is in management.** It accounts for 18.09 of the 19.17 points between their averages (94.4%). Overall intake
  accuracy was 71.6% for Opus and 67.8% for Sonnet.

[Calculations and observed examples](EVALUATION.md#where-the-agents-struggled)

18 matched runs: two models, three tasks, three runs each, rescored from their records with the deterministic grading. No run
was repeated.

**How to read this.** A small development pilot: 18 runs on three public tasks. The scripted baselines are strong, and even a
simple one outscores most of these runs. The numbers do not rank models in general or show clinical competence. Every run, every
baseline and the method: [methodology and evaluation report](EVALUATION.md).

### AI SME V2 | Beyond Clinical Outcomes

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

[Rubric](verifier/sme_v2/rubric.py) · [Implementation](verifier/sme_v2) · [Historical results](EVALUATION.md#ai-sme-v2-historical-results)

Shown separately, because it is a different quantity: the historical full evaluation of the same runs, which adds an AI review
of the written record.

<img src="../docs/assets/ward_scores_historical.png" width="760" alt="Historical full score out of 100, including an AI review. Means over nine runs per model: Opus 57.33, Sonnet 44.10.">

## Limits of a local run

- **A locally generated score is not independently authenticated.** Whoever runs Docker on the machine can read the answers
  and change the result files.
- These are public evaluation tasks. A model may have seen them. They are not held-out instances.
- The scripted baselines are strong. A good M does not by itself show that an agent read the charts well: see the
  [evaluation report](EVALUATION.md).
- The gap between "change nothing" and the reference is small, so M is sensitive.
- `-a oracle` does not work: the scripted reference is not published.
