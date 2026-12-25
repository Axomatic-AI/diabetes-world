"""Trigger server for the hospital and verifier sidecars. Standard library only; no grading logic.

It runs the shared product's own commands (ward/CONTRACT.md), given as JSON argv lists:
  hospital: BRIDGE_SERVE (start the ward for one task), BRIDGE_FINALIZE (Harbor's collect hook)
  verifier: BRIDGE_GRADE (the shared verifier entry point)
"{task}" in an argv item is replaced by the stored instance of the selected task, "{out}" by a temporary folder. The hospital commands get WARD_TASK_ID.
The hospital binds it to its grading network only, so the agent's workstation cannot reach it.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROLE = os.environ["BRIDGE_ROLE"]  # "hospital" or "verifier"
# public task id -> the instance stored in the images (ward/tasks/tasks.json)
TASKS = dict(pair.split(":") for pair in os.environ.get("BRIDGE_TASKS", "001:001,002:002,003:005").split(","))
EVIDENCE = Path(os.environ.get("BRIDGE_EVIDENCE", "/var/lib/ward/evidence"))
OUT = Path(os.environ.get("BRIDGE_OUT", "/out"))
selected: dict = {}
WARD_PORT = int(os.environ.get("WARD_PORT", "8080"))


def argv(name: str, task: str, out: str = "") -> list[str]:
    return [item.replace("{task}", TASKS[task]).replace("{out}", out) for item in json.loads(os.environ[name])]


def environment(task: str) -> dict[str, str]:
    return {**os.environ, "WARD_TASK_ID": f"diabetes-ward-{TASKS[task]}"}


def select(task: str) -> dict:
    """Start the ward for one task. One task per container life."""
    if selected.get("task", task) != task:
        raise ValueError("another task is already running in this hospital")
    if "task" not in selected:
        selected["process"] = subprocess.Popen(argv("BRIDGE_SERVE", task), env=environment(task))
        selected["task"] = task
    return {"task": task}


def ready() -> dict:
    """True once the selected ward answers on its public port."""
    try:
        with socket.create_connection(("127.0.0.1", WARD_PORT), timeout=2):
            return {"ready": True}
    except OSError:
        return {"ready": False}


def finalize() -> dict:
    task = selected["task"]
    done = subprocess.run(argv("BRIDGE_FINALIZE", task), env=environment(task), timeout=120)
    return {"exit_code": done.returncode}


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def export(verifier_out: Path) -> bool:
    """Best-effort copy of the result and the whole evidence folder to out/; the grade never depends on it.

    Files are group-writable so the operator, whose group this service was given, can read and remove them.
    """
    old = os.umask(0o007)
    try:
        for name, source in (("verifier", verifier_out), ("evidence", EVIDENCE)):
            target = OUT / name
            shutil.rmtree(target, ignore_errors=True)
            for file in source.rglob("*") if source.is_dir() else ():
                if file.is_file():
                    copy = target / file.relative_to(source)
                    copy.parent.mkdir(parents=True, exist_ok=True)
                    copy.write_bytes(file.read_bytes())
                    copy.chmod(0o660)
        return True
    except OSError as exc:
        print(f"export to {OUT} failed: {exc}", flush=True)
        return False
    finally:
        os.umask(old)


def grade(task: str) -> dict:
    """Run the shared verifier. No reward file means no reward; nothing is filled in."""
    with tempfile.TemporaryDirectory() as temp:
        done = subprocess.run(argv("BRIDGE_GRADE", task, temp), timeout=600)
        reward = read(Path(temp) / "reward.json").get("reward")
        details = read(Path(temp) / "details.json")
        exported = export(Path(temp))
    # Scores only: labels, true glucose and calibration values stay on this side.
    safe = {k: details[k] for k in ("status", "valid", "invalid_reason", "grading_mode", "score_kind", "score", "D", "M", "authentication") if k in details}
    return {"exit_code": done.returncode, "reward": reward if done.returncode == 0 else None, "summary": safe,
            "exported": exported}


class Handler(BaseHTTPRequestHandler):
    def reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self.reply(200 if self.path == "/healthz" else 404, {})

    def do_POST(self) -> None:
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            task = body.get("task")
            if self.path in ("/select", "/grade") and task not in TASKS:
                raise ValueError("unknown task")
            if ROLE == "hospital" and self.path == "/select":
                self.reply(200, select(task))
            elif ROLE == "hospital" and self.path == "/ready":
                self.reply(200, ready())
            elif ROLE == "hospital" and self.path == "/finalize":
                self.reply(200, finalize())
            elif ROLE == "verifier" and self.path == "/grade":
                self.reply(200, grade(task))
            else:
                self.reply(404, {"error": "no such call"})
        except Exception as exc:  # reported to the caller, never turned into a score
            self.reply(500, {"error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    ThreadingHTTPServer((os.environ.get("BRIDGE_BIND", "0.0.0.0"), int(os.environ.get("BRIDGE_PORT", "8090"))), Handler).serve_forever()
