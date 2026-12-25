from __future__ import annotations

import hashlib
import json

import numpy as np

from .init import InitialisedPatient, make_env

N_BLOCKS = 28


def canon_digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":"), default=float).encode()).hexdigest()


def threshold_policy(obs: dict) -> int:
    m = obs["last_block_summary"].get("mean")
    if m is None:
        return 0
    return 1 if m > 150 else 2 if m < 100 else 0


def run_episode(patient: InitialisedPatient, run_seed: int, policy=0, *, n_blocks: int = N_BLOCKS,
                patient_id: str = "sim", warmup_hours: float | None = None, record: bool = False,
                scenario: dict | None = None):
    kw = {} if warmup_hours is None else {"warmup_hours": warmup_hours}
    env = make_env(**kw)
    opts = {"t0q_patient": patient, "patient_id": patient_id}
    if scenario:
        opts["scenario"] = scenario
    obs, info = env.reset(run_seed, opts)
    rows = []
    for i in range(n_blocks):
        a = policy(obs) if callable(policy) else (policy[i] if isinstance(policy, (list, tuple)) and i < len(policy)
                                                  else 0 if isinstance(policy, (list, tuple)) else int(policy))
        pre = obs
        n_ev = len(env._events)
        obs, r, term, trunc, inf = env.step(a)
        if record:
            rows.append({"decision": i, "clock": pre["clock"], "observation": {
                "cgm_last": pre["cgm_last"], "last_block_summary": pre["last_block_summary"],
                "regimen": pre["regimen"], "trend": pre["trend_qualified"], "n_cgm": len(pre["cgm_block_series"])},
                "action": a, "action_status": inf["action_result"]["status"],
                "external_events": env._events[n_ev:], "executed": inf["execution_summary"],
                "reward": r, "reward_components": inf["reward_components"]["private"]})
        if term or trunc:
            break
    L = env.private_log()
    G = np.asarray(L["S"]["G"], float)
    out = {"env": env, "G": G, "cgm": L["O"]["cgm"], "basal_U": np.asarray(L["U"]["basal_U"], float),
           "bolus_U": np.asarray(L["U"]["bolus_U"], float), "cho": np.asarray(L["E"]["cho_g"], float),
           "reward_total": env.summary()["reward_total"], "terminated": env._terminated,
           "truncated": env._truncated, "traj_sha": env._trajectory_sha(), "info": info, "rows": rows}
    return out
