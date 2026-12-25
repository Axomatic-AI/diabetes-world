# Changelog

## 0.1.0rc3

Fixes for the playground's web server. The simulator and all 50 cases are unchanged, byte for byte.

- The playground refuses addresses that contain a backslash, a colon or a leading extra slash. On Windows such an address could be
  read as a network share path, and the server could contact that computer.
- The Docker image uses starlette 1.3.1, which fixes published vulnerabilities in the older version (among them CVE-2026-48710,
  CVE-2026-48818 and CVE-2026-54283).

## 0.1.0rc2

Smaller package, same simulation: no equation, parameter or random stream changed.

- The engine files no longer carry source comments. The model is described in
  [docs/ENVIRONMENT_SPEC.md](docs/ENVIRONMENT_SPEC.md) and [docs/LIMITATIONS.md](docs/LIMITATIONS.md).
- Scenarios S04 and S11 test eligibility against a stored threshold. The 72 synthetic patients it was computed from are no longer
  in the package. Every eligibility decision is unchanged.
- The Docker image holds no compiled copies of the package and carries the standard image labels.
- A playground case saved with 0.1.0rc1 opens and continues. Its check reproduces the result and reports a different simulator build.

## 0.1.0rc1

First release candidate.

- Python interface `DiabetesWorld` with `reset`, `step`, `fork`, `compare`, `replay`, `metrics` and `export_trajectory`; batch runs with
  `run_episodes`; the `diabetesworld` command (`patients`, `run`, `playground`, `version`, `selfcheck`).
- Offline simulation engine (numpy only) playing stored synthetic patients. No patient generation.
- Case library of 50 stored patients (42 management cases, 8 diagnosis-task cases).
- Local browser playground with saved cases, what-if comparison and scripted-strategy comparison.
- Docker image and Compose file; Windows and Unix start scripts.
- Six examples and the documentation set.

Known limits are in [docs/LIMITATIONS.md](docs/LIMITATIONS.md). Not tested: macOS, ARM64, Python 3.12 or newer.
