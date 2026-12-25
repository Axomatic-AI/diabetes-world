"""The per-trial evidence secret, on the real images. Needs Docker and the three images; skipped without them.

    python -m pytest tests/test_trial_secret.py      (or: python tests/test_trial_secret.py)

One hold episode of task 001. The workstation must not hold the secret, and the verifier must grade only with it.
"""

import importlib.util
import json
import os
import subprocess
from pathlib import Path

from diabetes_ward.stack import Trial, images

TAG = os.environ.get("WARD_IMAGE_TAG", "1.0.0rc1")
IMAGES = images(os.environ.get("WARD_IMAGE_PREFIX", ""), TAG)
example = importlib.util.spec_from_file_location("example", Path(__file__).parents[1] / "examples/scripted_model.py")
scripted_model = importlib.util.module_from_spec(example)
example.loader.exec_module(scripted_model)

# Everything the workstation's root can read: every process environment and every regular file. The pattern comes on
# standard input, so it is in no command line.
SEARCH = ("read -r s; for f in /proc/[0-9]*/environ; do tr '\\0' '\\n' < $f 2>/dev/null; done | grep -c -- \"$s\"; "
          "grep -rIl --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev -- \"$s\" / 2>/dev/null | wc -l; "
          "env | grep -c WARD_TRIAL")


def have_images() -> bool:
    try:
        return all(subprocess.run(["docker", "image", "inspect", i], capture_output=True).returncode == 0
                   for i in IMAGES.values())
    except OSError:
        return False


def test_trial_secret():
    if not have_images():
        import pytest

        pytest.skip("needs Docker and the three Diabetes Ward images")
    trial, other = Trial("diabetes-ward-001", "diabetes-ward-test", IMAGES), None
    try:
        other = Trial("diabetes-ward-001", "diabetes-ward-test", IMAGES)
        assert trial.secret != other.secret and len(trial.secret) >= 32
        main = trial.start()
        found = subprocess.run(["docker", "exec", "-i", "--user", "0", main, "sh", "-c", SEARCH],
                               input=trial.secret + "\n", capture_output=True, text=True).stdout.split()
        assert found == ["0", "0", "0"], "the workstation can read the trial secret"
        subprocess.run(["docker", "exec", "--user", "doctor", "--workdir", "/workspace", main, "bash", "-c",
                        scripted_model.HOLD], check=True, capture_output=True)
        trial.collect()
        assert trial.secret not in "".join(p.read_text(errors="replace") for p in trial.evidence.iterdir())

        reward, score, details = trial.grade()
        assert details["status"] == "DETERMINISTIC_GRADED" and reward and score, json.dumps(details)[:500]
        right = trial.secret
        for wrong in ("", other.secret):
            trial.secret = wrong
            reward, score, details = trial.grade()
            assert reward is None and score is None and details["status"] == "UNGRADED", details["status"]
            print("without the right secret:", details["invalid_reason"][:90])
        trial.secret = right
    finally:
        trial.close()
        if other is not None:
            other.close()


if __name__ == "__main__":
    test_trial_secret()
    print("trial secret: ok")
