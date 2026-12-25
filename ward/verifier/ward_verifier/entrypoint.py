"""The verifier command. Standard use, offline:

    ward-verify --evidence DIR --out DIR [--task NAME] [--trial ID]
                [--mode deterministic|ai_sme] [--sme-result DIR | --sme-packet-only]

Reads the hospital's evidence, finds this verifier's own data for the task the evidence names, checks the seal of the
folder with the secret of the trial (WARD_TRIAL_SECRET_FILE, WARD_TRIAL_SECRET, or the file that the hospital left at
/var/lib/ward/secret/trial.secret), recomputes D and M and writes

  <out>/details.json     always: status, the reason when there is no reward, and the evaluator's values (private)
  <out>/reward.json      ONLY for a valid grade: {"reward": x}, x from 0 to 1
  <out>/score.json       ONLY for a valid grade: the score from 0 to 100, its kind and what it is made of
  <out>/sme/record/      --sme-packet-only: the blinded input of the separate judge step

The seal is a check inside one trial. It does not authenticate a score: details.json, score.json and the printed line say so.
No reward file means "no valid reward"; read `status`. The mode comes from --mode or WARD_GRADING_MODE, else it is
deterministic: nothing the agent can write chooses it. This program never calls a model. Mode ai_sme takes the result of
the separate judge step (`sme_v2/run.py`), which the user runs against their own model gateway. With neither a result nor
the explicit wish to judge later it is a CONFIG_ERROR (exit code 2): never a deterministic score instead, never S = 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path

from ward_common import seal, sha256_of

from . import grade                                    # the AI SME modules are loaded in mode ai_sme only


TASKS = Path(os.environ.get("WARD_VERIFIER_TASKS_DIR", "/opt/ward/tasks"))       # <task>/{expected.json,...}
STATEMENT = "local run; not independently authenticated"
SCORE = ("authentication", "score_kind", "score", "max_score", "reward", "formula", "D", "M", "raw_M", "S")   # score.json
NO_JUDGE = """ai_sme_enabled_but_no_judge_configured: this program calls no model, so mode ai_sme needs one of
  --sme-result DIR    (or WARD_SME_RESULT) the stored AI SME V2 result of exactly this record
  --sme-packet-only   write the input of the judge to OUT/sme now and grade later; no score until then
To get a result, run in the image built with `--target judge`:
  python -m sme_v2.run judge --out OUT/sme --base-url http://127.0.0.1:PORT
  python -m sme_v2.run score --out OUT/sme
127.0.0.1:PORT is a model gateway that you run with your own key. A key or gateway given to this program is not used.
For a score without an AI SME use --mode deterministic."""
#: one line of events.jsonl, as the hospital writes it
EVENT = {"seq": int, "eid": str, "kind": str, "round": int, "phase": str, "revision": int, "committed": bool, "public": dict}
KINDS = ("intake_read", "classify", "assign", "ward_view", "inspect", "act", "round", "note", "flag", "handover", "rejected")
SAID = {"classify": ("labels", dict), "handover": ("text", str)}                   # what must agree with sealed.json


class Stop(Exception):
    """No reward, for this reason."""


class ConfigError(Stop):
    """The caller's settings are wrong. The evidence was not looked at."""


def _finite(text: str) -> float:
    x = float(text)
    if not math.isfinite(x):
        raise ValueError("not a finite number")
    return x


def _parse(data: bytes) -> "dict | None":
    """One JSON object, or None. NaN and infinite numbers are not JSON."""
    try:
        doc = json.loads(data, parse_float=_finite, parse_constant=_finite)
    except (ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def _read(path: Path, fault: str = "evidence_malformed") -> dict:
    try:
        data = path.read_bytes()
    except OSError:
        raise Stop(f"lost_evidence: {path.name} missing or unreadable") from None
    doc = _parse(data)
    if doc is None:
        raise Stop(f"{fault}: {path.name} is not a JSON object")
    return doc


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, sort_keys=True, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _stamp(evidence: Path) -> dict:
    if not (evidence / seal.SEAL).exists():
        state = _read(evidence / "state.json")           # without even this the folder is lost, not unsealed
        raise Stop(f"evidence_unsealed: no {seal.SEAL}; was the episode finalized? phase={state.get('phase')} "
                   f"round={state.get('round')} cause={state.get('terminal_cause')}")
    return _read(evidence / seal.SEAL, "evidence_tampered")


def _private(stamp: dict) -> Path:
    """This verifier's own folder for the task the evidence names."""
    known = sorted(p.parent.name for p in TASKS.glob("*/expected.json"))
    if stamp.get("task") not in known:
        raise Stop(f"unknown_task: the evidence names {str(stamp.get('task'))[:40]!r}, this verifier holds {known}")
    return TASKS / stamp["task"]


def _check_stamp(evidence: Path, stamp: dict) -> None:
    """The folder is, to the byte, what the hospital of this trial sealed."""
    try:
        secret = seal.trial_secret()
    except ValueError as e:
        raise Stop(f"no_trial_secret: {e}") from None
    why = seal.problem(evidence, stamp, secret)
    if why:
        raise Stop(f"evidence_tampered: {why}")


def _event_fault(e: "dict | None", n: int) -> "str | None":
    """Why line ``n`` of the log is not an event that a hospital writes there."""
    if e is None:
        return "not a JSON object"
    for name, kind in EVENT.items():
        if type(e.get(name)) is not kind:                                  # `type`: true is not a number
            return f"{name} is missing or not of type {kind.__name__}"
    if e["kind"] not in KINDS:
        return f"unknown kind {e['kind'][:40]!r}"
    if (e["seq"], e["eid"]) != (n, f"E{n:05d}"):
        return "seq or eid is not the number of the line"
    if not isinstance(e.get("error"), (str, type(None))):
        return "error is not a text"
    if any(not isinstance(e["public"].get(side), (dict, type(None))) for side in ("request", "response")):
        return "request or response is not an object"
    field, kind = SAID.get(e["kind"], (None, None))
    if field and e["committed"] and not isinstance((e["public"].get("request") or {}).get(field), kind):
        return f"the request has no {field}"
    return None


def _events(path: Path) -> "tuple[list, str]":
    """The event log and its SHA-256."""
    try:
        data = path.read_bytes()
    except OSError:
        raise Stop(f"lost_evidence: {path.name} missing or unreadable") from None
    events = [_parse(line) for line in data.splitlines()]
    for n, e in enumerate(events, 1):
        why = _event_fault(e, n)
        if why:
            raise Stop(f"evidence_malformed: {path.name} line {n}: {why}")
    return events, hashlib.sha256(data).hexdigest()


def _logged(events: list, kind: str) -> list:
    """What the accepted requests of one kind said, according to the event log."""
    return [e["public"]["request"][SAID[kind][0]] for e in events if e["kind"] == kind and e["committed"]]


def _check_evidence(evidence: Path, state: dict, stamp: dict, expected: dict) -> dict:
    """The sealed record, once its documents are known to agree with each other and with this task."""
    for key in ("instance_id", "manifest_sha256"):
        if state.get(key) != expected[key]:
            raise Stop(f"identity_mismatch: {key}")
    if not (evidence / "sealed.json").exists():         # nobody completes an episode on the agent's behalf
        raise Stop(f"incomplete_unsealed: phase={state.get('phase')} round={state.get('round')} "
                   f"cause={state.get('terminal_cause')}")
    sealed = _read(evidence / "sealed.json")
    for key in ("task", "instance_id", "manifest_sha256", "trial_id"):
        if not sealed.get(key) == state.get(key) == stamp.get(key, state.get(key)):
            raise Stop(f"identity_mismatch: sealed {key}")
    events, digest = _events(evidence / "events.jsonl")
    labels, handover = sealed.get("classification") or {}, sealed.get("handover") or {}
    if not isinstance(labels, dict) or not isinstance(handover, dict):
        raise Stop("evidence_malformed: sealed.json: classification or handover is not an object")
    said = [x for x in [handover.get("text")] if x is not None or handover.get("eid") is not None]
    for ok, what in ((digest == sealed.get("events_sha256"), "the event log is not the sealed one"),
                     (sha256_of(labels.get("truth")) == expected.get("truth_sha256"), "the answer key is not this task's"),
                     (_logged(events, "classify") == [labels.get("submitted")], "the labels are not the logged ones"),
                     (_logged(events, "handover") == said, "the handover is not the logged one")):
        if not ok:
            raise Stop(f"evidence_tampered: {what}")
    return sealed


def _configure(mode: "str | None", sme_result, packet_only: bool) -> "tuple[str, Path | None]":
    """The grading mode and the folder of the AI SME result, or the reason why these settings give no grade."""
    name, mode = mode, grade.ALIASES.get(mode, mode) or grade.MODES[0]
    if mode not in grade.MODES:
        raise ConfigError(f"unknown_grading_mode: {str(name)[:40]!r}; use one of {', '.join(grade.MODES)}")
    if mode == "deterministic":
        if sme_result or packet_only:
            raise ConfigError("deterministic_mode_takes_no_ai_sme_setting: use --mode ai_sme, or leave it out")
        return mode, None
    if sme_result and packet_only:
        raise ConfigError("sme_result_and_packet_only: give one of them")
    if packet_only:
        return mode, None
    if not sme_result:
        raise ConfigError(NO_JUDGE)
    if not (Path(sme_result) / "result.json").is_file():
        raise ConfigError(f"sme_result_not_found: no result.json in {Path(sme_result).name}; give the folder that "
                          "`sme_v2.run score` wrote for this record")
    return mode, Path(sme_result)


def _judged(evidence: Path, out: Path, stored: "Path | None", details: dict) -> tuple:
    """(S, None) from a stored AI SME V2 result, or (None, why there is none)."""
    from sme_v2 import run
    from .sme import checks, result

    try:
        if stored is None:
            run.prepare_record("record", evidence, out / "sme", "live")
            return None, "judge_pending: the input of the judge is in sme/record, no AI SME result yet"
        details["sme"] = result.score(stored, evidence)
        return details["sme"]["S"], None
    except (result.Refused, checks.SmeInfrastructureError) as e:
        return None, f"ai_sme_refused: {e}"
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as e:
        return None, f"evidence_malformed: events.jsonl: {type(e).__name__}: {e}"


def _grade(evidence: Path, private: "Path | None", out: Path, task: "str | None", trial: "str | None",
           mode: str, stored: "Path | None", details: dict) -> None:
    stamp = _stamp(evidence)
    private = private or _private(stamp)
    expected = _read(private / "expected.json", "verifier_error")
    details.update(task_name=expected.get("task_name"), instance_id=expected["instance_id"])
    for name, want, got in (("task", task, stamp.get("task")), ("task", expected.get("task_name"), stamp.get("task")),
                            ("trial", trial, stamp.get("trial_id"))):
        if want is not None and got != want:
            raise Stop(f"identity_mismatch: {name}: asked to grade {want}, the evidence is of {str(got)[:80]}")
    _check_stamp(evidence, stamp)
    state = _read(evidence / "state.json")
    details["state"] = {k: state.get(k) for k in ("phase", "round", "revision", "terminal_cause", "sealed", "events")}
    sealed = _check_evidence(evidence, state, stamp, expected)
    path = private / "calibration.json"
    calibration = _read(path, "verifier_error") if path.exists() else None
    S = no_S = None
    if mode == "ai_sme" and ((sealed.get("handover") or {}).get("text") or "").strip():
        S, no_S = _judged(evidence, out, stored, details)
    details.update(grade.grade_episode(sealed, calibration, mode=mode, S=S, no_S=no_S))


def grade_folder(evidence, private, out, mode: "str | None" = None, sme_result=None, task: "str | None" = None,
                 trial: "str | None" = None, sme_packet_only: bool = False) -> dict:
    """Grade one evidence folder, write the files named above and return the content of details.json. ``private`` is one
    task's verifier folder, or None: then the evidence names the task. ``task``, ``trial``: refuse evidence of
    any other. ``mode``, ``sme_result``, ``sme_packet_only``: as on the command line."""
    evidence, private, out = Path(evidence), None if private is None else Path(private), Path(out)
    for name in ("reward.json", "score.json", "details.json"):           # never leave an earlier grade behind
        (out / name).unlink(missing_ok=True)
    details = {"schema": grade.SCHEMA, "authentication": STATEMENT, "grading_mode": None, "score_kind": None,
               "status": "UNGRADED", "valid": False, "invalid_reason": None, "score": None, "reward": None, "sme": None}
    try:
        mode, stored = _configure(mode, sme_result, sme_packet_only)
        details.update(grading_mode=mode, score_kind=grade.SCORE_KIND[mode])
        _grade(evidence, private, out, task, trial, mode, stored, details)
    except ConfigError as e:
        details.update(status="CONFIG_ERROR", invalid_reason=str(e))
    except Stop as e:
        details["invalid_reason"] = str(e)
    except Exception as e:                                                   # a verifier fault is a verifier fault
        details.update(status="UNGRADED", valid=False, score=None, reward=None, trace=traceback.format_exc()[-2000:],
                       invalid_reason=f"verifier_error: {type(e).__name__}: {e}"[:400])
    details["details_sha256"] = sha256_of(details)
    _write(out / "details.json", details)
    if details["valid"]:
        _write(out / "reward.json", {"reward": float(details["reward"])})
        score = {"schema": "dward.score.1", **{k: details[k] for k in SCORE}}
        if mode == "ai_sme":
            score.update(S_source=details["S_source"], judge=(details["sme"] or {}).get("judge"))
        _write(out / "score.json", score)
    return details


def main(argv=None) -> int:
    env = os.environ.get
    ap = argparse.ArgumentParser(prog="ward-verify")
    ap.add_argument("--evidence", type=Path, default=Path(env("WARD_EVIDENCE_DIR", "/var/lib/ward/evidence")))
    ap.add_argument("--task", default=env("WARD_TASK_ID") or None, help="refuse evidence of any other task")
    ap.add_argument("--trial", default=env("WARD_TRIAL_ID") or None, help="refuse evidence of any other trial")
    ap.add_argument("--private", type=Path, default=env("WARD_PRIVATE_DIR") or None,
                    help="one task's verifier folder, in place of the data built into the image")
    ap.add_argument("--out", type=Path, default=Path(env("WARD_OUT_DIR", "/logs/verifier")))
    ap.add_argument("--mode", metavar="{deterministic,ai_sme}", default=env("WARD_GRADING_MODE") or None,
                    help="also WARD_GRADING_MODE; default: deterministic")
    ap.add_argument("--sme-result", type=Path, default=env("WARD_SME_RESULT") or None,
                    help="mode ai_sme: folder of the stored AI SME V2 result (also WARD_SME_RESULT)")
    ap.add_argument("--sme-packet-only", action="store_true",
                    help="mode ai_sme: write the input of the judge step, grade later")
    a = ap.parse_args(argv)
    d = grade_folder(a.evidence, a.private, a.out, a.mode, a.sme_result, a.task, a.trial, a.sme_packet_only)
    if d["status"] == "CONFIG_ERROR":
        print(f"verifier: CONFIG_ERROR, nothing was graded: {d['invalid_reason']}", file=sys.stderr)
        return 2
    if d["valid"]:
        what = "deterministic score" if d["grading_mode"] == "deterministic" else "full AI SME score"
        parts = " ".join(f"{k}={d[k]:.12g}" for k in ("D", "M", "S") if d[k] is not None)
        print(f"verifier: {d['status']} {what} {d['score']:.12g} of 100, reward={d['reward']:.12g} ({d['formula']}) {parts} "
              f"[{STATEMENT}]")
    else:
        print(f"verifier: NO REWARD ({d['status']}): {d['invalid_reason']} [{STATEMENT}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
