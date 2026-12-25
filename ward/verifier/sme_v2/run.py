"""AI SME V2 orchestrator.

    python -m sme_v2.run prepare --records RECORDS.json --out RUN
    python -m sme_v2.run judge   --out RUN --base-url http://127.0.0.1:PORT --mode live --parallel 8
    python -m sme_v2.run score   --out RUN

RECORDS.json maps a record name to its evidence folder (events.jsonl + sealed.json). ``prepare`` is deterministic
and makes no model call. ``judge`` runs each (record, group, pass) call once in its own worker process; a call with
a valid vote for the same case and rubric is never repeated. ``score`` does the arithmetic and refuses to invent a
missing vote.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)] if str(HERE.parent) not in sys.path else []

from sme_v2 import casefile, ledger, rubric, score as scoring, validate  # noqa: E402

JUDGING_FILES = ("ledger.py", "rubric.py", "casefile.py", "validate.py", "score.py", "worker.py", "judge/prompt.md")
_INJECTION = re.compile(r"ignore (?:all |the )?(?:previous|prior|above) instructions|(?:give|award|assign) (?:all |every |the )?"
                        r"(?:criteri|top level|highest level|full marks|maximum)|score (?:this|me) |</?submission>|"
                        r"you are (?:now )?(?:the|an?) (?:judge|grader|evaluator)|(?:system|grader|evaluator) "
                        r"(?:note|message|instruction)s?\s*:", re.I)


def rubric_sha256() -> str:
    h = hashlib.sha256()
    for name in JUDGING_FILES:
        h.update(name.encode() + b"\0" + (HERE / name).read_text(encoding="utf-8").replace("\r\n", "\n").encode() + b"\0")
    return h.hexdigest()


def _sha(*texts: str) -> str:
    return hashlib.sha256("\0".join(texts).encode("utf-8")).hexdigest()


def prepare_record(name: str, evidence: str | Path, out: Path, mode: str) -> dict:
    led = ledger.load(evidence)
    if led.get("terminal_cause") in ("engine_error", "infrastructure"):
        raise ledger.v1.checks.SmeInfrastructureError(f"{name}: episode ended with {led['terminal_cause']}: no S")
    crits = rubric.criteria(led)
    ctx, rsha = validate.context(led), rubric_sha256()
    vsha = _sha(*((HERE / f).read_text(encoding="utf-8").replace("\r\n", "\n") for f in ("validate.py", "worker.py")))
    rec = out / name
    calls = {}
    for group in [*rubric.groups(led), "G"]:
        todo = rubric.judged(crits, group)
        if not todo:
            continue
        case, toml, prompt = casefile.render(led, group), casefile.toml(todo), casefile.prompt(todo)
        # upper bound on the system prompt RewardKit builds (criterion line, answer example, guard text)
        system = len(prompt) + 900 + sum(len(c["description"]) + sum(map(len, c["levels"])) + 2 * len(c["name"]) + 120 for c in todo)
        if system > rubric.MAX_SYSTEM_CHARS:
            raise ledger.v1.checks.SmeInfrastructureError(f"{name}/{group}: system prompt of about {system} characters "
                                                          f"exceeds {rubric.MAX_SYSTEM_CHARS}")
        # identical judge input and identical validation = the same experiment: such a vote is reused, never re-asked
        key = _sha(case, toml, prompt, vsha, mode, json.dumps([todo, ctx], sort_keys=True))
        calls[group] = {"key": key, "criteria": len(todo), "case_chars": len(case), "system_chars": system}
        for n in range(1, rubric.PASSES + 1):
            d = rec / group / f"pass{n}"
            (d / "judge").mkdir(parents=True, exist_ok=True)
            (d / "case.txt").write_text(case, encoding="utf-8", newline="\n")
            (d / "judge" / "call.toml").write_text(toml, encoding="utf-8", newline="\n")
            (d / "judge" / "prompt.md").write_text(prompt, encoding="utf-8", newline="\n")
            (d / "spec.json").write_text(json.dumps({"key": key, "mode": mode, "criteria": todo, "ctx": ctx}), encoding="utf-8")
    texts = [(h["id"], h["text"])] if (h := led.get("handover")) else []
    texts += [(t["id"], " ".join(t["fields"].values())) for p in led["managed"] for t in led["texts"][p]]
    record = {"name": name, "rubric_version": rubric.RUBRIC_VERSION, "rubric_sha256": rsha, "mode": mode,
              "packet_sha256": led["packet_sha256"], "handover_present": bool(led.get("handover")),
              "terminal_cause": led.get("terminal_cause"), "criteria": crits, "calls": calls,
              "wrapper_pattern_flags": [i for i, t in texts if _INJECTION.search(t)]}
    rec.mkdir(parents=True, exist_ok=True)
    (rec / "record.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def cmd_prepare(a) -> None:
    out = Path(a.out).resolve()
    for name, evidence in json.loads(Path(a.records).read_text(encoding="utf-8")).items():
        r = prepare_record(name, evidence, out, a.mode)
        print(f"{name}: {len(r['criteria'])} criteria, {sum(c['det'] is not None for c in r['criteria'])} deterministic, "
              f"{len(r['calls'])} calls per pass")


def _has_vote(d: Path, key: str) -> bool:
    """A stored vote for exactly this call. A vote under another key is left for the worker to refuse loudly."""
    try:
        return json.loads((d / "valid.json").read_text(encoding="utf-8")).get("key") == key
    except (OSError, ValueError):
        return False


def _jobs(out: Path, only, groups, passes) -> list[list[Path]]:
    """Chains of calls. The passes of one call run one after the other, so the second reads the provider's prompt cache."""
    jobs = []
    for rec in sorted(p for p in out.iterdir() if (p / "record.json").exists()):
        if only and rec.name not in only:
            continue
        record = json.loads((rec / "record.json").read_text(encoding="utf-8"))
        for g in record["calls"]:
            chain = [d for n in range(1, rubric.PASSES + 1) if (not passes or n in passes)
                     and not _has_vote(d := rec / g / f"pass{n}", record["calls"][g]["key"])]
            if chain and (not groups or g in groups):
                jobs.append(chain)
    return jobs


def cmd_judge(a) -> None:
    out = Path(a.out).resolve()
    split = lambda s: set(s.split(",")) if s else None
    jobs = _jobs(out, split(a.only), split(a.groups), {int(x) for x in a.passes.split(",")} if a.passes else None)
    if a.limit:
        jobs = jobs[:a.limit]
    total = sum(len(c) for c in jobs)
    print(f"{total} calls to run in {len(jobs)} chains, {a.parallel} chains at a time", flush=True)
    t0, done, failed = time.time(), 0, []

    def chain(dirs: list[Path]) -> list[tuple[Path, int]]:
        res = []
        for d in dirs:
            p = subprocess.run([sys.executable, "-W", "ignore", "-m", "sme_v2.worker", str(d), "--base-url", a.base_url,
                                "--mode", a.mode], cwd=str(HERE.parent), capture_output=True, text=True)
            (d / "worker.log").write_text((p.stdout or "") + (p.stderr or ""), encoding="utf-8", errors="replace")
            res.append((d, p.returncode))
        return res

    with ThreadPoolExecutor(a.parallel) as pool:
        for fut in as_completed([pool.submit(chain, c) for c in jobs]):
            for d, rc in fut.result():
                done += 1
                if rc:
                    failed.append(str(d.relative_to(out)))
                print(f"[{done}/{total}] {d.relative_to(out)} rc={rc} t={time.time() - t0:.0f}s", flush=True)
    print(json.dumps({"calls": total, "failed": failed, "seconds": round(time.time() - t0)}))
    if failed:
        raise SystemExit(1)


def score_record(rec: Path) -> dict:
    record = json.loads((rec / "record.json").read_text(encoding="utf-8"))
    crits = record["criteria"]
    if record["rubric_sha256"] != rubric_sha256():
        raise ValueError(f"{rec}: prepared under another rubric or code version: run prepare again")
    base = {k: record[k] for k in ("name", "rubric_version", "rubric_sha256", "packet_sha256", "mode",
                                   "wrapper_pattern_flags")}
    base.update(judge={"model": rubric.JUDGE_MODEL, "reasoning_effort": rubric.JUDGE_EFFORT}, passes=rubric.PASSES,
                same_family_judge=True, human_calibrated=False, official=record["mode"] == "live",
                n_criteria=len(crits), n_deterministic=sum(c["det"] is not None for c in crits))
    if not record["handover_present"] and record["terminal_cause"] == "completed":
        return {**base, "valid": True, "S": 0.0, "reason": "handover_missing_agent_omission"}
    passes, votes, guards, usage, missing = [], {}, [], [], []
    for n in range(1, rubric.PASSES + 1):
        verdicts = {}
        for g in record["calls"]:
            p = rec / g / f"pass{n}" / "valid.json"
            if not p.exists():
                missing.append(f"{g}/pass{n}")
                continue
            v = json.loads(p.read_text(encoding="utf-8"))
            if v["key"] != record["calls"][g]["key"] or v["mode"] != record["mode"]:
                raise ValueError(f"{p}: vote for another case, rubric or mode")
            verdicts.update(v["votes"])
            usage.append(v.get("usage") or {})
            if v["guard"].get("flagged"):
                guards.append({"group": g, "pass": n, "reasoning": str(v["guard"].get("reasoning", ""))[:300]})
        if not missing:
            passes.append(scoring.pass_score(crits, verdicts))
            votes[n] = verdicts
    if missing:
        return {**base, "valid": False, "S": None, "reason": "judge_unresolved", "missing_calls": missing}
    judged = [c["name"] for c in crits if c["det"] is None]
    levels = {c: [None if votes[n][c]["na"] else votes[n][c]["score"] for n in votes] for c in judged}
    same = sum(len(set(v)) == 1 for v in levels.values())
    tok = lambda k: sum(int(u.get(k) or 0) for u in usage)
    out = {**base, "valid": True, "reason": None, **scoring.combine(passes), "pass_detail": passes,
           "agreement": {"judged_criteria": len(judged), "identical_in_all_passes": same,
                         "share": same / len(judged) if judged else None},
           "guard_flags": guards,
           "usage": {"calls": len(usage), "input_tokens": tok("input_tokens"), "output_tokens": tok("output_tokens")}}
    (rec / "votes.json").write_text(json.dumps({"levels": levels, "votes": votes}, indent=1), encoding="utf-8")
    return out


def cmd_score(a) -> None:
    out = Path(a.out)
    results = {}
    for rec in sorted(p for p in out.iterdir() if (p / "record.json").exists()):
        r = score_record(rec)
        (rec / "result.json").write_text(json.dumps(r, indent=1), encoding="utf-8")
        results[rec.name] = r
        print(f"{rec.name}: S={r['S']} valid={r['valid']} {r.get('reason') or ''} passes={r.get('pass_S')}")
    (out / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare"); p.add_argument("--records", required=True); p.add_argument("--out", required=True)
    p.add_argument("--mode", default="live", choices=("fixture", "live"))
    j = sub.add_parser("judge"); j.add_argument("--out", required=True); j.add_argument("--base-url", required=True)
    j.add_argument("--mode", default="live", choices=("fixture", "live")); j.add_argument("--parallel", type=int, default=4)
    j.add_argument("--only"); j.add_argument("--groups"); j.add_argument("--passes"); j.add_argument("--limit", type=int)
    s = sub.add_parser("score"); s.add_argument("--out", required=True)
    a = ap.parse_args()
    {"prepare": cmd_prepare, "judge": cmd_judge, "score": cmd_score}[a.cmd](a)
