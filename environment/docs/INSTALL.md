# Install

Python 3.11 or newer for the native route. Docker for the container route. The package needs numpy only. The browser
playground adds fastapi and uvicorn (the `playground` extra).

**Every patient is synthetic. Nothing here is medical advice.**

## Two starting points

| | Release folder | Source tree or source archive |
|---|---|---|
| What it holds | The wheel, the source archive, the image archive, `SHA256SUMS`, `RELEASE_MANIFEST.json`, the Compose file, the files Docker needs to build the image again (`src/`, `docker/`, `pyproject.toml`), `scripts/`, `docs/`, `examples/` | The package source, `pyproject.toml`, `compose.yaml`, `docker/`, `scripts/`, `docs/`, `examples/`. No wheel and no image |
| Python | Install the wheel | `pip install .` or `pip install ".[playground]"` in the folder with `pyproject.toml` |
| Docker | `docker load`, then `docker compose up -d --wait` | `docker compose up --build` |

| File in a release folder | Use |
|---|---|
| `diabetesworld-0.1.0rc3-py3-none-any.whl` | Install with pip |
| `diabetesworld-0.1.0rc3.tar.gz` | The source archive: unpack it to get the source tree |
| `diabetesworld-0.1.0rc3-image.tar.gz` | The Docker image, ready to load without building |
| `SHA256SUMS` | SHA-256 of each file above |
| `RELEASE_MANIFEST.json` | The list of files and their sizes |
| `compose.yaml`, `scripts/` | Start and stop the playground in Docker |
| `src/`, `docker/`, `pyproject.toml`, `MANIFEST.in`, `.dockerignore` | The same package source as in the source archive, laid out so `docker compose up --build` can rebuild the image here. Not needed when you load the image archive |
| `docs/`, `examples/`, `README.md`, `CHANGELOG.md` | Documents and runnable examples |

The package is not on a package index: `pip install diabetesworld` does not work. Install it from the files you received.

## Check the files (release folder)

| System | Command |
|---|---|
| Linux, macOS, Git Bash | `sha256sum -c --ignore-missing SHA256SUMS` (macOS: `shasum -a 256 -c --ignore-missing SHA256SUMS`) |
| Windows PowerShell | `Get-FileHash .\diabetesworld-0.1.0rc3-py3-none-any.whl -Algorithm SHA256`, then compare the `Hash` value with the line for that file in `SHA256SUMS` (case does not matter). Repeat for each file |

## Python, release folder (all systems)

Use a virtual environment so the install stays separate from your other Python work.

    python -m venv .venv
    # Windows PowerShell: .venv\Scripts\Activate.ps1      Linux/macOS: . .venv/bin/activate
    pip install diabetesworld-0.1.0rc3-py3-none-any.whl
    diabetesworld version
    diabetesworld selfcheck

For the browser playground, install the extra:

    pip install "diabetesworld-0.1.0rc3-py3-none-any.whl[playground]"
    diabetesworld playground            # http://127.0.0.1:8000

## Python, source tree or source archive

Unpack the archive if you have one. In the folder with `pyproject.toml`:

    python -m venv .venv
    # activate as above
    pip install .                       # or: pip install ".[playground]"
    diabetesworld selfcheck

Tests need one more extra: see [TESTING.md](TESTING.md).

The wheel asks for numpy 1.26.4 to 2.4.6. To install the exact versions of the Docker image, add `-c docker/requirements.in` (from the source
tree). Results are checked against numpy 2.3.5 ([REPRODUCIBILITY.md](REPRODUCIBILITY.md)).

`selfcheck` plays every stored case twice and prints PASS or FAIL per case. It takes about a minute (47 seconds on the test machine).

Another case library: `--cases-dir DIR` (commands) or `DiabetesWorld(cases_dir=DIR)`, or the variable `DIABETESWORLD_CASES_DIR`.

## Windows

Two PowerShell scripts in `scripts\` need no administrator rights.

| Script | Does |
|---|---|
| `scripts\native-start.ps1` | Makes a private virtual environment under `%LOCALAPPDATA%\DiabetesWorld`, installs, starts the playground and opens the browser |
| `scripts\start.ps1` | Starts the Docker version (Docker Desktop must be running) |
| `scripts\stop.ps1` | Stops the Docker version |

    powershell -ExecutionPolicy Bypass -File scripts\native-start.ps1 -Port 8000

Options: `-Port`, `-NoBrowser`, and for `native-start.ps1` `-VenvDir`. The first native start installs numpy, fastapi and uvicorn from the
Python package index, so it needs internet once. Unix: `sh scripts/native-start.sh [PORT]` and `sh scripts/start.sh [PORT]`.

## Docker

Release folder:

    docker load -i diabetesworld-0.1.0rc3-image.tar.gz
    docker compose up -d --wait
    # http://127.0.0.1:8000

Source tree: `docker compose up --build` (builds the image; needs internet once).

See [DOCKER.md](DOCKER.md).

## Offline use

After installation nothing needs a network. The simulation, the case library and the playground are all inside the package. The
playground makes no outbound request and listens only on `127.0.0.1` unless you choose another address. To prove it, run the
check without network: `docker run --rm --network none diabetesworld:0.1.0rc3 diabetesworld selfcheck`.

To install on a computer with no internet, download the wheel and its dependencies on another computer
(`pip download diabetesworld-0.1.0rc3-py3-none-any.whl -d wheels`), copy the folder, then
`pip install --no-index --find-links wheels diabetesworld-0.1.0rc3-py3-none-any.whl`.

## Uninstall

`pip uninstall diabetesworld`. Saved playground cases stay in the data folder (`%LOCALAPPDATA%\DiabetesWorld` on Windows,
`~/.local/share/diabetesworld` on Linux); delete it by hand. For Docker: `docker compose down -v` removes the saved cases too.

Problems: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
