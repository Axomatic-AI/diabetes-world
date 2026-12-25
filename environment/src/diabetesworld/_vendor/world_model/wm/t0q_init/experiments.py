from __future__ import annotations

import copy
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

from wm import paths
from . import audit
from .init import initialise_patient, make_env
from .sim import N_BLOCKS, canon_digest, run_episode, threshold_policy

RUN = Path(__file__).resolve().parents[3]
SEEDS = paths.REFERENCE_SEEDS
POOL = paths.REFERENCE_POOL
OUT = RUN / "private" / "t0q_init" / "results"
RUN_SEED = 11


def load_pool() -> list[dict]:
    out = []
    for p in sorted(SEEDS.glob("type_1_*.seed.json")):
        out.append({"name": p.stem.replace(".seed", ""), "seed": json.load(open(p, encoding="utf-8")),
                    "receipt": json.load(open(str(p).replace(".seed.", ".draw."), encoding="utf-8"))})
    if POOL.exists():
        for k, v in json.load(open(POOL, encoding="utf-8")).items():
            if v.get("outcome") == "ok":
                out.append({"name": f"type_1_{k}", "seed": v["seed"], "receipt": {"qualification": v["draw"]["qualification"]}})
    return out


def _stats(ep):
    G = ep["G"]
    return {"meanG": float(G.mean()), "sdG": float(G.std()), "tir": float(((G >= 70) & (G <= 180)).mean()),
            "tbr": float((G < 70).mean()), "tar": float((G > 180).mean()), "reward": ep["reward_total"],
            "insulin_U_day": float((ep["basal_U"].sum() + ep["bolus_U"].sum()) / (len(G) * 5 / 1440.0))}


def consumption_proof(pool) -> dict:
    from wm.t0_adapter import t0q
    res = {"t0q_release": t0q.RELEASE_ID, "t0v1_pin_digest": t0q.verify_pin(),
           "manifest": t0q.verify_package_manifest() if hasattr(t0q, "verify_package_manifest") else None}
    base = pool[0]
    p0 = initialise_patient(base["seed"], base["receipt"])
    res["seed_to_world"] = {"case": p0.case_id, "world_seed": dict(p0.world_seed)}
    fails = {}
    for label, kw in {"no_envelope_no_receipt": dict(seed=base["seed"]),
                      "both": dict(seed=base["seed"], draw_receipt=base["receipt"], envelope={})}.items():
        try:
            initialise_patient(**kw)
            fails[label] = "ACCEPTED"
        except Exception as e:
            fails[label] = type(e).__name__
    s_bad = copy.deepcopy(base["seed"]); s_bad["R0"]["tdd_u"]["value"] *= 1.2
    try:
        initialise_patient(s_bad, base["receipt"]); fails["tampered_seed_without_reseal"] = "ACCEPTED"
    except Exception as e:
        fails["tampered_seed_without_reseal"] = type(e).__name__
    bad_status = copy.deepcopy(base["receipt"]); bad_status["qualification"]["status"] = "QUARANTINED"
    try:
        initialise_patient(base["seed"], bad_status); fails["ineligible_status"] = "ACCEPTED"
    except Exception as e:
        fails["ineligible_status"] = type(e).__name__
    res["loud_failures"] = fails
    return res


def alternative_paths() -> dict:
    from wm.env.env import T1DWorldEnv
    pool = load_pool(); b = pool[0]
    p = initialise_patient(b["seed"], b["receipt"])
    ws = dict(p.world_seed)
    from wm.t0_adapter import t0q
    binding = t0q.bind_t0q(t0q.T0QSeed.from_draw_receipt(b["seed"], b["receipt"]))
    cases = {
        "no patient": None,
        "raw world_seed dict": {"world_seed": {"theta": dict(ws["theta"]), "basal_U_h": ws["basal_U_h"], "icr_g_per_U": ws["icr_g_per_U"]}},
        "empty world_seed {}": {"world_seed": {}},
        "T0Binding as world_seed": {"world_seed": binding},
        "misspelt theta key": {"world_seed": {"theta": {"BWW": 99.0}, "basal_U_h": 1.0}},
        "unknown top-level key": {"world_seed": {"theta": dict(ws["theta"]), "basal_U_h": 1.0, "icr_g_per_U": 10.0, "age": 30}},
        "typo'd option name": {"worldseed": ws},
        "canonical patient under wrong key": {"t0q_patient": ws},
        "canonical patient": {"t0q_patient": p},
    }
    out = {}
    for name, opts in cases.items():
        row = {}
        for envname, E in (("T1DWorldEnv(raw)", T1DWorldEnv), ("T0QEnv", None)):
            e = E() if E else make_env()
            try:
                if envname == "T0QEnv" or (opts is not None and "t0q_patient" not in opts):
                    obs, info = e.reset(RUN_SEED, opts)
                else:
                    raise KeyError("n/a")
                th = e._patient.theta
                row[envname] = {"outcome": "BUILT", "BW": round(th["BW"], 4), "basal_U_h": round(e._patient.base_basal_U_h, 4),
                                "unsupported_reason": list(info.get("unsupported_reason", []))[:2]}
            except KeyError:
                row[envname] = {"outcome": "n/a"}
            except Exception as ex:
                row[envname] = {"outcome": "REFUSED", "error": type(ex).__name__}
        out[name] = row
    return out


def diversity(pool, theta_seeds=(0,), run_seeds=(11,), policy=0) -> dict:
    rows, G = [], []
    for it in pool:
        for ts in theta_seeds:
            p = initialise_patient(it["seed"], it["receipt"], theta_seed=ts)
            ep = run_episode(p, run_seeds[0], policy)
            st = _stats(ep)
            st.update(name=it["name"], theta_seed=ts, traj_sha=ep["traj_sha"],
                      BW=ep["env"]._patient.theta["BW"], basal_U_h=ep["env"]._patient.base_basal_U_h,
                      icr=ep["env"]._patient.base_icr_g_per_U, Gb=ep["env"]._patient.theta["Gb"], SI=ep["env"]._patient.theta["SI"],
                      tdd=it["seed"]["R0"]["tdd_u"]["value"], wt=it["seed"]["C"]["weight_kg"]["value"],
                      h0mean=it["seed"]["H0"]["cgm_mean_mg_dl"]["value"], terminated=ep["terminated"], truncated=ep["truncated"])
            rows.append(st); G.append(ep["G"])
    G = np.array(G)
    res = {"n_patients": len(rows), "policy": str(policy), "run_seed": run_seeds[0], "patient_id": "sim"}
    res["rows"] = rows
    res["collapse"] = collapse_metrics(G, [r["traj_sha"] for r in rows])
    rel = lambda a, b: float(np.max(np.abs(np.array(a) - np.array(b)) / np.abs(b)))
    res["baseline_preservation"] = {
        "BW_vs_seed_weight_max_rel_err": rel([r["BW"] for r in rows], [r["wt"] for r in rows]),
        "basal_vs_0.5*TDD/24_max_rel_err": rel([r["basal_U_h"] for r in rows], [0.5 * r["tdd"] / 24 for r in rows]),
        "icr_vs_500/TDD_max_rel_err": rel([r["icr"] for r in rows], [500 / r["tdd"] for r in rows]),
        "H0mean_vs_simulated_meanG": {
            "pearson": float(np.corrcoef([r["h0mean"] for r in rows], [r["meanG"] for r in rows])[0, 1]),
            "mean_abs_diff_mg_dl": float(np.mean([abs(r["h0mean"] - r["meanG"]) for r in rows])),
            "mean_signed_diff_sim_minus_h0": float(np.mean([r["meanG"] - r["h0mean"] for r in rows])),
            "note": "H0 mean is only a 50%-shrunk Gb prior centre; a residual is expected (adapter.py)"}}
    sd = lambda k: float(np.std([r[k] for r in rows], ddof=1))
    res["between_patient"] = {k: {"mean": float(np.mean([r[k] for r in rows])), "sd": sd(k)} for k in ("meanG", "tir", "tbr", "tar", "insulin_U_day", "reward")}
    return res


def collapse_metrics(G: np.ndarray, digests: list[str]) -> dict:
    n = len(G)
    d = np.sqrt(((G[:, None, :] - G[None, :, :]) ** 2).mean(-1))
    iu = np.triu_indices(n, 1)
    pr = d[iu]
    Gc = G - G.mean(0)
    lam = np.linalg.svd(Gc, compute_uv=False) ** 2
    part = float(lam.sum() ** 2 / (lam ** 2).sum()) if lam.sum() > 1e-12 else 1.0
    return {"n": n, "distinct_fraction": len(set(digests)) / n,
            "pair_rms_min": float(pr.min()), "pair_rms_median": float(np.median(pr)), "pair_rms_mean": float(pr.mean()),
            "pair_rms_p05": float(np.quantile(pr, .05)), "pair_rms_max": float(pr.max()),
            "collapse_index_eps1": float((pr < 1.0).mean()), "collapse_index_eps2.5": float((pr < 2.5).mean()),
            "participation_ratio": part, "participation_ratio_over_n": part / n,
            "mean_cross_patient_sd_mg_dl": float(G.std(0).mean())}


def n1_control(pool, n=12) -> dict:
    from wm.env.env import T1DWorldEnv
    G, dig = [], []
    for it in pool[:n]:
        e = T1DWorldEnv(); e.reset(RUN_SEED)
        for _ in range(N_BLOCKS): e.step(0)
        G.append(np.asarray(e.private_log()["S"]["G"], float)); dig.append(e._trajectory_sha())
    c = collapse_metrics(np.array(G), dig)
    G2, d2 = [], []
    for it in pool[:n]:
        ep = run_episode(initialise_patient(it["seed"], it["receipt"]), RUN_SEED, 0)
        G2.append(ep["G"]); d2.append(ep["traj_sha"])
    return {"n1_seed_ignored": c, "canonical_path": collapse_metrics(np.array(G2), d2), "n": n}


def noise_floor_and_partition(pool, n_patients=12, run_seeds=range(8), theta_seeds=range(6)) -> dict:
    A = np.zeros((n_patients, len(run_seeds)))
    B = np.zeros((n_patients, len(theta_seeds)))
    for i, it in enumerate(pool[:n_patients]):
        p0 = initialise_patient(it["seed"], it["receipt"], theta_seed=0)
        for j, rs in enumerate(run_seeds): A[i, j] = run_episode(p0, rs, 0)["G"].mean()
        for j, ts in enumerate(theta_seeds):
            B[i, j] = run_episode(initialise_patient(it["seed"], it["receipt"], theta_seed=ts), RUN_SEED, 0)["G"].mean()
    v_between_seeds = float(np.var(A.mean(1), ddof=1))
    v_dist = float(np.mean(np.var(A, axis=1, ddof=1)))
    v_theta = float(np.mean(np.var(B, axis=1, ddof=1)))
    return {"n_patients": n_patients, "var_meanG_between_T0Q_seeds": v_between_seeds,
            "var_meanG_within_seed_across_disturbances": v_dist, "var_meanG_within_seed_across_theta_draws": v_theta,
            "signal_to_noise_seed_vs_disturbance": v_between_seeds / v_dist,
            "sd_disturbance_mg_dl": math.sqrt(v_dist), "sd_theta_mg_dl": math.sqrt(v_theta), "sd_between_seeds_mg_dl": math.sqrt(v_between_seeds)}


def warmup_convergence(pool, ws=(6, 12, 24, 48, 72, 120), n=8) -> dict:
    out = []
    for it in pool[:n]:
        p = initialise_patient(it["seed"], it["receipt"])
        ref = None; rows = {}
        for w in sorted(ws, reverse=True):
            e = make_env(warmup_hours=float(w)); e.reset(RUN_SEED, {"t0q_patient": p})
            g0 = float(e._state.G); st = e._state
            for _ in range(4): e.step(0)
            m = float(np.mean(e._log["G"]))
            rows[w] = {"G0": g0, "Ip": float(st.Ip), "mean_first2d": m}
        ref = rows[max(ws)]
        out.append({"name": it["name"], "dG0_vs_longest": {w: abs(rows[w]["G0"] - ref["G0"]) for w in ws},
                    "dmean2d_vs_longest": {w: abs(rows[w]["mean_first2d"] - ref["mean_first2d"]) for w in ws}})
    summ = {w: {"max_dG0": max(o["dG0_vs_longest"][w] for o in out), "max_dmean2d": max(o["dmean2d_vs_longest"][w] for o in out)} for w in ws}
    default_w = 24
    conv = next((w for w in sorted(ws) if summ[w]["max_dG0"] < 1.0 and summ[w]["max_dmean2d"] < 1.0), None)
    return {"n_patients": n, "per_warmup_hours_vs_longest": summ, "first_warmup_hours_within_1mgdl": conv,
            "env_default_warmup_h": default_w, "reference_hours": max(ws)}


def sensitivity(pool, n=6) -> dict:
    res = {}
    for field, grp in (("weight_kg", "C"), ("tdd_u", "R0"), ("cgm_mean_mg_dl", "H0")):
        d = []
        for it in pool[:n]:
            b = run_episode(initialise_patient(it["seed"], it["receipt"]), RUN_SEED, 0)["G"].mean()
            ps = audit.perturb(it["seed"], grp, field)
            try:
                q = run_episode(initialise_patient(ps, it["receipt"]), RUN_SEED, 0)["G"].mean()
                d.append(float(q - b))
            except Exception as e:
                d.append(None)
        ok = [x for x in d if x is not None]
        res[f"{grp}.{field} +15%"] = {"delta_meanG_mg_dl": d, "mean": float(np.mean(ok)) if ok else None, "n_refused": len(d) - len(ok)}
    return res


def action_chain(pool, k=14, n=12) -> dict:
    from wm.env.profiles import BASAL_MULTIPLIERS, ICR_MULTIPLIERS
    from wm.env.reward import reward_components
    names = ["MAINTAIN", "BASAL_UP", "BASAL_DOWN", "MEAL_COVER_UP", "MEAL_COVER_DOWN"]
    rows, order_ok, checks = [], 0, {"regimen_ok": 0, "basal_delivery_ok": 0, "sign_ok": 0, "reward_recompute_ok": 0, "exo_identical": 0, "total": 0}
    for it in pool[:n]:
        p = initialise_patient(it["seed"], it["receipt"])
        e = make_env(); e.reset(RUN_SEED, {"t0q_patient": p})
        for _ in range(k): e.step(0)
        base_basal = e._patient.base_basal_U_h; base_icr = e._patient.base_icr_g_per_U
        res = {}; exo = []
        for a in range(5):
            f = e.fork(); n0 = len(f._log["G"])
            infos = []
            for i in range(N_BLOCKS - k):
                _, r, *_rest, inf = f.step(a if i == 0 else 0)
                infos.append((r, inf))
            L = f._log
            res[a] = {"meanG": float(np.mean(L["G"][n0:])), "reward": float(sum(r for r, _ in infos)),
                      "basal_U": float(sum(L["basal_U"][n0:])), "bolus_U": float(sum(L["bolus_U"][n0:])),
                      "regimen": infos[0][1]["execution_summary"]["basal_U_h"], "icr": infos[0][1]["execution_summary"]["icr_g_per_U"],
                      "first": infos[0][1]["action_result"]["status"]}
            exo.append((L["cho_g"][n0:], L["announced_g"][n0:]))
            s0 = f._blocks[k]
            gp = [e._log["G"][-1] if False else None]
        checks["total"] += 1
        checks["exo_identical"] += all(x == exo[0] for x in exo)
        bm, im = BASAL_MULTIPLIERS, ICR_MULTIPLIERS
        exp_basal = {0: bm[2], 1: bm[3], 2: bm[1]}
        ok_reg = (abs(res[1]["regimen"] - base_basal * bm[3]) < 1e-12 and abs(res[2]["regimen"] - base_basal * bm[1]) < 1e-12
                  and abs(res[0]["regimen"] - base_basal) < 1e-12 and abs(res[3]["icr"] - base_icr * im[3]) < 1e-12
                  and abs(res[4]["icr"] - base_icr * im[1]) < 1e-12)
        checks["regimen_ok"] += bool(ok_reg)
        hours = (N_BLOCKS - k) * 12
        d_basal = res[1]["basal_U"] - res[0]["basal_U"]
        checks["basal_delivery_ok"] += abs(d_basal - base_basal * 0.15 * hours) < 1e-6 * max(1, abs(d_basal)) + 0.05
        checks["sign_ok"] += (res[1]["meanG"] < res[0]["meanG"] < res[2]["meanG"]) and (res[3]["meanG"] < res[0]["meanG"] < res[4]["meanG"]) \
            and res[3]["bolus_U"] > res[0]["bolus_U"] > res[4]["bolus_U"]
        order = sorted(range(5), key=lambda a: res[a]["meanG"])
        rows.append({"name": it["name"], "base_basal_U_h": base_basal, "basal_delta_U_up_vs_maintain": d_basal,
                     "expected_basal_delta_U": base_basal * 0.15 * hours,
                     "meanG": {names[a]: res[a]["meanG"] for a in range(5)}, "order": [names[a] for a in order],
                     "reward_diff_up_minus_maintain": res[1]["reward"] - res[0]["reward"],
                     "meanG_diff_up_minus_maintain": res[1]["meanG"] - res[0]["meanG"]})
        order_ok += order[0] == 1 and order[-1] in (2, 4) and order.index(3) < order.index(0) < order.index(4)
    e = make_env(); pp = initialise_patient(pool[0]["seed"], pool[0]["receipt"]); e.reset(RUN_SEED, {"t0q_patient": pp})
    for _ in range(3): e.step(1)
    L = e._log; n0 = len(L["G"]) - 144
    comps = reward_components([L["G"][n0 - 1]] + L["G"][n0:], L["cgm"][n0:], 144)
    checks["reward_recompute_ok"] = bool(abs(comps["private"]["reward"] - e._blocks[-1]["reward"]) < 1e-12)
    return {"protocol": f"constant-MAINTAIN to decision {k}, fork x5, one action at decision {k} then MAINTAIN, mean true G over decisions {k}..{N_BLOCKS-1}",
            "patients": len(rows), "checks": checks, "ordering_BASAL_UP_lowest_and_MEALUP<MAINT<MEALDOWN": f"{order_ok}/{len(rows)}",
            "mean_of_means": {nm: float(np.mean([r["meanG"][nm] for r in rows])) for nm in names},
            "rows": rows}


def phase_a_reference() -> dict:
    from wm.env.env import T1DWorldEnv
    e = T1DWorldEnv(); e.reset(seed=42)
    for _ in range(14): e.step(0)
    out = {}
    for a, nm in enumerate(["MAINTAIN", "BASAL_UP", "BASAL_DOWN", "MEAL_COVER_UP", "MEAL_COVER_DOWN"]):
        f = e.fork(); n0 = len(f._log["G"])
        for i in range(14): f.step(a if i == 0 else 0)
        out[nm] = round(float(np.mean(f._log["G"][n0:])), 2)
    return {"protocol": "default patient, run_seed 42, MAINTAIN x14, fork, action at decision 14 then MAINTAIN", "meanG": out,
            "phaseA_reference": {"BASAL_UP": 123.93, "MEAL_COVER_UP": 128.52, "MAINTAIN": 129.36, "MEAL_COVER_DOWN": 129.92, "BASAL_DOWN": 135.33},
            "order": sorted(out, key=out.get)}


def episode_14d(pool, name="type_1_109", theta_seed=0, run_seed=RUN_SEED) -> dict:
    it = next(x for x in pool if x["name"] == name)
    p = initialise_patient(it["seed"], it["receipt"], theta_seed=theta_seed)
    ep = run_episode(p, run_seed, threshold_policy, record=True)
    rows = ep["rows"]
    digest = canon_digest({"init": p.init_digest, "rows": rows})
    return {"case_id": p.case_id, "t0q_seed_file": name, "theta_seed": theta_seed, "run_seed": run_seed,
            "init_digest": p.init_digest, "episode_digest": digest, "traj_sha256": ep["traj_sha"],
            "n_decisions": len(rows), "intervals": len(ep["G"]), "days": len(ep["G"]) * 5 / 1440, "terminated": ep["terminated"],
            "truncated": ep["truncated"], "reward_total": ep["reward_total"], "n_meal_events": sum(sum(e["type"] == "meal" for e in r["external_events"]) for r in rows),
            "n_activity_events": sum(sum(e["type"] == "activity" for e in r["external_events"]) for r in rows),
            "actions": [r["action"] for r in rows], "treatment_effect_evidence": False, "decisions": rows}


def episode_in_subprocess(name, theta_seed, run_seed) -> str:
    code = ("import sys,json;sys.path.insert(0,r'%s');from wm.t0q_init import experiments as x;"
            "print(x.episode_14d(x.load_pool(),%r,%d,%d)['episode_digest'])" % (str(paths.WM.parent), name, theta_seed, run_seed))
    return subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]


def coverage(pool) -> dict:
    from wm.t0_adapter.adapter import SeedUnsupported
    base = pool[0]
    cells = []
    for wt in (25, 35, 45, 60, 76, 95, 120, 150):
        for tpk in (0.15, 0.3, 0.5, 0.65, 0.9, 1.2, 1.6, 2.2):
            s = copy.deepcopy(base["seed"])
            s["C"]["weight_kg"]["value"] = float(wt); s["R0"]["tdd_u"]["value"] = float(wt * tpk)
            s["R0"]["tdd_u_per_kg"]["value"] = float(tpk)
            s = audit.reseal(s)
            c = {"weight_kg": wt, "tdd_u_per_kg": tpk, "tdd_u": wt * tpk}
            try:
                p = initialise_patient(s, base["receipt"])
            except SeedUnsupported as e:
                c.update(status="refused_at_bind", reason=str(e)[:120]); cells.append(c); continue
            except Exception as e:
                c.update(status=f"error:{type(e).__name__}", reason=str(e)[:120]); cells.append(c); continue
            try:
                ep = run_episode(p, RUN_SEED, 0, n_blocks=8)
            except Exception as e:
                c.update(status=f"env_error:{type(e).__name__}", reason=str(e)[:120]); cells.append(c); continue
            st = _stats(ep); th = ep["env"]._patient
            c.update(status="truncated" if ep["truncated"] else "ok", SI_capped="admissibility_cap" in th.provenance.get("SI", ""),
                     SI=th.theta["SI"], meanG=st["meanG"], tir=st["tir"], tbr=st["tbr"], tar=st["tar"], reward=st["reward"])
            c["plausible"] = c["status"] == "ok" and 70 <= st["meanG"] <= 250 and st["tbr"] < 0.15 and st["tar"] < 0.6
            cells.append(c)
    pts = [(it["seed"]["C"]["weight_kg"]["value"], it["seed"]["R0"]["tdd_u_per_kg"]["value"]) for it in pool]
    gen = {"n": len(pts), "weight_kg_range": [min(p[0] for p in pts), max(p[0] for p in pts)],
           "tdd_u_per_kg_range": [min(p[1] for p in pts), max(p[1] for p in pts)],
           "ages": [it["seed"]["C"]["age_years"]["value"] for it in pool],
           "sex": {s: sum(it["seed"]["C"]["sex"]["value"] == s for it in pool) for s in ("female", "male")},
           "modality": {m: sum(it["seed"]["R0"]["delivery_modality"]["value"] == m for it in pool) for m in {it["seed"]["R0"]["delivery_modality"]["value"] for it in pool}}}
    sweep = []
    for h in (60, 90, 120, 150, 200, 250, 300):
        s = copy.deepcopy(base["seed"]); s["H0"]["cgm_mean_mg_dl"]["value"] = float(h); s = audit.reseal(s)
        p = initialise_patient(s, base["receipt"]); ep = run_episode(p, RUN_SEED, 0, n_blocks=8); st = _stats(ep)
        sweep.append({"h0_mean": h, "Gb_used": ep["env"]._patient.theta["Gb"], "sim_meanG": st["meanG"], "tbr": st["tbr"], "tar": st["tar"]})
    structural = {}
    for label, mut in {"modality_mdi": lambda s: s["R0"]["delivery_modality"].__setitem__("value", "mdi"),
                       "modality_none": lambda s: s["R0"]["delivery_modality"].__setitem__("value", "none")}.items():
        s = copy.deepcopy(base["seed"]); mut(s); s = audit.reseal(s)
        try:
            initialise_patient(s, base["receipt"]); structural[label] = "ACCEPTED"
        except Exception as e:
            structural[label] = f"refused:{type(e).__name__}"
    return {"grid": cells, "generator_support": gen, "h0_sweep": sweep, "structural": structural}


def main(which: list[str]):
    OUT.mkdir(parents=True, exist_ok=True)
    pool = load_pool()
    fns = {"consumption": lambda: consumption_proof(pool), "paths": alternative_paths,
           "diversity": lambda: diversity(pool), "n1": lambda: n1_control(pool), "noise": lambda: noise_floor_and_partition(pool),
           "warmup": lambda: warmup_convergence(pool), "sens": lambda: sensitivity(pool), "audit": lambda: audit.attribute_table(pool),
           "chain": lambda: action_chain(pool), "phaseA": phase_a_reference, "episode": lambda: episode_14d(pool),
           "coverage": lambda: coverage(pool), "phenotype": lambda: phenotype_gap(pool)}
    for k in (which or fns):
        r = fns[k](); (OUT / f"{k}.json").write_text(json.dumps(r, indent=1, default=float), encoding="utf-8"); print("wrote", k, flush=True)


def phenotype_gap(pool) -> dict:
    div = json.load(open(OUT / "diversity.json"))["rows"] if (OUT / "diversity.json").exists() else diversity(pool)["rows"]
    h = lambda it, k: it["seed"]["H0"][k]["value"]
    X = {k: np.array([h(it, k) for it in pool]) for k in ("cgm_mean_mg_dl", "cgm_cv", "cgm_tir_70_180", "cgm_tbr_70", "cgm_tar_180")}
    sim = {"meanG": np.array([r["meanG"] for r in div]), "cv": np.array([r["sdG"] / r["meanG"] for r in div]),
           "tir": np.array([r["tir"] for r in div]), "tbr": np.array([r["tbr"] for r in div]), "tar": np.array([r["tar"] for r in div])}
    pair = {"cgm_mean_mg_dl": "meanG", "cgm_cv": "cv", "cgm_tir_70_180": "tir", "cgm_tbr_70": "tbr", "cgm_tar_180": "tar"}
    q = lambda a: [float(np.quantile(a, x)) for x in (0, .05, .5, .95, 1)]
    out = {k: {"seed_H0_quantiles_0_5_50_95_100": q(X[k]), "simulated_quantiles": q(sim[pair[k]]),
               "pearson": float(np.corrcoef(X[k], sim[pair[k]])[0, 1]) if sim[pair[k]].std() > 0 else None}
           for k in X}
    resc, capped = 0, 0
    for it in pool:
        p = initialise_patient(it["seed"], it["receipt"])
        resc += "admissibility_rescale" in p.binding.provenance["SI"]
    out["n_patients"] = len(pool); out["SI_centre_rescaled_by_adapter"] = resc
    out["tbr_nonzero_patients_simulated"] = int((sim["tbr"] > 0).sum()); out["tbr_nonzero_patients_in_H0"] = int((X["cgm_tbr_70"] > 0).sum())
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
