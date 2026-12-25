# Limitations

Read this before you quote a number from the environment. **Every patient is synthetic. Nothing here is medical advice.**
The simulator is research software. Its clinical validity is not established. It is a test bed for decision-making agents,
not a model of real patients.

## Summary

| Area | Limit |
|---|---|
| Realism | Simulated glucose is better controlled and less varied between patients than real data |
| Patients | Adult type 1 only for management. Patients differ in few parameters |
| Actions | Five actions, two steps each way. Effects saturate fast |
| Events | Activity, illness, sleep, stress and missed boluses are not modelled as events |
| Scenarios | Two of twelve are confirmed |
| Scope | No reward, no grading, no clinical claim |
| Platforms | Hidden series are not bit-identical between Windows and Linux |

## Realism

- **The population is too well controlled.** In validation against a real reference set, the time above 180 mg/dL of the
  simulated patients was 0.13 to 0.17, against 0.284 in the real data. The history shown in a report is more variable than the
  episode that follows. A patient whose report says a 14-day mean of 196 mg/dL can start with a simulated mean near 145.
- **Patients vary less than real people.** The standard deviation of the patient mean glucose is about 12 mg/dL in the
  simulator and 17 to 35 in the real reference band.
- **Patient identity is thin.** Only 5 of 17 physiology parameters differ between patients (body weight, baseline glucose,
  insulin sensitivity, basal rate, carbohydrate ratio). The other 13 are shared. Much of what looks like a patient's own
  behaviour is random noise keyed to that patient. Do not describe the patients as individually identified.
- **No real untouched test cohort exists.** The real reference data was reused during development. Treat every fidelity
  number as development-grade.

## Patients and scope

- Management is available for adult type 1 patients. The minimum age is 18; paediatric dynamics are not validated.
- Type 2 management is not supported. Other patient types appear only in the diagnosis task, which ends after the diagnosis.
- The case library holds 50 stored patients. It is a convenience set for engineering and demonstration, not a benchmark and not a
  sample of any population. Its patients cannot be extended without the generator, which is not part of this product.
- C-peptide is never available. HbA1c is an estimate for some patients and its accuracy is not verified.
- The diagnosis task has limited signal by design. Only age, sex, body size and one HbA1c value are shown before the diagnosis.
  Only one assessment case continues to management.

## Actions and doses

- The setting has five levels per axis, starting in the middle. Each axis moves two steps up and two steps down. A constant
  action reaches its limit at decision 3 and then does nothing for 26 decisions (`NO_EFFECT`). Only the first two decisions on an
  axis can change glucose.
- Effects are not dose-proportional. Do not read them as dose-response.
- The limits are multipliers of each patient's reference values. They are not clinical limits.
- Finer steps are not available.
- The insulin controller is fixed. There are no correction doses, no insulin-on-board logic and no closed-loop algorithm. A
  patient who used automated delivery in the history is simulated on a scheduled basal rate set by the doctor.
- A single outcome can be misleading. A constant `BASAL_UP` often gives a high time in range because it also raises time
  below 70. Report time in range and time below range together. No composite score exists.

## Events and physiology

- **Meals** follow four generic templates, with no night meals and no weekly pattern. The schedule is the same for every patient that
  shares an episode seed and is not scaled to the patient. Every reported meal gets a bolus in the same step.
- **Activity** is logged but has no effect on glucose.
- **Not modelled as events**: illness, alcohol, sleep, menstrual cycle, travel, stress, medication effects, treating a low with
  fast carbohydrate, pump or site failure. A random disturbance term stands in for them in aggregate.
- **One absorption curve** is used for every meal. Fat, protein and glycaemic index are not distinguished.
- **The sensor** has a range of 40 to 400 mg/dL. The hidden glucose can go lower, and the sensor cannot show how low.
  Dropouts occur at random.
- Hidden glucose can fall far below 40 mg/dL in the challenge scenarios (see below). This is a designed stress, not a
  prediction.

## Scenarios

- Two scenarios are confirmed: S02 (sustained elevation) and S04 (low tendency, which also raises highs and deep hidden
  lows). "Confirmed" means one check on unseen synthetic patients passed.
- The other ten are provisional and have development evidence only. One (S07) cannot meet its own target, and S09 is
  unlikely to find an adult patient.
- Scenarios are designed stresses, not measured clinical events. In S04 about 41% of episodes reach a hidden glucose below 40
  mg/dL, against about 13% in the standard conditions.
- Two of the scenarios (S04 and S11) test eligibility against a fixed threshold, the median insulin sensitivity of a set of 72
  synthetic patients. The set itself is not in the package. A stored patient that does not qualify is refused with
  `patient_ineligible`.

## Reproducibility

- The same platform, Python, numpy, case, seed and actions give identical results.
- Windows and the pinned Linux container were compared on 16 simulated episodes. Every discrete result and every visible
  summary agreed. The hidden true glucose differed by at most about 3e-14 mg/dL, so `trajectory_sha` can differ across platforms. The
  container is the reference. Compare numbers with a tolerance, not by hash. See [REPRODUCIBILITY.md](REPRODUCIBILITY.md).
- Tested: Windows 11 x86-64, a Linux x86-64 container and native Ubuntu 24.04 x86-64 (Python 3.12). macOS and ARM64 were not tested.
- The agreement is a measurement on five cases, not a guarantee for every patient or action sequence.

## Hidden truth in the package

The stored case files contain the hidden truth of each patient (the reference class, the simulator's true state and the seeds), and anyone who can read
the installed package can read it. That is acceptable for practice and for research on your own machine. An evaluation that must keep
the truth from an agent has to run the agent in a separate process or container that cannot read the package files, and pass it only observations
([ADAPTERS.md](ADAPTERS.md)).

## What the environment does not provide

- No reward function, no grading of an agent and no judge. Adapters derive their own measures from the exported trajectory.
- No clinical, commercial or agent-ranking claim is supported by the simulator.
- No patient generation, no hosted service and no network access during a run (the browser playground listens on the address you give it).

## Using the results

Compare policies on the same patient and the same episode seed. Use several patients and several seeds. Report the
time in range, time below 70, time below 54 and time above 180 together, and say that the patients are synthetic.
