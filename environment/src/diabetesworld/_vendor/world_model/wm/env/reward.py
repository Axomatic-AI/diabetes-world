from __future__ import annotations

import numpy as np

REWARD_VERSION = "wm.reward.v1"
W_MAIN = {"TIR": 1.0, "TAR180": -1.0, "TBR70": -2.0, "TBR54": -1.0}
W_ALT = {"TIR": 1.0, "TAR180": -0.5, "TBR70": -3.0, "TBR54": -2.0}
LOW, HIGH, SEVERE, HIGH2 = 70.0, 180.0, 54.0, 250.0


def _frac_below(ga, gb, thr):
    d = gb - ga
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.clip((thr - ga) / d, 0.0, 1.0)
    return np.where(d > 0, s, np.where(d < 0, 1.0 - s, (ga < thr).astype(float)))


def _frac_above(ga, gb, thr):
    return _frac_below(-ga, -gb, -thr)


def private_components(g_path) -> dict:
    g = np.asarray(g_path, dtype=float)
    if g.ndim != 1 or g.size < 2 or not np.all(np.isfinite(g)):
        raise ValueError("g_path must be a finite 1-D array with >= 2 points")
    ga, gb = g[:-1], g[1:]
    tbr70 = float(np.mean(_frac_below(ga, gb, LOW)))
    tbr54 = float(np.mean(_frac_below(ga, gb, SEVERE)))
    tar180 = float(np.mean(_frac_above(ga, gb, HIGH)))
    tar250 = float(np.mean(_frac_above(ga, gb, HIGH2)))
    tir = 1.0 - tbr70 - tar180
    mean = float(np.mean((ga + gb) / 2.0))
    m2 = float(np.mean((ga * ga + ga * gb + gb * gb) / 3.0))
    sd = float(np.sqrt(max(m2 - mean * mean, 0.0)))
    return _pack(tir, tar180, tbr70, tbr54, tar250, mean, sd / mean if mean > 0 else float("nan"),
                 n_intervals=int(ga.size))


def _pack(tir, tar180, tbr70, tbr54, tar250, mean, cv, **extra) -> dict:
    vec = {"TIR": tir, "TAR180": tar180, "TBR70": tbr70, "TBR54": tbr54}
    return {"vector": vec,
            "reward": sum(W_MAIN[k] * vec[k] for k in vec),
            "reward_alt": sum(W_ALT[k] * vec[k] for k in vec),
            "metrics": {"mean": mean, "cv": cv, "TIR": tir, "TBR70": tbr70, "TBR54": tbr54,
                        "TAR180": tar180, "TAR250": tar250},
            **extra}


def observed_components(cgm, n_expected: int) -> dict:
    v = np.array([x for x in cgm if x is not None], dtype=float)
    n = int(v.size)
    out = {"n_obs": n, "sensor_coverage_frac": n / n_expected if n_expected else 0.0}
    if n == 0:
        out.update({k: None for k in ("mean", "cv", "TIR", "TBR70", "TBR54", "TAR180", "TAR250")})
        return out
    mean = float(v.mean())
    tbr70, tar180 = float(np.mean(v < LOW)), float(np.mean(v > HIGH))
    out.update({"mean": mean, "cv": float(v.std() / mean), "TIR": 1.0 - tbr70 - tar180,
                "TBR70": tbr70, "TBR54": float(np.mean(v < SEVERE)), "TAR180": tar180,
                "TAR250": float(np.mean(v > HIGH2))})
    return out


def reward_components(g_path, cgm, n_expected: int) -> dict:
    p = private_components(g_path)
    return {"version": REWARD_VERSION, "weights": dict(W_MAIN), "weights_alt": dict(W_ALT),
            "private": p, "observed_cgm": observed_components(cgm, n_expected),
            "note": "observed_cgm is reported separately and never summed with private"}
