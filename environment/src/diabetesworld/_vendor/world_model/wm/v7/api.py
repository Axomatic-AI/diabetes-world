from __future__ import annotations

import copy
import json
from dataclasses import dataclass

from wm.env.profiles import Action
from wm.v7 import V7_API_VERSION
from wm.v7 import action_audit as AA
from wm.v7 import builder as B
from wm.v7.builder import CaseError
from wm.v7.report import find_forbidden_keys, glucose_summary

N_DECISIONS = 28
def _refusals():
    from wm.v7.query import QueryError
    from wm.v7.scenarios import ScenarioError
    from wm.v7.source import SourceError
    return (CaseError, QueryError, SourceError, ScenarioError)


REFUSALS = _refusals()
RESAMPLE_CAP = 25
TASKS = ("diagnosis_then_management", "management_only")
SUPPORTED_PROFILES = ("REALISTIC", "CHALLENGE")
RESERVED_PROFILES = ("TRAINING", "STRESS_TEST", "CUSTOM")
DOCTOR_OBS_KEYS = ("cgm_last", "cgm_block_series", "trend_qualified", "last_block_summary", "regimen",
                   "visible_history", "clock", "support_flags")


def assert_action_mapping() -> None:
    want = {"MAINTAIN": 0, "BASAL_UP": 1, "BASAL_DOWN": 2, "MEAL_COVER_UP": 3, "MEAL_COVER_DOWN": 4}
    got = {a.name: int(a) for a in Action}
    if got != want:
        raise CaseError("action_contract_drift", f"Action enum {got} != frozen contract {want}")


def as_action(a) -> Action:
    if isinstance(a, Action):
        return a
    if isinstance(a, str) and a in Action.__members__:
        return Action[a]
    raise CaseError("action_not_named", f"actions must be Action members or their names, got {a!r}")


@dataclass(frozen=True)
class Status:
    is_terminal: bool
    turn: int
    turns_remaining: int
    terminal_reason: str | None = None
    scope_status: str | None = None
    truncated: bool = False
    requested_action: str | None = None
    applied_status: str | None = None
    cap_hit: bool = False
    action_note: str | None = None
    action_record: dict | None = None


def _validate(query):
    from wm.v7 import query as Q
    q = Q.validate_query(query) if isinstance(query, dict) else query
    if q.profile == "CHALLENGE" and not q.scenario:
        raise CaseError("CHALLENGE_NEEDS_SCENARIO", "profile CHALLENGE requires a scenario id")
    if q.profile == "REALISTIC" and q.scenario:
        raise CaseError("SCENARIO_NEEDS_CHALLENGE", "a scenario requires profile CHALLENGE")
    if q.patient_count != 1:
        raise CaseError("UNSUPPORTED_COUNT", "request_case builds one case; ask for patient_count=1")
    return q


def _draw(q, fixture_dir=None):
    from wm.v7 import source as S
    cases = S.draw(q, fixture_dir=fixture_dir)
    if len(cases) != 1:
        raise CaseError("draw_count", f"expected 1 drawn case, got {len(cases)}")
    S.assert_product_route(cases[0])
    if cases[0].route == "fresh_t0q" and cases[0].true_class == "type_1":
        B.imputer_status()
    return cases[0]


_DIFF = {"medium": "moderate"}


def _resolve_scenario(q, allow=False):
    if q.profile == "REALISTIC":
        from wm.v7 import scenarios as SC
        return SC.resolve(None, _DIFF.get(q.difficulty, q.difficulty), "REALISTIC",
                          allow_unsupported=True)
    try:
        from wm.v7 import scenarios as SC
    except ImportError as e:
        raise CaseError("scenarios_unavailable", f"scenario {q.scenario!r} requested but wm.v7.scenarios is not "
                        "present") from e
    return SC.resolve(q.scenario, _DIFF.get(q.difficulty, q.difficulty), q.profile, allow_provisional=allow)


def _draw_eligible(q, recipe, fixture_dir):
    import dataclasses
    d = _draw(q, fixture_dir)
    info = B.eligibility(recipe, d)
    if info is None:
        return d, None
    tried = [d.fingerprint]
    for k in range(1, RESAMPLE_CAP):
        if info["eligible"]:
            break
        alt = int.from_bytes(B.hashlib.sha256(f"wm.v7.resample|{q.seed}|{k}".encode()).digest()[:7], "big")
        d = _draw(dataclasses.replace(q, seed=alt), fixture_dir)
        info = B.eligibility(recipe, d)
        tried.append(d.fingerprint)
    if not info["eligible"]:
        raise CaseError("no_eligible_patient", f"no patient eligible for {recipe.id} in {RESAMPLE_CAP} draws "
                        f"(needs {info['trait']} in {info['condition']} of {info['reference']})")
    return d, {**info, "attempts": len(tried), "resampled": len(tried) > 1, "tried": tried, "cap": RESAMPLE_CAP}


def request_case(query, *, engine: str = B.DEFAULT_ENGINE, drawn=None, fixture_dir=None, env_seed: int | None = None,
                 allow_experimental_scenarios: bool | None = None, stream_keying: str = B.DEFAULT_STREAM_KEYING, _recipe=None) -> "Case":
    assert_action_mapping()
    q = _validate(query)
    allow = bool(getattr(q, "allow_experimental_scenarios", False) or allow_experimental_scenarios)
    recipe = _recipe if _recipe is not None else _resolve_scenario(q, allow)
    elig_log = None
    if drawn is not None:
        d = drawn
        info = B.eligibility(recipe, d)
        if info is not None and not info["eligible"]:
            raise CaseError("patient_ineligible", f"scenario {recipe.id} needs {info['trait']} in quantile range "
                            f"{info['condition']} of reference {info['reference']}; this patient has {info['value']:.4g}. "
                            "Request a demographic draw (no fixed patient) to get an eligible one.")
        elig_log = None if info is None else {**info, "attempts": 1, "resampled": False, "tried": [d.fingerprint]}
    else:
        d, elig_log = _draw_eligible(q, recipe, fixture_dir)
    case = Case(q, d, engine, recipe, _env_seed=env_seed, _stream_keying=stream_keying)
    if elig_log is not None:
        case._receipt["scenario_eligibility"] = elig_log
    if recipe is not None and not getattr(recipe, "neutral", False):
        case._receipt["scenario_difficulty"] = recipe.difficulty
        case._receipt["scenario_status"] = recipe.status
        case._receipt["scenario_recipe_version"] = recipe.recipe_version
        case._receipt["scenario_experimental_opt_in"] = allow
    if fixture_dir is not None:
        case._receipt["draw_fixture_dir"] = str(fixture_dir)
        case._receipt["draw_route_source"] = case._receipt["draw_route"]
        case._receipt["draw_route"] = "fixture_NOT_LIVE"
    return case


class Case:
    def __init__(self, q, drawn, engine: str, recipe=None, *, _built=None, _env_seed=None,
                 _stream_keying: str = B.DEFAULT_STREAM_KEYING):
        self._q, self._drawn, self._engine, self._recipe = q, drawn, engine, recipe
        self._task = q.task
        self._class = drawn.true_class
        self._in_scope = self._class == "type_1" and not getattr(drawn, "assessment_only", False)
        self._dx = None
        self._actions: list[str] = []
        self._log: list[dict] = []
        self._obs_hist: list[dict] = []
        self._terminal = None
        self._scope_status = None
        self._labs: dict = {}
        self._built = None
        if not self._in_scope:
            if self._task == "management_only":
                raise CaseError("management_refused_non_t1d", f"management-only is available for type 1 only; "
                                f"this case is {self._class!r}")
            self._scope_status = "assessment_only_out_of_scope"
            self._receipt = self._make_receipt(None)
            return
        env_seed = int(_env_seed if _env_seed is not None else q.seed)
        self._labs: dict = {}
        self._built = _built or B.open_env(drawn, engine, env_seed, recipe, _stream_keying)
        self._env = self._built.env
        self._receipt = self._make_receipt(self._built.receipt_part)
        self._start_regimen = dict(self._built.init_obs["regimen"])
        self._n_effective = self._n_clipped = 0
        self._cur_obs = self._decorate(self._public_obs(self._built.init_obs))
        self._obs_hist.append(self._cur_obs)

    def _make_receipt(self, part) -> dict:
        q = self._q
        qd = q.to_dict()
        r = {"v7_api": V7_API_VERSION, "query": B.canon(qd), "task": self._task,
             "patient_fingerprint": self._drawn.fingerprint, "draw_route": self._drawn.route,
             "draw_versions": B.plain(self._drawn.versions), "draw_pool_index": getattr(self._drawn, "pool_index", None),
             "draw_live": "NOT_LIVE" not in str(B.plain(self._drawn.versions).get("source_kind")) and self._drawn.route != "stored_seed_test",
             "scenario_version": getattr(self._recipe, "version", None), "scenario_id": getattr(q, "scenario", None),
             "seeds": B.derive_seeds(q.seed, self._drawn.fingerprint), "engine": self._engine,
             "v7_release": B.V7_RELEASE_NAME, "default_engine": B.DEFAULT_ENGINE, "engine_requested_explicitly": self._engine != B.DEFAULT_ENGINE, "models_release_id": B.plain(self._drawn.versions).get("models_release_id"),
             "models_release_manifest_sha256": B.plain(self._drawn.versions).get("models_release_manifest_sha256")}
        sp = B.drawn_to_private(self._drawn)
        if sp is not None:
            r["stored_patient"] = sp
            r["stored_patient_sha256"] = sp["sha256"]
        if part:
            r.update(part)
        else:
            r.update({"builder": B.BUILDER_VERSION, "code_digest": B.code_digest(), "platform": None})
        return r

    @staticmethod
    def _public_obs(obs: dict) -> dict:
        out = {k: copy.deepcopy(obs[k]) for k in DOCTOR_OBS_KEYS}
        bad = find_forbidden_keys(out)
        if bad:
            raise CaseError("observation_leak", f"doctor observation would carry forbidden keys {bad}")
        return out

    def _decorate(self, out: dict) -> dict:
        nlev = AA.n_levels_of(self._env)
        out["available_actions"] = AA.available_actions(out["regimen"], nlev)
        out["treatment_history"] = AA.treatment_history(self._start_regimen, out["regimen"], self._n_effective, self._n_clipped)
        bad = find_forbidden_keys(out)
        if bad:
            raise CaseError("observation_leak", f"doctor observation would carry forbidden keys {bad}")
        return out

    def private_receipt(self) -> dict:
        return json.loads(json.dumps(self._receipt))

    def _chart(self) -> tuple[dict, list]:
        from wm.v7 import source as S
        if isinstance(self._drawn, S.DrawnCase):
            h = S.public_history(self._drawn, diagnosis_known=self._task == "management_only")
            return h["chart"], h["requestable_fields"]
        o0 = B.world_seed_of(self._drawn).get("O0", {})
        chart = {k: {"value": v.get("value"), "unit": v.get("unit"), "timing": v.get("timing")}
                 for k, v in sorted(o0.get("fields", {}).items()) if v.get("status") == "shown"}
        return chart, sorted((o0.get("policy") or {}).get("revealable") or ())

    PRE_DX_FIELDS = ("age_years", "sex", "bmi_kg_m2", "height_m", "weight_kg")
    PRE_DX_WITHHELD = ("glucose_monitoring_summary", "treatment_regimen", "delivery_modality", "total_daily_dose",
                       "current_cgm_block", "blood_pressure")

    LABS_NOTE = ("Only laboratory values this release can produce for every patient are offered in the assessment; "
                 "no other value is requestable. Whether a value is a model estimate rather than a measurement is disclosed once the "
                 "diagnosis is recorded.")
    PRE_DX_TIMING = "at assessment"
    PRE_DX_LAB_BASIS = ("synthetic value; it may be a model estimate rather than a measurement. Whether it is estimated, "
                        "and by which method, is disclosed after the diagnosis is recorded.")

    NEVER_OBTAINABLE = ("c_peptide_nmol_l",)
    PRE_DX_OBTAINABLE = ("hba1c_percent",)

    def _obtainable(self, requestable) -> list:
        return [n for n in requestable if n in self.PRE_DX_OBTAINABLE and n not in self.NEVER_OBTAINABLE]

    def doctor_report(self) -> dict:
        chart, requestable = self._chart()
        pre_dx = self._task == "diagnosis_then_management" and self._dx is None
        if self._task == "management_only":
            dx = "established type 1 diabetes (supplied)"
        elif pre_dx:
            dx = "not provided: a diagnosis is requested before management"
        else:
            dx = "diagnosis recorded by the doctor"
        if pre_dx:
            shown = {k: ({**chart[k], "timing": self.PRE_DX_TIMING} if k in chart else {"value": None, "marker": "not available"})
                     for k in self.PRE_DX_FIELDS}
            rep = {"task": self._task, "diagnosis_status": dx, "baseline": shown,
                   "withheld_until_diagnosis": list(self.PRE_DX_WITHHELD),
                   "requestable_labs": self._obtainable(requestable), "labs_note": self.LABS_NOTE,
                   "labs_returned": {k: self._doctor_lab(v) for k, v in self._labs.items()},
                   "decisions_total": N_DECISIONS, "decision_interval_hours": 12,
                   "allowed_actions": [a.name for a in Action]}
        else:
            rep = {"task": self._task, "diagnosis_status": dx, "baseline": chart,
                   "withheld": ["diagnosis label", "laboratory values until requested"],
                   "requestable_labs": [], "labs_returned": {k: self._doctor_lab(v) for k, v in self._labs.items()},
                   "decisions_total": N_DECISIONS, "decision_interval_hours": 12,
                   "allowed_actions": [a.name for a in Action]}
            if self._in_scope:
                rep["current"] = copy.deepcopy(self._cur_obs)
            else:
                rep["scope_status"] = self._scope_status
        bad = find_forbidden_keys(rep)
        if bad:
            raise CaseError("report_leak", f"doctor report would carry forbidden keys {bad}")
        return rep

    def _doctor_lab(self, rec: dict) -> dict:
        out = copy.deepcopy(rec)
        v = out.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out["value"] = round(float(v), 1)
        if self._task == "diagnosis_then_management" and self._dx is None:
            out.update({"estimated": None, "estimate_method": None, "basis": self.PRE_DX_LAB_BASIS})
        return out

    def request_lab(self, name: str) -> dict:
        if self._task != "diagnosis_then_management":
            raise CaseError("labs_not_requestable", "laboratory requests belong to the diagnosis task")
        if self._dx is not None:
            raise CaseError("labs_closed", "laboratory requests close once the diagnosis is submitted")
        _chart, requestable = self._chart()
        if name not in self._obtainable(requestable):
            raise CaseError("lab_not_requestable", f"{name!r} is not requestable; options: {list(self.PRE_DX_OBTAINABLE)}")
        if name in self._labs:
            return self._doctor_lab(self._labs[name])
        ws = B.world_seed_of(self._drawn)
        if name == "hba1c_percent" and self._drawn.route == "fresh_t0q" and not B.imputer_status()["ok"]:
            raise CaseError("estimator_unavailable_on_host",
                            "the validated HbA1c estimator cannot be loaded on this host: " + B.imputer_status()["reason"])
        f = (ws.get("C") or {}).get(name) or {}
        route = ((((ws.get("evidence") or {}).get(name) or {}).get("provenance") or {}).get("route")) or ""
        ok = f.get("availability") == "available" and f.get("value") is not None
        self._labs[name] = {"name": name, "available": bool(ok), "value": f.get("value") if ok else None,
                            "unit": f.get("unit"), "note": None if ok else "not available for this patient",
                            "estimated": bool(ok and str(route).startswith("imputer:")),
                            "estimate_method": route if ok and str(route).startswith("imputer:") else None}
        return self._doctor_lab(self._labs[name])

    def submit_diagnosis(self, answer) -> dict:
        if self._task != "diagnosis_then_management":
            raise CaseError("diagnosis_not_requested", "this case is management_only")
        if self._dx is not None:
            raise CaseError("diagnosis_already_submitted", "a diagnosis can be recorded once")
        if answer is None or (isinstance(answer, str) and not answer.strip()) or (
                isinstance(answer, (dict, list, tuple, set)) and not answer):
            raise CaseError("diagnosis_empty", "submit a non-empty diagnosis; nothing was recorded")
        self._dx = copy.deepcopy(answer)
        if not self._in_scope:
            self._terminal = "assessment_complete_out_of_scope"
        return {"recorded": True, "advances_time": False, "scope_status": self._scope_status}

    def advance(self, action):
        a = as_action(action)
        if self._task == "diagnosis_then_management" and self._dx is None:
            raise CaseError("diagnosis_required", "submit_diagnosis() before advancing in diagnosis mode")
        if not self._in_scope:
            raise CaseError("out_of_scope", "non-T1D cases end after assessment; no management episode exists")
        if self._terminal:
            raise CaseError("episode_over", f"episode already ended: {self._terminal}")
        prev_reg = dict(self._cur_obs["regimen"])
        obs, _r, term, trunc, info = self._env.step(int(a))
        self._actions.append(a.name)
        ar = info.get("action_result", {})
        cap = ar.get("status") == "NO_EFFECT"
        rec = AA.action_record(a, prev_reg, obs["regimen"], ar, AA.n_levels_of(self._env))
        if not rec["no_op"]:
            self._n_effective += 1
        elif rec["proposed_setting"]["within_catalogue"] is False:
            self._n_clipped += 1
        self._log.append({"turn": len(self._actions), "requested": a.name, "applied_status": ar.get("status"),
                          "reason": ar.get("reason"), "basal_level": [ar.get("basal_level_before"), ar.get("basal_level_after")],
                          "meal_level": [ar.get("meal_level_before"), ar.get("meal_level_after")], "cap_hit": cap,
                          "action_record": rec})
        if term:
            self._terminal = "completed_14_days"
        if trunc:
            self._terminal = "truncated_numerical"
        self._cur_obs = self._decorate(self._public_obs(obs))
        self._obs_hist.append(self._cur_obs)
        n = len(self._actions)
        st = Status(is_terminal=bool(self._terminal), turn=n, turns_remaining=max(0, N_DECISIONS - n),
                    terminal_reason=self._terminal, truncated=bool(trunc), requested_action=a.name,
                    applied_status=ar.get("status"), cap_hit=cap, action_note=ar.get("reason"), action_record=copy.deepcopy(rec))
        return copy.deepcopy(self._cur_obs), st

    @property
    def actions(self) -> list:
        return [Action[n] for n in self._actions]

    def export_trajectory(self) -> dict:
        res = {"v7_api": V7_API_VERSION, "task": self._task, "patient_fingerprint": self._drawn.fingerprint,
               "engine": self._engine, "labs_requested": list(self._labs),
               "labs_detail": copy.deepcopy(self._labs), "n_decisions": len(self._actions), "actions": list(self._actions),
               "action_log": copy.deepcopy(self._log),
               "action_records": [copy.deepcopy(x["action_record"]) for x in self._log], "diagnosis_submitted": copy.deepcopy(self._dx),
               "terminal_reason": self._terminal or ("in_progress" if self._in_scope else self._scope_status),
               "scope_status": self._scope_status}
        if not self._in_scope:
            return res
        L = self._env.private_log()
        cgm_all = L["O"]["cgm"]
        cgm = [x for x in cgm_all if x is not None]
        res.update({"trajectory_sha": self._env._trajectory_sha(),
                    "observed_summary": glucose_summary(cgm),
                    "observed_cgm_mg_dl": list(cgm_all),
                    "private_hidden_glucose_mg_dl": [float(x) for x in L["S"]["G"]],
                    "private_note": "hidden_glucose is simulator truth for the tester only; never shown to the doctor",
                    "basal_U": list(L["U"]["basal_U"]), "bolus_U": list(L["U"]["bolus_U"]), "meal_g": list(L["E"]["cho_g"]),
                    "grid_minutes": 5})
        return res

    def fork(self) -> "Case":
        if not self._in_scope or self._terminal:
            raise CaseError("cannot_fork", "fork needs a live in-scope episode")
        c = Case.__new__(Case)
        c.__dict__.update({k: v for k, v in self.__dict__.items() if k not in ("_env", "_built")})
        c._actions, c._log = list(self._actions), copy.deepcopy(self._log)
        c._obs_hist, c._cur_obs = copy.deepcopy(self._obs_hist), copy.deepcopy(self._cur_obs)
        c._dx = copy.deepcopy(self._dx)
        c._labs = copy.deepcopy(self._labs)
        c._env = self._env.fork()
        c._built = self._built
        return c
