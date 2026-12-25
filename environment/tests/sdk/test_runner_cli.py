"""Batch runner, command line and process-level rules. Subprocess tests use whichever package is importable here."""
import json
import os
import subprocess
import sys
from pathlib import Path

import diabetesworld
from diabetesworld import run_episodes
from diabetesworld.cli import main

from conftest import ALL, DIAGNOSIS, MANAGEMENT

PACKAGE_ROOT = str(Path(diabetesworld.__file__).resolve().parents[1])


def test_run_episodes_is_reproducible(tmp_path):
    def policy(observation, report, status):
        return "BASAL_UP" if status.turn % 2 else "MAINTAIN"
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    first = run_episodes(policy, out=a)
    run_episodes(policy, out=b)
    assert a.read_bytes() == b.read_bytes()
    assert [r["patient_id"] for r in first] == ALL
    assert [json.loads(x) for x in a.read_text(encoding="utf-8").splitlines()] == first
    assert [r["patient_id"] for r in first if r.get("skipped")] == DIAGNOSIS
    assert all(len(r["actions"]) == 28 for r in first if r["patient_id"] in MANAGEMENT)
    policy.diagnose = lambda report: "type_1"
    assert not any(r.get("skipped") for r in run_episodes(policy))


def test_cli(tmp_path, capsys):
    assert main(["version"]) == 0 and capsys.readouterr().out.strip() == diabetesworld.__version__
    assert main(["patients", "--json"]) == 0 and len(json.loads(capsys.readouterr().out)) == len(ALL)
    out = tmp_path / "r.jsonl"
    assert main(["run", "--policy", "random", "--patients", MANAGEMENT[0], "--out", str(out)]) == 0
    first = out.read_bytes()
    assert main(["run", "--policy", "random", "--patients", MANAGEMENT[0], "--out", str(out)]) == 0
    assert out.read_bytes() == first
    assert main(["run", "--actions", "BOLUS", "--patients", MANAGEMENT[0]]) == 2
    assert main(["run", "--patients", "nobody"]) == 2


GUARDED = r"""
import json, os, sys
attempts = []
def guard(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system", "urllib.")):
        attempts.append(event)
        raise RuntimeError("blocked: " + event)
import platform; platform.system(), platform.machine()   # CPython may run `ver` once on Windows
sys.addaudithook(guard)
import diabetesworld
from diabetesworld.cli import main
own = os.path.dirname(diabetesworld.__file__) + os.sep   # includes the engine modules under _vendor
code = main(["selfcheck"])
third = sorted({m.split(".")[0] for m, v in list(sys.modules.items())
                if "site-packages" in (f := str(getattr(v, "__file__", "") or "")) and not f.startswith(own)}
               - {"diabetesworld", "_distutils_hack"})
bad = [m for m in ("diabetesgym", "lightgbm", "sklearn", "scipy", "pandas") if m in sys.modules]
print(json.dumps({"code": code, "third": third, "bad": bad, "attempts": attempts}))
"""


def test_selfcheck_offline_with_numpy_only():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DG_", "PYTHON"))}
    env.update(PYTHONPATH=PACKAGE_ROOT, PYTHONDONTWRITEBYTECODE="1")
    if "site-packages" in PACKAGE_ROOT:
        del env["PYTHONPATH"]
    run = subprocess.run([sys.executable, "-c", GUARDED], capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got == {"code": 0, "third": ["numpy"], "bad": [], "attempts": []}, run.stdout
