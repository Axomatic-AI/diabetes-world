# Playground

A local web app for working through a patient by hand. It runs on your computer, needs no account and sends nothing out. It uses the
same engine and the same stored patients as the Python interface, and every simulation is run live as you decide.

**Every patient is synthetic. Nothing here is medical advice.**

## Start

    docker compose up -d --wait              # http://127.0.0.1:8000
    diabetesworld playground                 # without Docker; needs the playground extra

Options: `--host` (default `127.0.0.1`), `--port` (default 8000), `--data-dir` (where saved cases are kept; the value `:memory:` keeps
nothing, the page says that saved cases are lost when the playground stops, and `/api/ready` reports `persistent`). If the port is busy or the
data folder cannot be used, it prints one line and exits with code 2. See
[INSTALL.md](INSTALL.md) and [DOCKER.md](DOCKER.md). Windows: `scripts\native-start.ps1` or `scripts\start.ps1`.

## The four steps

The bar at the top shows where you are: Patient, Diagnosis, Treatment, Review.

| Step | What you do |
|---|---|
| Patient | Choose one of the 50 stored patients. Filters narrow the list. Each entry says what the case is |
| Diagnosis | Management cases go straight to the report. In the diagnosis task you read a short report, may request an HbA1c value, and record a diagnosis. The answer is checked against the stored case. A wrong answer costs nothing: the playground asks you to try again. The Python interface differs: it records one answer and moves on, and a wrong diagnosis still lets management start (the engine does not stop it) |
| Treatment | Every 12 hours choose: keep the settings, change basal insulin up or down, change meal coverage up or down. A chart shows the sensor glucose (shaded band 70 to 180 mg/dL). A setting at its limit says so: the setting stays and 12 hours pass |
| Review | After 28 decisions: the final 24 hours, the decision history, which changes were blocked by a limit, outcome measures, and a downloadable summary |

## Other features

- **What if.** From a case, branch at any decision. Each path starts from the same past, with the same meals and sensor noise, and you
  choose different actions. Up to three paths are shown on one chart, with the outcome measures of each.
- **Scripted strategies.** Run two simple scripts (keep settings, always higher or lower basal, always more or less meal
  coverage, alternate, or seeded random) on this patient, or on a group of stored patients, and compare the outcome.
- **Verify replay.** Re-runs every decision on the simulator and checks that each reading comes out identical.
- **Cases.** Your cases are saved in a small database on your computer (the data folder; the volume `/data` in Docker). Open them again from the Cases
  list, including after a restart.
- **Help.** A short guide: select a patient, read the report, choose a diagnosis, decide every 12 hours, read the outcome.

## What it does not do

No hosted service, no sign-in, no sharing, no new patients. It makes no outbound request. It is a research and learning tool, not
a tool for clinical decisions.

## Screenshots

| Screen | Image |
|---|---|
| Patient library | ![Patient library](screenshots/01-patient-library.png) |
| Report with a laboratory request (diagnosis task) | ![Report and lab](screenshots/02-patient-report-lab.png) |
| Diagnosis feedback | ![Diagnosis feedback](screenshots/03-diagnosis-feedback.png) |
| Assessment complete (case with no management part) | ![Assessment complete](screenshots/04-assessment-complete.png) |
| Supplied report (management task) | ![Supplied report](screenshots/05-supplied-report.png) |
| Treatment | ![Treatment](screenshots/06-treatment.png) |
| What if | ![What if](screenshots/07-what-if.png) |
| Saved cases | ![Saved cases](screenshots/08-saved-cases.png) |
| Final review | ![Final review](screenshots/09-final-review.png) |
| Group of patients | ![Group of patients](screenshots/10-group-of-patients.png) |

Limits of the playground follow those of the simulator: [LIMITATIONS.md](LIMITATIONS.md).
