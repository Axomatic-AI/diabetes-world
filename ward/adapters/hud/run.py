"""Run one Diabetes Ward task locally with a scripted agent. No model, no HUD account.

    python run.py --project <folder made by build.py> --task 001 [--agent nothing]

The scripted player is the example in example/: it changes no setting.
"""

from __future__ import annotations

import os

# Before importing hud: no upload, no CLI analytics, no local trace files.
os.environ["HUD_TELEMETRY_ENABLED"] = "0"
os.environ["HUD_CLI_ANALYTICS_ENABLED"] = "0"
os.environ["HUD_TRACE_DIR"] = ""
os.environ.pop("HUD_API_KEY", None)

import argparse  # noqa: E402
import asyncio  # noqa: E402
import base64  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from hud import Taskset  # noqa: E402
from hud.agents.noop import NoopAgent  # noqa: E402
from hud.agents.oracle import OracleAgent  # noqa: E402
from hud.eval.run import rollout  # noqa: E402
from hud.runtime import DockerRuntime  # noqa: E402


def solution(folder: Path, command: str) -> dict:
    """Scripted files and a command as a HUD solution row. Held here, never in an image."""
    files = [
        {"path": p.relative_to(folder).as_posix(), "content": base64.b64encode(p.read_bytes().replace(b"\r\n", b"\n")).decode(),
         "encoding": "base64"}
        for p in sorted(folder.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    ]
    return {"kind": "solution", "steps": [{"kind": "ssh", "files": files, "command": command}], "answer": "done"}


EXAMPLE = Path(__file__).resolve().parent / "example"


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", type=Path, required=True)
    ap.add_argument("--task", choices=("001", "002", "003"), required=True)
    ap.add_argument("--agent", choices=("scripted", "nothing"), default="scripted")
    ap.add_argument("--solution", type=Path, default=EXAMPLE, help="folder of a scripted player with solve.sh")
    ap.add_argument("--command", default="bash /solution/solve.sh")
    ap.add_argument("--timeout", type=float, default=2400)
    args = ap.parse_args()
    project = args.project.resolve()
    task = Taskset.from_file(project / "diabetes-ward.json")[f"diabetes-ward-{args.task}"]
    task.validation = [solution(args.solution, args.command)]
    agent = OracleAgent() if args.agent == "scripted" else NoopAgent()
    out = project / "out"
    # Results hold hidden truth, so they are kept beside the project folder, never inside it.
    kept = project.with_name(f"{project.name}-results") / f"{args.task}-{args.agent}"
    for name in ("evidence", "verifier"):
        shutil.rmtree(out / name, ignore_errors=True)
    trace = await rollout(task, agent, runtime=DockerRuntime(), rollout_timeout=args.timeout)
    grade = trace.grade
    result = {
        "task": task.slug,
        "status": trace.status,
        "reward": None if grade is None or grade.is_error else grade.reward,
        "score": None if grade is None else grade.info.get("score"),
        "score_kind": None if grade is None else grade.info.get("score_kind"),
        "authentication": None if grade is None else grade.info.get("authentication"),
        "info": {} if grade is None else grade.info,
        "error": None if grade is None or not grade.is_error else grade.content,
    }
    shutil.rmtree(kept, ignore_errors=True)
    kept.mkdir(parents=True, mode=0o700)
    for name in ("evidence", "verifier"):
        if (out / name).is_dir():
            shutil.move(out / name, kept / name)
    (kept / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
    return 0 if result["reward"] is not None and trace.status == "completed" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
