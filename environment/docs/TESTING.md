# Testing

The tests ship with the source tree and source archive (folder `tests/`). The wheel does not contain them. **Every patient is
synthetic. Nothing here is medical advice.**

## Run them

From the folder with `pyproject.toml`:

    python -m venv .venv
    # Windows PowerShell: .venv\Scripts\Activate.ps1      Linux/macOS: . .venv/bin/activate
    pip install ".[playground,test]"
    python -m pytest tests -q

The `test` extra adds pytest, httpx and jsonschema. The `playground` extra is needed by the playground tests; without it those tests
are skipped. A full run takes about 6 minutes on a laptop. It uses no network and writes nothing outside a temporary folder.

| Folder | Checks |
|---|---|
| `tests/cases/` | The 50 case files: manifest hashes, public facts, no internal wording, every case plays 28 decisions, the docs agree with the library |
| `tests/sdk/` | The Python interface: actions, errors, episode ends, `fork`, `compare`, `replay`, schemas, the command line |
| `tests/playground/` | The web interface, through its HTTP interface: a full episode, saving and reopening a case, what-if paths |
| `tests/examples/` | The six example scripts, and every Python block in the README, the Quickstart and the SDK reference |
| `tests/packaging/` | The Docker image. Skipped unless Docker and the image `diabetesworld:0.1.0rc3` exist (`DW_IMAGE` names another) |

Run one folder: `python -m pytest tests/sdk -q`. Run the quick checks only: `python -m pytest tests/cases -q -m "not engine"`.

## Test the installed package

`diabetesworld selfcheck` needs no test tools. It plays every stored case twice and fails if the two runs differ.
