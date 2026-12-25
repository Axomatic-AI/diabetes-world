"""Every example runs with the installed package only, exits 0 and prints its marker line."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
SCRIPTS = sorted(EXAMPLES.glob("0*.py"))


def _env() -> dict:
    """The child process must import the same diabetesworld as this process (absolute path, whatever the cwd)."""
    import diabetesworld
    env = dict(os.environ)
    root = str(Path(diabetesworld.__file__).resolve().parents[1])
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else root
    return env


def test_six_examples_exist():
    assert [p.name[:2] for p in SCRIPTS] == ["01", "02", "03", "04", "05", "06"]


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_example_runs(script, tmp_path):
    out = subprocess.run([sys.executable, str(script)], cwd=tmp_path, env=_env(), capture_output=True, text=True,
                         timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.rstrip().splitlines()[-1] == f"EXAMPLE_OK {script.name[:2]}"
    assert "Traceback" not in out.stderr


def test_examples_are_repeatable(tmp_path):
    script = EXAMPLES / "04_compare_two_policies.py"
    runs = [subprocess.run([sys.executable, str(script)], cwd=tmp_path, env=_env(), capture_output=True, text=True,
                           timeout=300).stdout for _ in range(2)]
    assert runs[0] == runs[1]


def test_examples_use_only_the_installed_package():
    for script in SCRIPTS:
        text = script.read_text("utf-8")
        assert "import wm" not in text and "from wm" not in text and "diabetesgym" not in text and "sys.path" not in text, script.name
