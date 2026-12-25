# Adapters

How `DiabetesWorld` maps onto the step-and-reset style that agent platforms use, for example Harbor, OpenEnv, HUD and Prime
Intellect environments. **No adapter for any platform exists in this version.** This page lists what an adapter would have to provide, so
that writing one needs no change to the environment. The patients are synthetic and nothing here is medical advice.

## The loop an adapter wraps

| Platform idea | `DiabetesWorld` |
|---|---|
| Reset to a task instance | `reset(patient_id, seed=..., scenario=...)`. The instance is a case id plus an optional seed. `list_patients(**filters)` enumerates instances |
| Observation | The dict returned by `reset` and `step` (`result.observation`): 10 keys, JSON-ready. For a text agent, serialise it yourself |
| Action | One of five names. `available_actions()` gives the list; the observation's `available_actions` says which would change the setting |
| Step result | `StepResult`: `observation`, `terminated`, `truncated`, `status`, `info` |
| Episode end | `terminated` after 28 decisions (or after a diagnosis-only case's diagnosis); `truncated` on a numerical failure. `status.terminal_reason` says which |
| Reward | **None is defined.** An adapter builds one from `metrics()["observed_cgm"]` (see below) |
| Metadata and logs | `export_trajectory()`: JSON with the actions, steps and series |
| Tool or function schema | Five fixed names. For a tool-calling platform, one tool with an enum argument, or five tools without arguments |

## What an adapter must provide

1. **Reward.** The environment gives outcome measures, not a score. Measures available at any time and at the end:
   `tir_70_180`, `tbr_lt70`, `tbr_lt54`, `tar_gt180`, `tar_gt250`, `mean_mg_dl`, `sd_mg_dl`. A usable reward combines time in range with a
   penalty for time below range; time in range alone rewards a constant raise of basal insulin that also raises time below 70
   ([LIMITATIONS.md](LIMITATIONS.md)). Use `fork()` or `compare()` for per-decision paired differences. Reward design is the adapter's choice.
2. **Action schema.** Map the model's output to one of the five names. An unknown name raises `InvalidAction` and changes nothing; decide whether
   that ends the episode, costs a turn or is retried.
3. **Observation serialisation.** Choose what the agent reads. The dict holds a 144-value sensor series per block, which is long for a text
   prompt; `last_block_summary`, `trend_qualified`, `regimen`, `available_actions` and `treatment_history` are compact. Do not show the agent
   anything from `export_trajectory(include_hidden=True)`, `diagnosis_feedback()` before the diagnosis, or the case file.
4. **Episode boundaries.** Use `status.phase`, `terminated` and `truncated`. A diagnosis case starts in the `assessment` phase; `reset` returns `None`
   and an action is refused until `submit_diagnosis` is called. Offer `request_lab` and `submit_diagnosis` as tools, or skip diagnosis cases.
5. **Instance selection and seeds.** Pick case ids from `list_patients`. Use `reset(seed=...)` for repeats; the same case, seed and actions give the same episode on one platform.
   Use a different seed per patient if the meal schedule should differ.
6. **Isolation.** The environment object holds simulator truth, and so do the stored case files: anyone who can read the installed package can read the
   hidden truth. An evaluation adapter must run the agent in a separate process or container with no access to the package files, and pass it only
   observations (and reports). Run the environment in the platform's sandbox process, not in the agent's process or namespace.
7. **Timeouts and cost.** One 28-decision episode takes about a second on a laptop (a step about 20 milliseconds). No network is used.

## Reproducibility for reports

Results agree across Windows and the pinned Linux container to about 3e-14 mg/dL on hidden glucose; discrete results and visible summaries
agree exactly ([REPRODUCIBILITY.md](REPRODUCIBILITY.md)). Compare scores with a tolerance, and report from the container.

## What is not provided

No reward function, no grading, no task prompt text, no hosted service and no platform-specific package. Those belong to the adapter.
