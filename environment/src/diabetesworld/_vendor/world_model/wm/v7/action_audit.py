from __future__ import annotations

from wm.env.profiles import (BASAL_MULTIPLIERS, ICR_MULTIPLIERS, N_LEVELS, Action, _DELTAS)

RECORD_FIELDS = ("requested_action", "previous_setting", "proposed_setting", "applied_setting",
                 "effective_change", "boundary_reached", "no_op", "reason")
_AXES = {"basal": 0, "meal_cover": 1}


def n_levels_of(env) -> tuple[int, int]:
    d = getattr(env, "_dose", None)
    if d is not None and hasattr(d, "n_basal"):
        return int(d.n_basal), int(d.n_meal)
    return N_LEVELS, N_LEVELS


def setting_of(regimen: dict) -> dict:
    return {"basal_level": int(regimen["basal_level"]), "meal_cover_level": int(regimen["meal_cover_level"]),
            "basal_U_h": float(regimen["basal_U_h"]), "icr_g_per_U": float(regimen["icr_g_per_U"])}


def _effect_of(a: Action, basal: int, meal: int, nb: int, nm: int) -> tuple[bool, str]:
    db, dm = _DELTAS[a]
    if a == Action.MAINTAIN:
        return False, "valid: keeps the current setting (no change by design)"
    nbl, nml = basal + db, meal + dm
    if 0 <= nbl < nb and 0 <= nml < nm:
        return True, "would move one neighbouring level"
    axis = "basal" if db else "meal-cover"
    end = "highest" if (db > 0 or dm > 0) else "lowest"
    return False, f"no effect: {axis} already at the {end} level"


def action_record(a: Action, prev: dict, new: dict, result: dict, nlev: tuple[int, int]) -> dict:
    db, dm = _DELTAS[a]
    nb, nm = nlev
    pb, pm = prev["basal_level"], prev["meal_cover_level"]
    prop = {"basal_level": pb + db, "meal_cover_level": pm + dm}
    in_cat = 0 <= prop["basal_level"] < nb and 0 <= prop["meal_cover_level"] < nm
    prop["within_catalogue"] = bool(in_cat)
    ap = setting_of(new)
    pv = setting_of(prev)
    chg = {"basal_levels": ap["basal_level"] - pv["basal_level"], "meal_cover_levels": ap["meal_cover_level"] - pv["meal_cover_level"],
           "basal_U_h": ap["basal_U_h"] - pv["basal_U_h"], "icr_g_per_U": ap["icr_g_per_U"] - pv["icr_g_per_U"]}
    no_op = chg["basal_levels"] == 0 and chg["meal_cover_levels"] == 0
    clipped = (not in_cat) and a != Action.MAINTAIN
    if a == Action.MAINTAIN:
        reason = "maintain_requested: setting unchanged by design"
    elif clipped:
        reason = "clipped_at_limit: " + str(result.get("reason") or "request left the catalogue; setting unchanged")
    else:
        reason = "applied: moved one neighbouring level"
    if db:
        edge = ap["basal_level"] in (0, nb - 1)
    elif dm:
        edge = ap["meal_cover_level"] in (0, nm - 1)
    else:
        edge = False
    return {"requested_action": a.name, "previous_setting": pv, "proposed_setting": prop, "applied_setting": ap,
            "effective_change": chg, "boundary_reached": bool(clipped or edge), "no_op": bool(no_op), "reason": reason}


def available_actions(regimen: dict, nlev: tuple[int, int]) -> dict:
    b, m = int(regimen["basal_level"]), int(regimen["meal_cover_level"])
    out = {}
    for a in Action:
        eff, why = _effect_of(a, b, m, *nlev)
        out[a.name] = {"valid": True, "effective": bool(eff), "reason": why}
    return out


def treatment_history(start: dict, regimen: dict, n_effective: int, n_clipped: int) -> dict:
    return {"start_basal_level": int(start["basal_level"]), "start_meal_cover_level": int(start["meal_cover_level"]),
            "basal_levels_from_start": int(regimen["basal_level"]) - int(start["basal_level"]),
            "meal_cover_levels_from_start": int(regimen["meal_cover_level"]) - int(start["meal_cover_level"]),
            "effective_changes_so_far": int(n_effective), "clipped_requests_so_far": int(n_clipped)}
