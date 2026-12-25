# Quickstart

Five minutes, two paths. **Every patient is synthetic. Nothing here is medical advice.**

## Path A: the browser (Docker)

    docker compose up -d --wait
    # open http://127.0.0.1:8000

Choose a patient, read the report, then decide every 12 hours: keep the setting, or raise or lower basal insulin or meal
cover. After 28 decisions you get a review of the 14 days. Details: [PLAYGROUND.md](PLAYGROUND.md). Stop with `docker compose down`.

Without Docker: `pip install "diabetesworld-0.1.0rc3-py3-none-any.whl[playground]"`, then `diabetesworld playground`.

## Path B: Python

Install ([INSTALL.md](INSTALL.md)), then:

    diabetesworld version
    diabetesworld patients --task management_only --age-band 60+

```text
0.1.0rc3
dw-t1d-001       management_only            60+    male    normal       standard  Adult with type 1 diabetes, 68 y, male, automated insulin delivery
dw-t1d-010       management_only            60+    male    obese        standard  Adult with type 1 diabetes, 72 y, male, automated insulin delivery
dw-t1d-016       management_only            60+    male    normal       standard  Adult with type 1 diabetes, 68 y, male, automated insulin delivery
dw-t1d-021       management_only            60+    male    normal       standard  Adult with type 1 diabetes, 74 y, male, insulin pump
dw-t1d-034       management_only            60+    female  obese        challenge-b Adult with type 1 diabetes, 63 y, female, automated insulin delivery
5 patient(s)
```

### One patient, one decision

```python
from diabetesworld import DiabetesWorld

env = DiabetesWorld()
obs = env.reset("dw-t1d-001")              # the first observation, after a 24-hour warm-up
result = env.step("BASAL_UP")              # 12 simulated hours
print(result.status.applied_status, result.observation["regimen"]["basal_level"])
```

This is [examples/01_first_patient.py](../examples/01_first_patient.py), whose real output is:

```text
After BASAL_UP: APPLIED | turn 1 of 28 | terminated: False
Block mean glucose: 166.0 mg/dL; basal level now 3
```

### A whole episode

```python
env.reset("dw-t1d-001")
while not env.done:
    env.step("MAINTAIN")
print(env.metrics()["observed_cgm"])       # n, mean_mg_dl, tir_70_180, tbr_lt70, ...
```

Output of [examples/03_full_14_day_simulation.py](../examples/03_full_14_day_simulation.py):

```text
Ended: completed_14_days after 28 decisions

Outcome (sensor readings):
  n           3882
  mean_mg_dl  152.38
  sd_mg_dl    61.184
  tir_70_180  0.62
  tbr_lt70    0.081
```

### Your own agent

An agent is a function from what the doctor sees to an action name:

```python
from diabetesworld import run_episodes

def agent(observation, report, status):
    low = observation["last_block_summary"]["tbr"] or 0
    return "BASAL_DOWN" if low > 0.04 and observation["available_actions"]["BASAL_DOWN"]["effective"] else "MAINTAIN"

results = run_episodes(agent, ["dw-t1d-001", "dw-t1d-002"], out="results.jsonl")   # one JSON line per episode
```

From the command line, simple policies need no code:

    diabetesworld run --patients dw-t1d-001,dw-t1d-002 --policy cycle --out results.jsonl

```text
dw-t1d-001       decisions=28  completed_14_days                  time-in-range=0.669
dw-t1d-002       decisions=28  completed_14_days                  time-in-range=0.886
2 episode(s) written to results.jsonl
```

### What if

`compare` plays each plan on a copy of the *current* episode, with identical meals and sensor noise, and returns the metrics of each.
A plan can be at most as long as the decisions left. The episode in the previous block is finished, so start a fresh one:

```python
env.reset("dw-t1d-001")
env.step("MAINTAIN")                                  # one decision taken
left = env.status.turns_remaining                     # 27 decisions are still to take
outcome = env.compare({"keep": ["MAINTAIN"] * left, "more_basal": ["BASAL_UP"] * left})
for name, branch in outcome.items():
    print(name, round(branch["metrics"]["observed_cgm"]["tir_70_180"], 3))
print(env.status.turn)                                # still 1: compare does not move this episode
```

See [examples/04_compare_two_policies.py](../examples/04_compare_two_policies.py).

### Check the install

    diabetesworld selfcheck

```text
PASS: 50 case(s), 0 problem(s), 47.2s, diabetesworld 0.1.0rc3
```

(The last line only; one PASS line precedes it for each case. Time depends on the machine.)

## Next

[Examples](../examples/README.md) · [SDK reference](SDK_REFERENCE.md) · [Environment specification](ENVIRONMENT_SPEC.md) ·
[Limitations](LIMITATIONS.md)
