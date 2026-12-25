"""Run one Diabetes Ward trial with plain Docker, using the three release images.

The hospital image holds the task data and the verifier image holds the grading data. This package holds neither: it
names the task and the images. No host mount, no published port, no fixed user id: files move with `docker cp`.
Every command is an argument list; no host shell is involved.
"""

from __future__ import annotations

import atexit
import io
import json
import os
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from pathlib import Path

EVIDENCE = "/var/lib/ward/evidence"  # in the hospital (contract section 7)
SECRET = "WARD_TRIAL_SECRET"  # seals the evidence; given to the hospital and the verifier, never to the workstation
_LIVE: set[Trial] = set()


def docker(*args: str, timeout: float = 1800, data: bytes | None = None, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(["docker", *args], input=data, capture_output=True, timeout=timeout,
                          env={**os.environ, **(env or {})})
    if done.returncode:
        detail = (done.stderr or done.stdout).decode(errors="replace").strip()[-2000:]
        raise RuntimeError(f"docker {args[0]} failed (exit {done.returncode}): {detail}")
    return done.stdout.decode(errors="replace")


def images(prefix: str, tag: str) -> dict[str, str]:
    return {role: f"{prefix}diabetes-ward-{role}:{tag}" for role in ("main", "hospital", "verifier")}


def compose_file(task: str, image: dict[str, str]) -> dict:
    """One internal network per trial: the workstation reaches the hospital and nothing else (contract section 9)."""
    hardened = {"security_opt": ["no-new-privileges:true"], "pids_limit": 256}
    return {
        "services": {
            "main": {
                **hardened, "image": image["main"], "command": ["sleep", "infinity"], "cap_drop": ["NET_RAW"],
                "environment": {"WARD_URL": "http://ward:8080"}, "networks": ["wardnet"],
                "cpus": 1, "mem_limit": "1g", "pids_limit": 128,
                "depends_on": {"hospital": {"condition": "service_healthy"}},
            },
            "hospital": {
                **hardened, "image": image["hospital"], "cap_drop": ["ALL"],
                # Compose fills the variable in from its own environment, so the secret is written to no file. If it is
                # unset or empty, Compose stops: the hospital must never make a secret the verifier does not have.
                "environment": {"WARD_TASK_ID": task, SECRET: f"${{{SECRET}:?no trial secret}}"}, "networks": {"wardnet": {"aliases": ["ward"]}},
                "cpus": 2, "mem_limit": "4g",
            },
        },
        "networks": {"wardnet": {
            "internal": True,  # and no route to the host's own ports through the gateway (Docker 28 or later)
            "driver_opts": {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"},
        }},
    }


class Trial:
    """One hospital, one workstation, one private network; then one verifier."""

    def __init__(self, task: str, prefix: str, image: dict[str, str]):
        self.task = task
        self.image = image
        self.name = f"{prefix}-{uuid.uuid4().hex[:12]}"
        self.host = Path(tempfile.mkdtemp(prefix=f"{self.name}-"))  # mode 700: holds hidden truth
        self.evidence: Path | None = None  # copy on the evaluator
        self.secret = secrets.token_hex(32)  # new for every trial; held in memory only
        self.up = False
        _LIVE.add(self)

    def compose(self, *args: str, timeout: float = 1800) -> str:
        return docker("compose", "--project-name", self.name, "--project-directory", str(self.host),
                      "-f", str(self.host / "compose.json"), *args, timeout=timeout, env={SECRET: self.secret})

    def start(self) -> str:
        """Bring the hospital and workstation up; return the workstation container id."""
        (self.host / "compose.json").write_text(json.dumps(compose_file(self.task, self.image)), encoding="utf-8")
        self.up = True
        self.compose("up", "--detach", "--wait")
        return self.compose("ps", "--quiet", "main").strip()

    def collect(self) -> None:
        """Agent stopped: seal inside the hospital, copy the evidence out, remove the trial."""
        self.compose("stop", "main", timeout=120)
        self.compose("exec", "-T", "hospital", "ward-hospital", "finalize", "--cause", "closed_early", timeout=120)
        self.compose("cp", f"hospital:{EVIDENCE}", str(self.host / "evidence"))
        self.evidence = self.host / "evidence"
        self.down()

    def down(self) -> None:
        if self.up:
            self.compose("down", "--volumes", "--remove-orphans", "--timeout", "5", timeout=300)
            self.up = False

    def grade(self) -> tuple[dict | None, dict | None, dict]:
        """Run the verifier image with no network. Return (reward.json, score.json, details.json); the first two are
        None without a valid grade. No `--mode` is passed: `WARD_GRADING_MODE`, if set here, decides."""
        name = f"{self.name}-verify"
        try:
            docker("create", "--name", name, "--network", "none", "--security-opt", "no-new-privileges",
                   "--cap-drop", "ALL", "--memory", "2g", "--cpus", "1",
                   "--env", "WARD_GRADING_MODE",  # forwarded only when set in the evaluator's environment
                   "--env", SECRET,  # by name: the value stays off the command line
                   self.image["verifier"], "ward-verify", "--task", self.task,
                   "--evidence", "/evidence", "--out", "/logs/verifier", env={SECRET: self.secret})
            docker("cp", "-", f"{name}:/", data=archive(self.evidence))
            done = subprocess.run(["docker", "start", "--attach", name], capture_output=True, timeout=600)
            out = Path(tempfile.mkdtemp(dir=self.host)) / "verifier"  # never read an earlier grade's files
            docker("cp", f"{name}:/logs/verifier", str(out))
            details = read_json(out / "details.json")
            if details is None and done.returncode == 2:  # configuration error: the verifier writes no grade
                said = (done.stderr or done.stdout).decode(errors="replace").strip()[-1000:]
                return None, None, {"status": "CONFIG_ERROR", "invalid_reason": said}
            if details is None:
                raise RuntimeError(f"verifier wrote no details.json (exit {done.returncode}): "
                                   f"{done.stderr.decode(errors='replace')[-1000:]}")
            return read_json(out / "reward.json"), read_json(out / "score.json"), details
        finally:
            subprocess.run(["docker", "rm", "--force", name], capture_output=True)

    def close(self) -> None:
        """Remove containers and the evaluator-side copy of the evidence."""
        try:
            self.down()
        finally:
            shutil.rmtree(self.host, ignore_errors=True)
            _LIVE.discard(self)


def read_json(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def archive(folder: Path) -> bytes:
    """A tar of the evidence folder as `/evidence`, readable by any verifier user."""

    def open_read(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        info.mode = 0o755 if info.isdir() else 0o644
        return info

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        tar.add(folder, arcname="evidence", filter=open_read)
    return buffer.getvalue()


@atexit.register
def _cleanup() -> None:
    for trial in list(_LIVE):
        try:
            trial.close()
        except Exception:  # noqa: BLE001 - last resort at interpreter exit; keep removing the others
            pass
