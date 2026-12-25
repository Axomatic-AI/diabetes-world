# Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `python` is too old, or `requires-python` error | Install Python 3.11 or newer. On Windows try `py -3.11 -m venv .venv` |
| `pip install` cannot find numpy or fastapi | The first install needs the Python package index. For no internet, see "Offline use" in [INSTALL.md](INSTALL.md) |
| `The playground needs extra packages` | Install the extra: `pip install "diabetesworld-0.1.0rc3-py3-none-any.whl[playground]"` |
| `Port 8000 is already in use` (exit code 2) | Choose another: `diabetesworld playground --port 8080`, `scripts\start.ps1 -Port 8080`, or `DW_PORT=8080 docker compose up -d --wait` |
| PowerShell says scripts are disabled | Run with `powershell -ExecutionPolicy Bypass -File scripts\start.ps1`. No administrator rights are needed |
| `Docker is not running` | Start Docker Desktop, wait until it says it is running, run again |
| Docker build fails on download | The build needs internet once. Load the supplied image file instead: `docker load -i diabetesworld-0.1.0rc3-image.tar.gz` |
| Browser shows nothing at `http://127.0.0.1:8000` | Wait for `docker compose ps` to show healthy. Use `127.0.0.1`, not another computer's name: the port is published to this computer only |
| `Cannot use the data folder` (exit code 2) | The playground cannot write its saved-case folder. Give another with `--data-dir DIR`, or keep nothing with `--data-dir :memory:` (saved cases are then lost when it stops) |
| `case_corrupt` or `selfcheck` FAIL on a custom library | A case file does not match the manifest of its library. Rebuild the manifest or restore the file |
| `unknown_patient` | A case id is wrong. List them: `diabetesworld patients` |
| `diagnosis_required` | In the diagnosis task, call `submit_diagnosis(label)` before `step`. `reset` returns `None` until then |
| `episode_over` | The episode ended (28 decisions, or a diagnosis-only case). Call `reset` |
| `action_not_named` | Actions are names or `Action` members, not numbers: `"BASAL_UP"` |
| A step changes nothing (`NO_EFFECT`) | The setting is at its limit. Each axis moves two steps up and two down. See `observation["available_actions"]` |
| Results differ between Windows and Linux in a hash | Expected in the last digits of hidden glucose. Compare numbers with a tolerance ([REPRODUCIBILITY.md](REPRODUCIBILITY.md)) |
| `selfcheck` reports FAIL for a case | A file of the package changed or is damaged. Reinstall from the wheel and check its SHA-256 |
| Another package named `wm` is loaded | `diabetesworld` carries its own engine and refuses a clash. Use a clean virtual environment |

If a problem is not here, run `diabetesworld selfcheck` and keep its output.
