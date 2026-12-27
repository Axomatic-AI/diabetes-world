![Diabetes World by Axomatic AI: simulated diabetes patients for testing AI agents over time](docs/assets/banner.png)

# Diabetes World

Simulated diabetes patients for testing AI agents over time, by Axomatic AI.

**Every patient is synthetic. Research use only. Not medical advice.** Not a general benchmark and not a clinical validation.

| Product | What it is | Version |
|---|---|---|
| [Diabetes World](#diabetes-world-the-simulation-environment) | A Python package and browser playground: follow a simulated adult with type 1 diabetes for 14 days and change insulin settings every 12 hours | 0.1.0rc3 (release candidate) |
| [Diabetes Ward](#diabetes-ward-agent-evaluation-environment) | A reproducible healthcare agent evaluation environment built on it, with three long tasks | 1.0.0rc1 (release candidate) |
| [Diabetes Data](#diabetes-data-synthetic-patients-and-trajectories) | Two tables made with the simulator: 5,000 synthetic patient profiles and 14,000 counterfactual action branches | First release candidate |

Everything runs on your own machine. There is no hosted service: the listings linked at the bottom describe or package these
tools, and hosted runs have not been verified.

![The treatment screen of the Diabetes World playground](environment/docs/screenshots/06-treatment.png)

## Diabetes World: the simulation environment

An open simulator: the Python source, including the simulation engine and its parameters, is in `environment/`. The tool that
creates new patients is not part of it. It runs directly on **Windows** and **Linux**. No Docker, no key and no
Python setup needed. Mac is not tested.

**1. Install `uv`**, a small installer that also brings the right Python. Then close the window and open a new one.

| Your computer | Open | Paste this |
|---|---|---|
| Windows | PowerShell | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| Linux or Mac | Terminal | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |

**2. Download** `diabetesworld-0.1.0rc3-py3-none-any.whl` from the [release page][world-release] into your
Downloads folder.

**3. Start it:**

```bash
cd ~/Downloads
uvx --python 3.12 --from "diabetesworld-0.1.0rc3-py3-none-any.whl[playground]" diabetesworld playground
```

Open http://127.0.0.1:8000 in your browser and choose a patient. To stop, press Ctrl+C in the window.

To use it from Python, save this as `first.py` in the same folder:

```python
from diabetesworld import DiabetesWorld

env = DiabetesWorld()
obs = env.reset("dw-t1d-001")
while not env.done:
    result = env.step("MAINTAIN")   # or BASAL_UP, BASAL_DOWN, MEAL_COVER_UP, MEAL_COVER_DOWN
print(env.metrics()["observed_cgm"]["tir_70_180"])
```

```bash
uv run --python 3.12 --with ./diabetesworld-0.1.0rc3-py3-none-any.whl first.py
```

Instead of the wheel you can install from this repository: `pip install "./environment[playground]"`.

With Docker instead: download the image archive `diabetesworld-0.1.0rc3-image.tar.gz` and `compose.yaml` from the same release page into
your Downloads folder, then:

```bash
cd ~/Downloads
docker load -i diabetesworld-0.1.0rc3-image.tar.gz
docker compose -f compose.yaml up -d --wait     # http://127.0.0.1:8000
```

The container image is also published: `docker pull ghcr.io/axomatic-ai/diabetes-world:0.1.0rc3`.

Read more: [Quickstart](environment/docs/QUICKSTART.md) · [Install](environment/docs/INSTALL.md) ·
[SDK reference](environment/docs/SDK_REFERENCE.md) · [Limitations](environment/docs/LIMITATIONS.md) ·
[Examples](environment/examples/README.md)

## Diabetes Ward: agent evaluation environment

A reproducible evaluation environment and task collection for healthcare AI agents.

An agent takes over a simulated ward: 50 intake diagnoses, 28 rounds of care for 20 adults, notes and a handover. Chart reviews and
dose changes are limited in every round, patients respond to each decision, and grading is deterministic. Agent, hospital and
verifier run in separate containers. The same tasks run through Harbor, HUD and Prime Intellect.

![Diagram of one episode: intake of 50 records, 28 ward rounds of 12 hours in which the agent reads the sheet of 20 people, reviews 8 or 10 charts and makes 4 or 5 dose changes, then a handover. Agent, hospital and verifier are separate containers.](docs/assets/ward_episode.png)

It works on Windows (inside WSL2) and Linux, with Docker. **New to this? Follow the
[step-by-step guide](ward/README.md#quickstart).** Docker pulls the three task images at the first run.

```bash
# after Step 1 of the guide, in the Ubuntu or Linux window
cd ~
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env
uv tool install --python 3.12 harbor==0.31.0
git clone https://github.com/Axomatic-AI/diabetes-world
cd diabetes-world/ward/harbor
PYTHONPATH=../examples harbor run -p tasks -i diabetes-ward-001 -a hold_agent:HoldAgent -e docker   # example agent, no model
```

The example agent changes no setting and calls no model. Its observed score is 5.71 of 100 on each of the three tasks.
How to write your own agent and read the result: [Diabetes Ward](ward/README.md).

**Public evaluation tasks, not held-out instances.** The patients and answers of the three tasks are distributed inside the
public hospital image, so anyone can read them. Grading is deterministic by default: `score = 100 × (20D + 50M) / 70`, where
D is the share of correct intake labels and M the glucose result. The optional [AI SME V2](#ai-sme-v2--beyond-clinical-outcomes)
review of the written record is off by default. **A score you produce locally is not independently authenticated.**

### Results of a small pilot

<img src="docs/assets/ward_scores.png" width="860" alt="Bar chart of the deterministic score out of 100, three runs per model per task. Opus and Sonnet means: task 001, 33.87 and 19.28; task 002, 41.84 and 21.38; task 003, 49.46 and 27.01; all three tasks, 41.73 and 22.56.">

#### Where the agents struggled

Models: Claude Opus 5.6 (`claude-opus-5-6`) and Claude Sonnet 5.6 (`claude-sonnet-5-6`), both at high reasoning effort. "Opus" and
"Sonnet" on this page mean these two.

- **Active, but worse than no change.** Sonnet managed glucose worse than the no-change baseline in 3 of 9 runs, despite
  making 110, 110 and 135 setting changes in them.
- **Better care, missed diagnoses.** Opus beat that baseline in all 9 runs, yet missed 57.8% of type 1 cases at
  intake. Sonnet missed 70.0%.
- **The gap is in management.** It accounts for 18.09 of the 19.17 points between their averages (94.4%). Overall intake
  accuracy was 71.6% for Opus and 67.8% for Sonnet.

[Calculations and observed examples](ward/EVALUATION.md#where-the-agents-struggled)

18 matched runs: two models, three tasks, three runs each, rescored with the default grading.

**How to read this.** A small development pilot: 18 runs on three public tasks. The scripted baselines are strong, and even a
simple one outscores most of these runs. The numbers do not rank models in general or show clinical competence. Every run, every
baseline and the method: [methodology and evaluation report](ward/EVALUATION.md).

The historical full evaluation of the same runs is shown separately on the [Ward page](ward/README.md#results-of-a-small-pilot).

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

[Rubric](ward/verifier/sme_v2/rubric.py) · [Implementation](ward/verifier/sme_v2) · [Historical results](ward/EVALUATION.md#ai-sme-v2-historical-results)

## Diabetes Data: synthetic patients and trajectories

![Diabetes Data by Axomatic AI: synthetic diabetes patients and simulated trajectories](docs/assets/data_banner.png)

- **5,000 synthetic patient profiles** of adults with type 1 diabetes, one row per person.
- **14,000 counterfactual action branches** for 100 other synthetic people: the same patient at the same moment, under different
  insulin decisions.

The files, the column guide and the limits are on [Hugging Face][hf-data], not in this repository.

## What is in this repository

| Folder | Content |
|---|---|
| `environment/` | Diabetes World: the Python package with its engine, documents, examples and tests |
| `ward/` | Diabetes Ward: the [evaluation report](ward/EVALUATION.md), task descriptions, Harbor task folders, hospital and verifier source, image build files, HUD and Prime Intellect adapters, an example agent |
| `docs/assets/` | Pictures used on this page |
| `MANIFEST.json` | Size and SHA-256 of every file here |

No patient file, true label or grading value of the Ward tasks is in this repository (they are in the public images), and no
scripted reference solver.

## Links

Related: [Hugging Face Space][hf-world],
[Diabetes Ward on Hugging Face][hf-ward], [Diabetes Data][hf-data], [Harbor][harbor], [HUD][hud], [Prime Intellect][prime].

Changes: [CHANGELOG.md](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

<!-- One block for every outside link. Fill at publication. -->
[world-release]: https://github.com/Axomatic-AI/diabetes-world/releases/tag/world-v0.1.0rc3
[hf-world]: https://huggingface.co/spaces/axomatic/diabetes-world
[hf-ward]: https://huggingface.co/datasets/axomatic/diabetes-ward
[hf-data]: https://huggingface.co/datasets/axomatic/diabetes-data
[harbor]: https://hub.harborframework.com/datasets/axomatic/diabetes-ward-v1
[hud]: https://www.hud.ai/tasksets/f08c7ff2-6494-48f7-b4fd-f1bef032b43c
[prime]: https://app.primeintellect.ai/dashboard/environments/axomatic/diabetes-ward
