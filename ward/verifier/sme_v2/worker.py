"""One judge call: the real harbor-rewardkit over one case file, then deterministic validation of the answer.

    python -m sme_v2.worker CALLDIR --base-url http://127.0.0.1:PORT --mode live|fixture

CALLDIR (written by run.py prepare) holds case.txt, judge/call.toml, judge/prompt.md and spec.json. The result is
CALLDIR/valid.json. A call whose answer cannot be validated is asked once more; after that it has no vote
(errors.json), and nothing is imputed. Runs as its own process because rewardkit needs the working directory and a
clean environment. The model is reached only through a loopback address with a placeholder key.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.metadata
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ATTEMPTS = 2
#: answers refused by validation, over all invocations, after which a call is left without a vote
MAX_REFUSED = 4
_DROP = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy",
         "https_proxy", "all_proxy")


def parse(details_path: Path, crits: list[dict], ctx: dict) -> dict:
    from . import validate
    details = json.loads(details_path.read_text(encoding="utf-8"))
    if len(details) != 1:
        raise ValueError(f"expected one reward in details, got {sorted(details)}")
    d = next(iter(details.values()))
    if not isinstance(d, dict) or d.get("kind") != "llm" or not isinstance(d.get("criteria"), list):
        raise ValueError("unrecognised rewardkit details schema")
    got = {}
    for c in d["criteria"]:
        if c.get("name") in got:
            raise ValueError(f"duplicate criterion {c.get('name')!r}")
        if c.get("error"):
            raise ValueError(f"{c.get('name')}: {c['error']}")
        got[c.get("name")] = c
    want = [c["name"] for c in crits]
    if sorted(got) != sorted(want):
        raise ValueError(f"criteria mismatch: absent {sorted(set(want) - set(got))}, extra {sorted(set(got) - set(want))}")
    votes = {}
    for c in crits:
        a = got[c["name"]]
        v = validate.check(c, {"score": a.get("raw"), "reasoning": a.get("reasoning")}, ctx)
        votes[c["name"]] = {**v, "reasoning": str(a.get("reasoning") or "").strip()}
    guard = d.get("guard")
    if not isinstance(guard, dict) or guard.get("flagged") is None:
        raise ValueError("guard verdict absent")
    return {"votes": votes, "guard": guard, "usage": d.get("usage", {}), "model": d["judge"]["model"]}


def run(call_dir: Path, base_url: str, mode: str) -> int:
    if not re.fullmatch(r"http://127\.0\.0\.1:\d+", base_url):
        raise SystemExit("the judge is reached through a loopback address only")
    spec = json.loads((call_dir / "spec.json").read_text(encoding="utf-8"))
    if spec["mode"] != mode:
        raise SystemExit(f"{call_dir} was prepared for mode {spec['mode']!r}, not {mode!r}")
    valid = call_dir / "valid.json"
    if valid.exists():
        if json.loads(valid.read_text(encoding="utf-8")).get("key") == spec["key"]:
            return 0                                             # a valid vote is kept: never asked again
        raise SystemExit(f"{call_dir} holds a vote for another case or rubric: use a new run folder")
    for k in [k for k in os.environ if k.startswith("REWARDKIT_")] + list(_DROP):
        os.environ.pop(k, None)
    os.environ.update(ANTHROPIC_API_BASE=base_url, ANTHROPIC_BASE_URL=base_url,
                      ANTHROPIC_API_KEY="bridge-no-key" if mode == "live" else "fixture-not-a-key",
                      NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    from dward_verifier.sme.judge import _import_rewardkit      # Windows-only stub of an unused sandbox module
    rewardkit = _import_rewardkit()
    errors_path = call_dir / "errors.json"
    errors = json.loads(errors_path.read_text(encoding="utf-8")) if errors_path.exists() else []
    if sum(e.get("kind") == "answer" for e in errors) >= MAX_REFUSED:
        return 4                                                 # refused too often: the call stays without a vote
    judge_dir = (call_dir / "judge").resolve()
    home = Path.cwd()
    for attempt in range(1, ATTEMPTS + 1):
        work = Path(tempfile.mkdtemp(prefix=f"attempt{attempt}_", dir=call_dir)).resolve()
        shutil.copyfile(call_dir / "case.txt", work / "case.txt")
        kind = "call"                                            # the route or rewardkit failed: no answer came back
        try:
            with contextlib.chdir(work):                         # judge TOML `files` are cwd-relative in rewardkit
                rewardkit.run(judge_dir, workspace=work, output=work / "reward.json")
            kind = "answer"                                      # an answer came back and is refused as a vote
            parsed = parse(work / "reward-details.json", spec["criteria"], spec["ctx"])
        except Exception as e:                                   # any failure: this attempt has no vote
            os.chdir(home)
            inner = "; ".join(f"{type(x).__name__}: {x}" for x in getattr(e, "exceptions", ()))   # TaskGroup wraps the cause
            errors.append({"attempt": attempt, "kind": kind, "dir": work.name,
                           "error": f"{type(e).__name__}: {e} {inner}"[:1200]})
            errors_path.write_text(json.dumps(errors, indent=1), encoding="utf-8")
            continue
        tmp = call_dir / "valid.json.tmp"
        tmp.write_text(json.dumps({"key": spec["key"], "mode": mode, "attempt": attempt, "dir": work.name,
                                   "rewardkit": importlib.metadata.version("harbor-rewardkit"), **parsed},
                                  indent=1), encoding="utf-8")
        os.replace(tmp, valid)                                   # a killed worker never leaves half a vote
        return 0
    return 3


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("call_dir")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--mode", default="fixture", choices=("fixture", "live"))
    a = ap.parse_args()
    sys.exit(run(Path(a.call_dir).resolve(), a.base_url, a.mode))
