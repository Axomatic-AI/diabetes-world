"""Command line: ``diabetesworld patients | run | playground | version | selfcheck``."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from pathlib import Path

from diabetesworld import __version__, cases
from diabetesworld.errors import DiabetesWorldError

CYCLE = ("BASAL_UP", "MEAL_COVER_UP", "MAINTAIN", "BASAL_DOWN", "MEAL_COVER_DOWN", "MAINTAIN", "BASAL_UP")


def _select(a: argparse.Namespace) -> list:
    """The patients matching the filter options. A value no patient has is a mistake and is explained."""
    wanted = {k: getattr(a, k) for k in cases.FILTERS if getattr(a, k) is not None}
    if wanted:
        valid = cases.available_values(a.cases_dir)
        for key, value in wanted.items():
            if value not in valid[key]:
                raise DiabetesWorldError("unknown_value", f"--{key.replace('_', '-')} {value!r} matches no "
                                         f"patient; valid values: {', '.join(valid[key])}")
    return cases.patients(a.cases_dir, **wanted)


def _patients(a: argparse.Namespace) -> int:
    found = _select(a)
    if a.json:
        print(json.dumps([p.to_dict() for p in found], indent=1))
    else:
        rows = [(p.id, p.task, p.age_band, p.sex, p.bmi_band, p.scenario, p.title) for p in found]
        widths = [max(map(len, column)) for column in zip(*rows)]
        for row in rows:
            print("  ".join(value.ljust(width) for value, width in zip(row, widths)).rstrip())
        print(f"{len(found)} patient(s)")
    return 0 if found else 1


def _policy(a: argparse.Namespace):
    from diabetesworld import _engine
    if a.actions:
        names = [x.strip() for x in a.actions.split(",") if x.strip()]
        if not names:
            raise DiabetesWorldError("action_not_named", "--actions is empty")
        choose = lambda turn: names[turn % len(names)]          # noqa: E731  (a short list repeats)
    elif a.policy == "cycle":
        choose = lambda turn: CYCLE[turn % len(CYCLE)]          # noqa: E731
    elif a.policy == "random":
        # a fixed function of (policy seed, turn), so a rerun gives the same choices
        choose = lambda turn: random.Random(f"{a.policy_seed}|{turn}").choice(_engine.ACTIONS)  # noqa: E731
    else:
        choose = lambda turn: "MAINTAIN"                        # noqa: E731

    def policy(observation, report, status):
        return choose(status.turn)
    if a.diagnosis:
        policy.diagnose = lambda report: a.diagnosis
    return policy


def _run(a: argparse.Namespace) -> int:
    from diabetesworld.runner import run_episodes
    ids = [x for x in a.patients.split(",") if x] if a.patients else None
    if any(getattr(a, k) is not None for k in cases.FILTERS):
        matching = [p.id for p in _select(a)]
        ids = matching if ids is None else [i for i in ids if i in matching]
        if not ids:
            raise DiabetesWorldError("no_matching_patient", "no patient matches the filters")
    results = run_episodes(_policy(a), ids, seed=a.seed, out=a.out, cases_dir=a.cases_dir)
    for r in results:
        tir = r["metrics"]["observed_cgm"].get("tir_70_180")
        note = r.get("skipped") or r["terminal_reason"]
        print(f"{r['patient_id']:<16} decisions={len(r['actions']):<3} {note:<34} "
              f"time-in-range={'-' if tir is None else format(tir, '.3f')}", file=sys.stderr if a.out else sys.stdout)
    if a.out:
        print(f"{len(results)} episode(s) written to {a.out}")
    return 0


def _vendor_problems() -> list[str]:
    root = Path(__file__).resolve().parent / "_vendor"
    listed = json.loads((root / "VENDOR_MANIFEST.json").read_text(encoding="utf-8"))["files"]
    return [r["path"] for r in listed
            if not (root / r["path"]).is_file()
            or hashlib.sha256((root / r["path"]).read_bytes()).hexdigest() != r["sha256"]]


def _selfcheck_case(env, pid: str) -> str:
    """Empty string = the case resets, plays to its end twice and gives the same result."""
    from diabetesworld import _engine
    runs = []
    for _ in range(2):
        env.reset(pid)
        diagnosis = env.status.phase == "assessment"
        if diagnosis:
            env.submit_diagnosis("type_1")
        while env.status.phase == "management":
            env.step(CYCLE[env.status.turn % len(CYCLE)])
        t = env.export_trajectory()
        runs.append(t)
    if runs[0] != runs[1]:
        return "a rerun gave a different result"
    if runs[0]["terminal_reason"] == "completed_14_days" and len(runs[0]["actions"]) == _engine.N_DECISIONS:
        return ""
    if diagnosis and runs[0]["terminal_reason"] == "assessment_complete_out_of_scope":
        return ""
    return f"ended early: {runs[0]['terminal_reason']} after {len(runs[0]['actions'])} decisions"


def _selfcheck(a: argparse.Namespace) -> int:
    started = time.perf_counter()
    broken = _vendor_problems()
    print(f"{'FAIL' if broken else 'PASS'} engine files match their manifest" + (f": {broken}" if broken else ""))
    from diabetesworld.env import DiabetesWorld
    env, failures, ids = DiabetesWorld(cases_dir=a.cases_dir), int(bool(broken)), cases.ids(a.cases_dir)
    for pid in ids:
        t0 = time.perf_counter()
        try:
            problem = _selfcheck_case(env, pid)
        except Exception as e:       # a self-check reports every failure and carries on
            problem = f"{type(e).__name__}: {e}"
        failures += bool(problem)
        print(f"{'FAIL' if problem else 'PASS'} {pid} ({time.perf_counter() - t0:.2f}s){': ' + problem if problem else ''}")
    if not ids:
        failures += 1
    print(f"{'FAIL' if failures else 'PASS'}: {len(ids)} case(s), {failures} problem(s), "
          f"{time.perf_counter() - started:.1f}s, diabetesworld {__version__}")
    return 1 if failures else 0


def _playground(argv: list[str]) -> int:
    """The playground parses its own options; --cases-dir and the port range are handled here."""
    own = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    own.add_argument("--cases-dir")
    own.add_argument("--port")
    known, rest = own.parse_known_args(argv)
    if known.port is not None:
        if not (known.port.isdigit() and 1 <= int(known.port) <= 65535):
            print(f"error: --port must be a number from 1 to 65535, got {known.port!r}", file=sys.stderr)
            return 2
        rest += ["--port", known.port]
    if known.cases_dir:
        os.environ[cases.CASES_DIR_VARIABLE] = str(cases.resolve_dir(known.cases_dir))
    from diabetesworld.playground import main as playground
    return playground(rest)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["playground"]:
        return _playground(argv[1:])
    ap = argparse.ArgumentParser(prog="diabetesworld", description="Simulation environment over stored synthetic "
                                 "diabetes patients. Research software, not for clinical use.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="command", required=True)
    library = argparse.ArgumentParser(add_help=False)
    library.add_argument("--cases-dir", help=f"another case library (default: ${cases.CASES_DIR_VARIABLE}, else the "
                         "packaged one)")
    names = ", ".join("--" + f.replace("_", "-") for f in cases.FILTERS)
    filters = argparse.ArgumentParser(add_help=False)
    group = filters.add_argument_group("patient filters", "a value no patient has lists the valid values")
    for f in cases.FILTERS:
        group.add_argument("--" + f.replace("_", "-"), dest=f, metavar="VALUE")
    p = sub.add_parser("patients", parents=[library, filters], help=f"list the stored patients (filters: {names})",
                       description=f"List the stored patients. Filters: {names}.")
    p.add_argument("--json", action="store_true")
    r = sub.add_parser("run", parents=[library, filters], help="run a simple policy over patients",
                       description=f"Run a simple policy over patients; one JSON line per episode with --out. "
                       f"Choose patients with --patients or the filters {names}.")
    r.add_argument("--patients", help="comma-separated ids (default: all)")
    r.add_argument("--policy", choices=("maintain", "cycle", "random"), default="maintain")
    r.add_argument("--actions", help="comma-separated action names, repeated as needed (overrides --policy)")
    r.add_argument("--policy-seed", type=int, default=0, help="seed of --policy random")
    r.add_argument("--seed", type=int, help="episode seed (default: the one stored with each case)")
    r.add_argument("--diagnosis", help="label to submit for diagnosis cases (without it they are skipped)")
    r.add_argument("--out", help="JSON Lines output file")
    sub.add_parser("playground", help="start the local browser playground (see: diabetesworld playground --help)")
    sub.add_parser("version")
    sub.add_parser("selfcheck", parents=[library], help="play every stored case twice and report PASS or FAIL")
    a = ap.parse_args(argv)
    if a.command == "version":
        print(__version__)
        return 0
    try:
        return {"patients": _patients, "run": _run, "selfcheck": _selfcheck}[a.command](a)
    except (DiabetesWorldError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
