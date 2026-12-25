# Reproducibility

**The canonical platform is the pinned Linux container** (`docker/Dockerfile`: a `python:3.11-slim` image fixed by
digest, hash-locked wheels, numpy 2.3.5). Publish and compare results from it.

## What to expect

- Same platform, same numpy, same case, seed and actions: bit-identical results. Checked by running each platform
  twice in separate processes.
- Windows native compared with the Linux container: the same episode, **not** the same bits.

Numpy and the C library round functions such as `exp`, `log`, `sin` and `power` differently on the two systems
(by 1 or 2 units in the last place). Everything built for the freshly opened case was bit-identical (checked on four
cases); differences appear while stepping.

## 0.1.0rc2 against 0.1.0rc1

0.1.0rc2 changes no calculation. Both versions played the same 362 episodes in the container (six action plans on all 42 management
cases, then other conditions and engine variants on eight of them). Every exported number was equal, hidden values included; only the
version strings differ. 0.1.0rc3 has the same engine and case files as 0.1.0rc2, byte for byte. The measurements below were made
with 0.1.0rc1 and were not repeated.

## Measured: Windows 11 native against the Linux container

The packaged 0.1.0rc1, numpy 2.3.5, Python 3.11 (3.11.9 native, 3.11.18 in the container), one x86-64 computer with
AVX-512 (the container ran under Docker Desktop, WSL2). All 50 stored cases under one fixed mixed action sequence,
exported with hidden values and compared without the `runtime` block: 43 full 14-day episodes, and 7 cases that end
after the diagnosis (identical on both).

| Quantity, 43 full episodes | Result |
|---|---|
| Identical in every exported value | 15 |
| Differ only in observation trend fields | 8 |
| Also differ in hidden (true) glucose, hence in `trajectory_sha` | 20 |
| Largest true-glucose difference | 5.7e-14 mg/dL |
| Sensor glucose, summaries, actions, terminal reasons, every non-float value apart from `trajectory_sha` | identical |

The only observation fields that differed are `trend_qualified.slope_mgdl_per_min` (at most 5.3e-15) and
`trend_qualified.confidence` (at most 1.6e-15).

An earlier study of the same frozen engine (five cases, four action plans, engine and scenario variants) found the
same pattern and also identical insulin and meal series. These are measurements, not a guarantee for every patient or
action sequence.

**Consequences.** Compare numbers across platforms with a tolerance (1e-9 is ample), never by hash.
`trajectory_sha` identifies a trajectory on one platform: a hash comparison of a case saved on Windows can fail
inside the container, and the reverse.

## Reproduce

`diabetesworld selfcheck` plays every stored case twice on the machine it runs on and fails if the two differ. To
compare platforms, export the same episodes natively and in the container and compare the JSON numerically.

    docker compose build
    docker run --rm --network none diabetesworld:0.1.0rc3 diabetesworld selfcheck

The dependency lock is regenerated from `docker/requirements.in` (for example with
`pip-compile --generate-hashes`). Rebuilding the image gives the same pinned contents, not a byte-identical image.

## Tested platforms

| Platform | What was run with 0.1.0rc1 |
|---|---|
| Linux x86-64 container (Docker Desktop on Windows 11) | `selfcheck` 50 of 50 without network; a 28-decision episode through the playground API without network; a saved case read back from a new container; the comparison above |
| Windows 11 x86-64, Python 3.11 | wheel installed by `scripts/native-start.ps1`, playground served; `selfcheck` 50 of 50; the comparison above |
| Windows 11 with Docker Desktop | `scripts/start.ps1` and `stop.ps1`; `docker compose up --build` from the unpacked source archive |
| Linux native, Ubuntu 24.04 x86-64, Python 3.12.3, numpy 2.4.6 | wheel install and source-archive install; `selfcheck` 50 of 50; shipped tests 119 + 102 + 12 + 14 passed (1 skipped); examples 6 of 6 |
| Docker 29 on that Linux host | image built from the source archive, and the exported image loaded: same image id; `selfcheck` 50 of 50 without network |
| Windows native against the Linux native host, 84 episodes | sensor glucose, actions, metrics and termination identical in 84 of 84; hidden true glucose identical in 60 of 84, largest difference 2.8e-14 mg/dL |

`scripts/start.sh` and `stop.sh` ran only in Git Bash on Windows. Not tested: macOS, `scripts/native-start.sh`,
ARM64 (Apple Silicon included), other CPU families (numpy chooses
its code paths from the CPU, so bits may differ there too).

## numpy versions

Measured on one Windows 11 x86-64 computer with Python 3.11, one fresh virtual environment per numpy version: all 50
stored cases, each under `MAINTAIN` and under one fixed mixed sequence (100 episodes per version). Compared per
episode: `trajectory_sha`, the observed glucose series, the true glucose series and the whole exported trajectory
including hidden values (without `runtime`).

| numpy | Runs | Against the other three versions |
|---|---|---|
| 1.26.4 | 100 of 100 episodes | bit-identical |
| 2.0.2 | 100 of 100 episodes | bit-identical |
| 2.3.5 | 100 of 100 episodes | bit-identical |
| 2.4.6 | 100 of 100 episodes | bit-identical |

All six pairs: 0 episodes differ, largest absolute difference 0, no discrete field differs. The package requires
`numpy>=1.26.4,<=2.4.6`; releases inside that range other than the four above were not run, and neither were other
numpy versions on Linux.
