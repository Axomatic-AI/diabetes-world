from __future__ import annotations

import numpy as np

FORBIDDEN_KEY_SUBSTRINGS = ("seed", "scenario", "difficulty", "hidden", "latent", "reward", "true_class",
                            "theta", "fingerprint", "case_id", "digest", "rng", "query", "checkpoint",
                            "truth", "stamp", "recipe", "step_tuple")


def find_forbidden_keys(obj, path: str = "") -> list[str]:
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}/{k}"
            if any(s in str(k).lower() for s in FORBIDDEN_KEY_SUBSTRINGS):
                hits.append(p)
            hits.extend(find_forbidden_keys(v, p))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            hits.extend(find_forbidden_keys(v, f"{path}[{i}]"))
    return hits


def glucose_summary(G) -> dict:
    G = np.asarray(G, dtype=float)
    if G.size == 0:
        return {"n": 0}
    return {"n": int(G.size), "mean_mg_dl": float(G.mean()), "sd_mg_dl": float(G.std()),
            "tir_70_180": float(((G >= 70) & (G <= 180)).mean()), "tbr_lt70": float((G < 70).mean()),
            "tbr_lt54": float((G < 54).mean()), "tar_gt180": float((G > 180).mean()),
            "tar_gt250": float((G > 250).mean()), "max_mg_dl": float(G.max()), "min_mg_dl": float(G.min())}


def render_report(rep: dict) -> str:
    lines = [f"Task: {rep.get('task')}", f"Diagnosis: {rep.get('diagnosis_status')}"]
    for k, f in sorted((rep.get("baseline") or {}).items()):
        lines.append(f"  {k}: {f.get('value')} {f.get('unit') or ''}".rstrip())
    cur = rep.get("current") or {}
    if cur:
        lines.append(f"Current CGM: {cur.get('cgm_last')} mg/dL; regimen {cur.get('regimen')}")
    lines.append(f"Decisions: {rep.get('decisions_total')} (every {rep.get('decision_interval_hours')} h)")
    return "\n".join(lines)


def render_result(result: dict) -> str:
    s = result.get("observed_summary", {})
    return (f"decisions={result.get('n_decisions')} terminal={result.get('terminal_reason')} "
            f"cgm_mean={s.get('mean_mg_dl', float('nan')):.1f} TIR={s.get('tir_70_180', float('nan')):.3f} "
            f"TBR70={s.get('tbr_lt70', float('nan')):.3f} sha={str(result.get('trajectory_sha'))[:16]}")
