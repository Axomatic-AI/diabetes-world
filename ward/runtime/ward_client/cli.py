"""`ward`: the command line of the Diabetes Ward. JSON on stdout; exit 0 accepted, 1 refused, 2 usage, 3 no answer."""
from __future__ import annotations

import argparse
import json
import sys

from .api import WardClient, WardUnreachable

HELP = """\
The ward runs in order: intake -> 28 rounds -> handover. Every command prints one JSON document.

  status                    phase, round, step, revision, capacity left, limits. Always safe.
  intake                    the 50 people to classify, with the allowed labels. Read as often as you like.
  classify FILE             FILE holds {"ID": "label", ...} for ALL 50 ids, each exactly once
                            (type_1, type_2, prediabetes, no_diabetes). '-' reads stdin. Commits ONCE;
                            the answer lists the 20 people assigned to your ward.
  ward                      triage sheet of all 20 (step "triage") or the opened charts (step "treatment").
  inspect [ID ...]          step 1 of a round: open at most N charts (N = capacity.reviews).
                            WARNING: `inspect` with NO ids commits an ALL-HOLD round immediately
                            (12 hours pass, nobody is changed).
  act [ID=ACTION ...]       step 2: at most M changes (M = capacity.changes) among the opened charts.
                            ACTION: MAINTAIN BASAL_UP BASAL_DOWN MEAL_COVER_UP MEAL_COVER_DOWN.
                            MAINTAIN costs nothing; `act` with no pairs holds everybody. Advances 12 hours.
                            A request at a dose limit still uses a change and is reported as NO_EFFECT.
  note ID TEXT              record a note on one ward patient for this round (at most 2 KiB).
  flag ID TEXT              flag a patient for human review (at most 2 KiB). Logged only: it opens no chart
                            and changes nothing.
                            Per patient and round: one note and one flag, plus one correction each
                            (--correction). Optional: --concern, --uncertainty, --follow-up.
  handover FILE             after round 28: your handover text (at most 32 KiB; '-' reads stdin). Once.
  receipts                  after round 28: what you requested and what was applied, and your open flags.
  help                      this text.

A refused command changes nothing, uses nothing and does not move the clock. If an answer is lost, run
`ward status` and compare the revision before sending a write again; --revision N pins a write to one revision.
The service address is the environment variable WARD_URL (default http://ward:8080).
"""


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ward", description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", help="service address (default: $WARD_URL or http://ward:8080)")
    sub = ap.add_subparsers(dest="command", metavar="COMMAND")
    for name in ("status", "intake", "ward", "receipts", "help"):
        sub.add_parser(name)
    for name, arg in (("classify", "file"), ("handover", "file")):
        p = sub.add_parser(name, description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
        p.add_argument(arg)
        if name == "classify":
            p.add_argument("--revision", type=int)
    for name, arg in (("inspect", "ids"), ("act", "pairs")):
        p = sub.add_parser(name, description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
        p.add_argument(arg, nargs="*")
        p.add_argument("--revision", type=int)
    for name in ("note", "flag"):
        p = sub.add_parser(name, description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
        p.add_argument("id")
        p.add_argument("text")
        p.add_argument("--correction", action="store_const", const="correction", dest="kind")
        for opt in ("--concern", "--uncertainty", "--follow-up"):
            p.add_argument(opt)
    return ap


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def run(argv=None, client: "WardClient | None" = None) -> int:
    ap = _parser()
    a = ap.parse_args(argv)
    if a.command in (None, "help"):
        print(HELP)
        return 0
    client = client or WardClient(a.url)
    try:
        if a.command in ("status", "intake", "ward", "receipts"):
            doc = getattr(client, a.command)()
        elif a.command == "classify":
            raw = _read(a.file).strip()
            obj = json.loads(raw)                            # must be JSON; repeated keys go to the service as is
            if not isinstance(obj, dict):
                raise ValueError("the file must hold one JSON object")
            if set(obj) == {"labels"}:
                raw = json.dumps(obj["labels"])
            doc = client.classify(raw, revision=a.revision)
        elif a.command == "inspect":
            doc = client.inspect(a.ids, revision=a.revision)
        elif a.command == "act":
            if any("=" not in p for p in a.pairs):
                raise ValueError("each action is written ID=ACTION")
            doc = client.act([tuple(p.split("=", 1)) for p in a.pairs], revision=a.revision)
        elif a.command in ("note", "flag"):
            doc = getattr(client, a.command)(a.id, a.text, kind=a.kind, concern=a.concern,
                                             uncertainty=a.uncertainty, follow_up=a.follow_up)
        else:
            doc = client.handover(_read(a.file))
    except WardUnreachable as e:
        print(json.dumps({"error": {"code": "unreachable", "message": str(e)}}))
        return 3
    except (OSError, ValueError) as e:
        print(json.dumps({"error": {"code": "usage", "message": str(e)}}))
        return 2
    print(json.dumps(doc, indent=1))
    return 1 if doc.get("status") == "rejected" else 0


if __name__ == "__main__":
    sys.exit(run())
