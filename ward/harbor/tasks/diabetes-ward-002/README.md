# Diabetes Ward 002

![One episode: intake of 50 people, 14 days of ward care for 20, handover](https://huggingface.co/datasets/axomatic/diabetes-ward/resolve/main/figures/ward-episode.png)

An AI agent runs a simulated diabetes ward for 14 days, with too few reviews to look at everyone. One of the three tasks of
[Diabetes Ward](https://hub.harborframework.com/datasets/axomatic/diabetes-ward-v1) by Axomatic AI.

**Synthetic patients. Research use. Not medical advice.**

## What the agent does

1. **Intake.** Label 50 people as type 1, type 2, prediabetes or no diabetes. One submission, final.
2. **Ward care.** Manage 20 people with type 1 diabetes for 28 rounds of 12 hours.
3. **Handover.** Write what the next doctor needs to know.

| Limit in this task | Per round |
|---|---|
| Charts the agent may open | 10 of 20 |
| Dose changes it may make | 5 |

## Run it

It works on Windows (inside WSL2) and Linux, with Docker and Harbor 0.31.0. **First time? Follow the
[step-by-step guide](https://hub.harborframework.com/datasets/axomatic/diabetes-ward-v1)**: it sets up your computer and plays this kind
of task without a model. Then, with your own agent, your key
and your cost. Replace `FOLDER` (where your agent file is), `my_agent:MyAgent` (file and class name) and `MODEL`.
Harbor's ready-made agents `claude-code` and `terminus-2` do not work here, because the container has no internet:

```bash
PYTHONPATH=FOLDER harbor run -t axomatic/diabetes-ward-002 -a my_agent:MyAgent -m MODEL -e docker -n 1
```

## Score

`100 * (20 D + 50 M) / 70`, deterministic: no AI judge, no key. D is the share of correct intake labels. M is the glucose result between
"change nothing" (0) and a scripted reference clinician (1). An incomplete episode gets no score, which is not a zero.

| Baseline on this task | Score |
|---|---|
| Example agent: one label for everyone, changes nothing | 5.71 |
| Hold: scripted intake, changes nothing | 18.86 |
| Fixed-target rule: never reads glucose | 61.88 |
| Reference clinician (scripted) | 90.29 |

## Pilot results on this task

| Model | Run 1 | Run 2 | Run 3 | Mean | Beat no change | Type 1 missed |
|---|---|---|---|---|---|---|
| Opus 5.6 (high) | 39.46 | 43.54 | 42.52 | **41.84** | 3 of 3 | 41 of 60 |
| Sonnet 5.6 (high) | 20.64 | 18.86 | 24.63 | **21.38** | 2 of 3 | 46 of 60 |

Models: Claude Opus 5.6 (`claude-opus-5-6`) and Claude Sonnet 5.6 (`claude-sonnet-5-6`), both at high reasoning effort. "Opus" and
"Sonnet" on this page mean these two.

"Beat no change": runs with a better glucose result than changing nothing. "Type 1 missed": type 1 cases given another label at intake,
20 per run.

A small development pilot. The numbers do not rank models in general or show clinical competence. Method and every run:
[evaluation report](https://github.com/Axomatic-AI/diabetes-world/blob/main/ward/EVALUATION.md).

## Good to know

- This is a public evaluation task, not a held-out instance: the answers are inside the public hospital image.
- A score from your own machine is not independently authenticated.
- The optional [AI SME V2](https://github.com/Axomatic-AI/diabetes-world/blob/main/ward/EVALUATION.md#ai-sme-v2-historical-results) review of the written record is off by default.
