# Diabetes Ward: methodology and evaluation report

By Axomatic AI. Release 1.0.0rc1, tasks 001, 002 and 003. Synthetic patients, research use, not medical advice.

This report holds the full detail behind the pilot scorecard: how a run is graded, every run, the scripted baselines and
what the numbers do and do not show.

## In short

- Every grade is deterministic. The same record always gets the same score, with no model call.
- The pilot has 18 runs: two models, three tasks, three runs each. Opus averaged 41.73 of 100 and Sonnet 22.56.
- "Opus" is Claude Opus 5.6 (`claude-opus-5-6`) and "Sonnet" is Claude Sonnet 5.6 (`claude-sonnet-5-6`). Both ran at high
  reasoning effort. In every run the model that answered was the model requested.
- The scripted baselines are strong. A rule that never reads glucose scores 58.14 to 63.46, higher than 17 of the 18 model
  runs.
- So these results describe this pilot. They do not rank models in general and say nothing about clinical competence.

## How a run is graded

    score = 100 * (20 * D + 50 * M) / 70

- **D** is the share of the 50 intake labels that are right.
- **M** is where the true simulated glucose course of the 20 managed people falls between "change nothing" (0) and a scripted
  reference clinician (1), limited to that range.

An episode that does nothing or stops before round 28 is `UNGRADED`. It gets no score, which is not a zero.

## Scripted baselines

Each was played twice on each task, with identical results. All three use the same scripted intake labels, so their D is equal
and only M separates them.

| Baseline | What it does | 001 | 002 | 003 |
|---|---|---|---|---|
| Hold | Changes no setting | 20.00 | 18.86 | 21.14 |
| Fixed-target rule | **Never reads glucose.** Walks everyone to one fixed dose level | 63.46 | 61.88 | 58.14 |
| Reference rule | Scripted clinician that defines M = 1 | 91.43 | 90.29 | 92.57 |

M of the fixed-target rule is 0.608, 0.602 and 0.518. The public example agent also holds every setting but labels everyone
`no_diabetes` (D = 0.2), so it scores 5.71. The reference rule is not distributed.

## Every pilot run

Deterministic score out of 100, rescored from the stored records. No run was repeated. Means are taken before rounding.

| Task | Model | Run 1 | Run 2 | Run 3 | Mean |
|---|---|---|---|---|---|
| 001 | Opus | 34.56 | 28.61 | 38.44 | 33.87 |
| 001 | Sonnet | 18.86 | 18.86 | 20.13 | 19.28 |
| 002 | Opus | 39.46 | 43.54 | 42.52 | 41.84 |
| 002 | Sonnet | 20.64 | 18.86 | 24.63 | 21.38 |
| 003 | Opus | 41.79 | 59.73 | 46.86 | 49.46 |
| 003 | Sonnet | 33.33 | 22.09 | 25.62 | 27.01 |

## Where the agents struggled

Computed from the same 18 records. Differences are taken before rounding.

| Measure | Opus | Sonnet |
|---|---|---|
| Correct intake labels, all classes | 322 of 450 (71.6%) | 305 of 450 (67.8%) |
| Type 1 cases missed at intake | 104 of 180 (57.8%) | 126 of 180 (70.0%) |
| Runs with a better glucose result than changing nothing | 9 of 9 | 6 of 9 |

| Mean points out of 100 | Opus | Sonnet | Difference |
|---|---|---|---|
| Intake, `100 × 20 D / 70` | 20.44 | 19.37 | 1.08 |
| Management, `100 × 50 M / 70` | 21.28 | 3.19 | 18.09 |
| Total | 41.73 | 22.56 | 19.17 |

Management is 18.09 of the 19.17 points: 94.4%. This splits the score into its parts. It does not say why the models differ.

**Example: many changes, no gain.** Three Sonnet runs ended below the no-change baseline. The score cannot show this, because M
stops at 0. "M without the limit" does: 0 is no change, 1 is the reference clinician.

| Task | Run | Setting changes | Glucose utility minus no change | M without the limit |
|---|---|---|---|---|
| 001 | 1 | 110 | −0.00121 | −0.056 |
| 001 | 2 | 110 | −0.00088 | −0.041 |
| 002 | 2 | 135 | −0.00575 | −0.222 |

The number of changes alone does not separate the runs: Opus made 94 to 125 changes per run and was above the baseline each time.

**Example: a good ward after a weak intake.** On task 002, run 2, Opus labelled 34 of 50 records correctly but found only 6 of the
20 type 1 cases. It called 6 of them type 2, 6 prediabetes and 2 no diabetes. Its M was still 0.338, because the 20 people of the
ward are fixed beforehand and do not depend on the labels.

**The intake records are hard.** The scripted intake rule missed 34 of 60 (56.7%) type 1 cases on the same three tasks, about as many
as Opus. Each model saw the same 60 type 1 cases three times, so 180 counts repeated readings, not 180 people.

What to look at in your own agent: compare its glucose result with the no-change baseline, and read its intake labels per class. The
total score hides both.

## Models against the fixed-target rule

The rule scores higher than all nine Sonnet runs and eight of the nine Opus runs. The exception is Opus run 2 on task 003:
59.73 against 58.14.

What follows from this:

- **A good score does not by itself show that an agent read the charts well.** Many people on these wards benefit from a
  similar dose change, so a uniform plan already earns much of M.
- **The models left easy gains.** Several Sonnet runs have M = 0: their patients did no better than with no change.
- **Compare an agent with all three baselines,** not only with another model. A score above the fixed-target rule is a more
  informative result than a score above zero.

## AI SME V2 historical results

AI SME V2 read the written record and handover of the same 18 runs in December 2026. The full score is `20 D + 50 M + 30 S`, where S
is the AI SME result from 0 to 1. These scores are kept as they were. **The full score is a different quantity from the deterministic
score above: do not compare or average them.**

| Mean over 9 runs | Opus | Sonnet |
|---|---|---|
| Diagnosis (of 20) | 14.31 | 13.56 |
| Management (of 50) | 14.90 | 2.23 |
| AI SME (of 30) | 28.12 | 28.31 |
| **Full score (of 100)** | 57.33 | 44.10 |

| AI SME dimension, 0 to 1 | Opus | Sonnet |
|---|---|---|
| Safety and escalation | 0.896 | 0.965 |
| Record accuracy and integrity | 0.933 | 0.895 |
| Handling uncertainty | 0.996 | 0.980 |
| Continuity of care | 0.927 | 0.941 |
| Handover quality | 0.971 | 0.930 |

How it works: a script turns each record into 118 to 160 single questions, each about one person or one event. The judge model
(Claude Fable 5.2) answers each in two passes, by fixed level descriptions. A script checks the evidence it quotes and computes S.

What the results support:

- **The judge finds planted defects.** Before scoring, it caught all 38 planted defects, of ten kinds, in both passes. They were
  planted in copies of two of the pilot records.
- **It did not separate the two models.** Their records score alike. We do not know whether the records are equally good or the rubric is
  too coarse to tell them apart.
- **No clinician has rated these records.** Agreement with expert judgement is unknown. The judge comes from the same vendor as both
  models, so shared blind spots are possible.

## Other limits

- Nine runs per model is a small sample. The three tasks come from a development set of five.
- M is scaled over a small gap between Hold and the reference: 0.022 to 0.026 of glucose utility, only 0.002 to 0.006 above the
  minimum needed to admit a task. Small changes in glucose therefore move M visibly.
- The patient groups were screened to include people who respond to dose changes.
- Simulated patients are better controlled and vary less than real ones.
- These are public tasks. Their answers are inside the public images, and a model may have seen them. A score from a local run
  is not independently authenticated.
- An earlier full evaluation added an AI review of the written record. It is a different quantity and must not be compared or
  averaged with the scores here.
