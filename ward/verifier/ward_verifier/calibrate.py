"""Panel calibration from the three public controls (hold, greedy, blind) -> CalibrationReceipt (dward.calibration.1).

    python -m ward_verifier.calibrate --hold f --greedy f --blind f --out calibration.json
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path

import ward_common as C

from . import grade, scoring

CONTROLS = ("hold", "greedy", "blind")


def calibrate(sealed_by_control: dict, *, tol: float = scoring.FLOAT_TOL, replay: dict | None = None) -> dict:
    """Binding mistakes raise; a panel that fails a scientific gate is returned as CALIBRATION_BLOCKED.

    ``replay`` optionally holds a second run of some controls; its trajectories must equal the first ones. Without
    it the replay gate only checks that every control is a complete, budget-consistent course.
    """
    if set(sealed_by_control) != set(CONTROLS):
        raise ValueError(f"need exactly the controls {CONTROLS}")
    base = sealed_by_control["hold"]
    for name, s in sealed_by_control.items():
        for key in ("instance_id", "manifest_sha256", "capacities"):
            if s[key] != base[key]:
                raise ValueError(f"{name}: {key} differs from the hold control")
        if set(s["managed"]) != set(base["managed"]):
            raise ValueError(f"{name}: patient ids differ from the hold control")
        for k, p in s["managed"].items():
            if p["fingerprint"] != base["managed"][k]["fingerprint"]:
                raise ValueError(f"{name}: fingerprint of {k} differs")
    if any(a != C.HOLD for p in base["managed"].values() for a in p["actions"]) \
            or any(a != C.HOLD for h in base["history"] for a in h["changes"].values()):
        raise ValueError("the hold control made a change")

    replay_ok = True
    for name, s in sealed_by_control.items():
        try:
            if s["terminal_cause"] != "completed":
                raise grade.Invalid(f"terminal_cause:{s['terminal_cause']}")
            grade.check_history(s)
            grade.check_complete(s)
        except grade.Invalid as exc:
            raise ValueError(f"{name}: control course is not usable: {exc}") from None
    for name, again in (replay or {}).items():
        first = sealed_by_control[name]["managed"]
        replay_ok &= set(again["managed"]) == set(first) and all(
            again["managed"][k][f] == first[k][f] for k in first for f in ("G0", "G", "actions"))

    parity = all(s["managed"][k]["exogenous_digest"] == p["exogenous_digest"]
                 and abs(s["managed"][k]["G0"] - p["G0"]) <= tol
                 for s in sealed_by_control.values() for k, p in base["managed"].items())
    J = {name: scoring.panel_J(sealed_by_control[name]["managed"])[0] for name in CONTROLS}
    verdict = scoring.admit(J["hold"], J["greedy"], J["blind"], replay_ok, parity, tol=tol)
    return {"schema": C.SCHEMA["calibration"], "instance_id": base["instance_id"],
            "manifest_sha256": base["manifest_sha256"], "capacities": base["capacities"],
            "objective_id": scoring.CFG.objective_id, "tolerance": tol,
            "controls": {name: {"J": J[name], "sealed_sha256": C.sha256_of(sealed_by_control[name]),
                                "policy": sealed_by_control[name].get("policy")} for name in CONTROLS},
            "patients": {k: {"fingerprint": p["fingerprint"], "exogenous_digest": p["exogenous_digest"]}
                         for k, p in base["managed"].items()},
            "J_N": J["hold"], "J_O": J["greedy"], "J_blind": J["blind"], "gap": verdict["gap"],
            "blind_share": verdict["blind_share"], "near_tie": verdict["near_tie"], "exogenous_parity": parity,
            "admitted": verdict["admitted"], "status": verdict["status"], "reasons": verdict["reasons"],
            "build": {"python": platform.python_version(), "min_gap": scoring.MIN_PANEL_GAP,
                      "replay_checked": sorted(replay or {})}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Calibrate one panel from three sealed control episodes.")
    for name in CONTROLS:
        ap.add_argument(f"--{name}", required=True)
        ap.add_argument(f"--replay-{name}")
    ap.add_argument("--out", required=True)
    args = vars(ap.parse_args(argv))
    load = lambda path: json.loads(Path(path).read_text(encoding="utf-8"))
    receipt = calibrate({n: load(args[n]) for n in CONTROLS},
                        replay={n: load(args[f"replay_{n}"]) for n in CONTROLS if args[f"replay_{n}"]})
    Path(args["out"]).write_text(json.dumps(receipt, indent=1, sort_keys=True, allow_nan=False) + "\n",
                                 encoding="utf-8")
    print(receipt["status"], f"gap={receipt['gap']:.6f}", ",".join(receipt["reasons"]))
    return 0 if receipt["admitted"] else 2


if __name__ == "__main__":
    sys.exit(main())
