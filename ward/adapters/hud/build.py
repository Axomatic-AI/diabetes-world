"""Make the HUD project folder and its "Diabetes Ward" taskset.

The folder holds no task data: the three tasks live inside the release hospital and verifier images.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASKS = ("001", "002", "003")
FILES = ("env.py", "relay.py", "bridge.py", "compose.yaml", "main.Dockerfile", "agent.Dockerfile", "agent.sh")
INSTRUCTION = HERE.parents[1] / "tasks" / "instruction.md"


# The hosted builder gets the whole project folder: Compose paths are resolved from `root`.
RUNTIME = {"compose": {"document": "compose.yaml", "root": "."}}


def rows() -> list[dict]:
    """The taskset: three rows of the one template, all linked to the one environment."""
    return [
        {
            "env": "diabetes-world",
            "id": "ward",
            "args": {"task_id": task},
            "slug": f"diabetes-ward-{task}",
            "columns": {"taskset": "Diabetes Ward", "task": task},
            "runtime_config": RUNTIME,
        }
        for task in TASKS
    ]


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(0o644)  # bind-mounted files must be readable by the service user in the container


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="new project folder")
    args = ap.parse_args()
    args.out.mkdir(parents=True)
    for name in FILES:
        write(args.out / name, (HERE / name).read_text(encoding="utf-8"))
    write(args.out / "instruction.md", INSTRUCTION.read_text(encoding="utf-8"))
    write(args.out / "diabetes-ward.json", json.dumps(rows(), indent=2) + "\n")
    write(args.out / "runtime.json", json.dumps(RUNTIME) + "\n")
    write(args.out / ".dockerignore", "out\n")
    # out/ is writable by the operator's group, which the verifier's unprivileged user is added to.
    (args.out / "out").mkdir()
    (args.out / "out").chmod(0o2770)
    if hasattr(os, "getgid"):
        write(args.out / ".env", f"OUT_GID={os.getgid()}\n")
    print(args.out)


if __name__ == "__main__":
    main()
