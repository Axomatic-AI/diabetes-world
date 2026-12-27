# Diabetes World Environment

By Axomatic AI. A simulation environment for decision-making about insulin treatment. A simulated adult with type 1 diabetes is followed for
14 days. Every 12 hours a doctor, who can be a person or an AI agent, changes one insulin setting and sees the sensor
glucose that results. The simulator runs on your own machine, offline, with numpy only. It plays stored synthetic patients and
never creates one.

Version 0.1.0rc3 (release candidate).

**Every patient is synthetic. This is research software. Nothing here is medical advice, and the results must not be used to
make a decision about a real person's care.**

## Who it is for

| You are | Start with |
|---|---|
| Exploring in the browser | [Playground](docs/PLAYGROUND.md): choose a patient, make decisions, compare what-if paths |
| Connecting your own agent | [Quickstart](docs/QUICKSTART.md) and the [SDK reference](docs/SDK_REFERENCE.md) |
| Running experiments | [Examples](examples/README.md), `run_episodes`, [Environment specification](docs/ENVIRONMENT_SPEC.md) |

## Two ways to start

You received either a **release folder** or the **source tree** (or its archive). They start differently.

| | Release folder | Source tree or source archive |
|---|---|---|
| Contains | the wheel, the source archive, the image archive `diabetesworld-0.1.0rc3-image.tar.gz`, `SHA256SUMS`, `RELEASE_MANIFEST.json`, the Compose file, the files Docker needs to build the image again (`src/`, `docker/`, `pyproject.toml`), `scripts/`, `docs/`, `examples/` | the package source, `pyproject.toml`, `compose.yaml`, `docker/`, `scripts/`, `docs/`, `examples/`. No wheel, no image |
| Python | `pip install diabetesworld-0.1.0rc3-py3-none-any.whl` | `pip install .` or `pip install ".[playground]"` |
| Docker | `docker load -i diabetesworld-0.1.0rc3-image.tar.gz`, then `docker compose up -d --wait` | `docker compose up --build` (needs internet once) |

The package is not on a package index. Install it from the files you received.

### Release folder, Python (Python 3.11 or newer)

Check the files first. Linux, macOS or Git Bash: `sha256sum -c --ignore-missing SHA256SUMS`. Windows PowerShell:
`Get-FileHash .\diabetesworld-0.1.0rc3-py3-none-any.whl -Algorithm SHA256`, then compare the value with the line in `SHA256SUMS`.

    python -m venv .venv
    # Windows PowerShell: .venv\Scripts\Activate.ps1      Linux/macOS: . .venv/bin/activate
    pip install diabetesworld-0.1.0rc3-py3-none-any.whl
    diabetesworld selfcheck

Add the browser playground with `pip install "diabetesworld-0.1.0rc3-py3-none-any.whl[playground]"`, then `diabetesworld playground`.

### Release folder, Docker

    docker load -i diabetesworld-0.1.0rc3-image.tar.gz
    docker compose up -d --wait
    # open http://127.0.0.1:8000

Windows: `powershell -ExecutionPolicy Bypass -File scripts\start.ps1`. Stop with `docker compose down`. More in [Docker](docs/DOCKER.md).

### Source tree

    python -m venv .venv
    # activate it as above
    pip install ".[playground]"            # or: pip install .   (no browser playground)
    diabetesworld selfcheck
    docker compose up --build              # Docker route: builds the image, then serves http://127.0.0.1:8000

First test in Python (any start):

    python -c "from diabetesworld import DiabetesWorld as D; e = D(); print(e.reset('dw-t1d-001')['cgm_last']); print(e.step('MAINTAIN').status.turn)"

More in [Install](docs/INSTALL.md) and [Quickstart](docs/QUICKSTART.md).

![Treatment screen of the playground](docs/screenshots/06-treatment.png)

## Use it from Python

```python
from diabetesworld import DiabetesWorld

env = DiabetesWorld()
obs = env.reset("dw-t1d-001")              # first observation of a stored patient
while not env.done:
    result = env.step("MAINTAIN")          # MAINTAIN, BASAL_UP, BASAL_DOWN, MEAL_COVER_UP, MEAL_COVER_DOWN
print(env.metrics()["observed_cgm"]["tir_70_180"])
```

## What is inside

| Part | What it is |
|---|---|
| `diabetesworld` package | The Python interface (`DiabetesWorld`, `run_episodes`) and the `diabetesworld` command |
| Simulation engine | A copy of the frozen physiology simulator in plain Python, without source comments: 28 decisions of 12 hours over 14 days. The model is described in the [environment specification](docs/ENVIRONMENT_SPEC.md) |
| Case library | 50 stored synthetic patients: 42 for management, 8 for the diagnosis task |
| Playground | A local web app: choose a patient, decide, review, branch what-if paths. No account, no cloud |
| Docker recipe | One image and a Compose file; runs without network access |
| Examples | Six runnable scripts |

There is no reward in the environment. It gives glucose outcome measures (time in range, time below range and others), and you
build a reward from them. Adapters for other platforms are not part of this version ([Adapters](docs/ADAPTERS.md)).

## Documents

[Install](docs/INSTALL.md) · [Quickstart](docs/QUICKSTART.md) · [SDK reference](docs/SDK_REFERENCE.md) ·
[Environment specification](docs/ENVIRONMENT_SPEC.md) · [Case library](docs/CASE_LIBRARY.md) ·
[Limitations](docs/LIMITATIONS.md) · [Reproducibility](docs/REPRODUCIBILITY.md) · [Docker](docs/DOCKER.md) ·
[Playground](docs/PLAYGROUND.md) · [Adapters](docs/ADAPTERS.md) · [Performance](docs/PERFORMANCE.md) ·
[Testing](docs/TESTING.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) ·
[Changelog](CHANGELOG.md)

Read the [limitations](docs/LIMITATIONS.md) before you quote a number: the simulated patients are better controlled and vary less
than real ones, and two steps up or down is all each setting can move.
