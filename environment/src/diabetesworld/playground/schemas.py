"""Diabetes World playground API. This file is the single source of truth for every browser payload.

Rules: nothing here may carry a seed, fingerprint, receipt, hidden glucose, meal or scenario realisation.
Fractions are 0..1 and unrounded; the browser rounds for display only. A null is "no value", never zero.
Time is episode-relative minutes (t_min); the pre-episode block is t in [-720, 0).
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

ActionName = Literal["MAINTAIN", "BASAL_UP", "BASAL_DOWN", "MEAL_COVER_UP", "MEAL_COVER_DOWN"]
StrategyName = Literal["maintain", "basal_up", "basal_down", "meal_up", "meal_down", "mixed", "random"]
PatientId = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
Stage = Literal["report", "matched", "treatment", "review"]     # authoritative, decided on the server only
Flow = Literal["guided", "management"]      # guided: diagnosis first; management: the diagnosis is supplied
DiagnosisKey = Literal["type_1", "type_2", "prediabetes", "no_diabetes"]


class M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- readiness -----------------------------------------------------------------------------
class Check(M):
    code: str
    label: str
    ok: bool


class Limits(M):
    decisions_total: int = 28
    block_hours: int = 12
    samples_per_block: int = 144
    grid_minutes: int = 5
    low_mg_dl: int = 70
    very_low_mg_dl: int = 54
    high_mg_dl: int = 180
    stale_after_min: int = 15           # declared display threshold for "stale reading"
    branches_max: int = 3
    cohort_max: int = 10


class Ready(M):
    state: Literal["ready"] = "ready"
    version: str
    patients: int                       # stored patients in the library
    persistent: bool = True             # false: saved cases end with the process
    limits: Limits = Limits()


class Patient(M):
    """The public block of one stored case. Nothing hidden."""
    id: str
    title: str
    task: Literal["management_only", "diagnosis_then_management"]
    summary: str
    age_band: str
    sex: str
    bmi_band: str
    scenario: str
    tags: list[str] = []


# ---- patient chart --------------------------------------------------------------------------
class ChartField(M):
    key: str
    label: str
    value: Optional[float | str] = None
    unit: Optional[str] = None
    timing: Optional[str] = None        # native timing string, verbatim
    display: str                        # exact formatted string, built and tested on the server


class ChartGroup(M):
    key: Literal["baseline", "prior_glucose", "treatment"]
    title: str
    note: Optional[str] = None
    fields: list[ChartField]


# ---- episode --------------------------------------------------------------------------------
class Setting(M):
    basal_level: int
    meal_cover_level: int
    basal_U_h: float
    icr_g_per_U: float


class BlockSummary(M):                  # native last_block_summary, valid readings only
    mean: Optional[float] = None
    min: Optional[float] = None
    max: Optional[float] = None
    tir: Optional[float] = None
    tbr: Optional[float] = None
    tar: Optional[float] = None
    n_obs: int
    coverage: float


class Decision(M):
    turn: int                           # 1..28
    t_start_min: int                    # 720 * (turn - 1)
    requested_action: ActionName
    origin: str                         # "manual" | "script:<strategy>"
    applied_status: Literal["MAINTAINED", "APPLIED", "NO_EFFECT"]
    cap_hit: bool
    no_op: bool
    boundary_reached: bool
    within_catalogue: bool
    reason: str                         # native action_record.reason
    previous: Setting
    applied: Setting
    proposed_basal_level: int
    proposed_meal_cover_level: int
    effective_basal_levels: int
    effective_meal_cover_levels: int
    note: Optional[str] = None          # measured change vs the preceding complete block; null when not comparable


class Block(M):
    turn: int
    t_start_min: int
    series: list[Optional[float]]       # exactly 144 sensor readings, null = no reading
    summary: BlockSummary
    decision: Decision


class PreEpisode(M):
    t_start_min: int = -720
    series: list[Optional[float]]       # the last 144 warm-up readings; excluded from results
    summary: BlockSummary


class ActionAvailability(M):
    action: ActionName
    label: str                          # Keep settings | Increase basal | Decrease basal | Increase/Decrease meal coverage
    axis: Literal["hold", "basal", "meal"]
    valid: bool
    effective: bool
    reason: str                         # native reason, verbatim


class Trend(M):
    label: str
    confidence: float
    slope_mgdl_per_min: Optional[float] = None


class TreatmentHistory(M):
    start_basal_level: int
    start_meal_cover_level: int
    basal_levels_from_start: int
    meal_cover_levels_from_start: int
    effective_changes_so_far: int
    clipped_requests_so_far: int


class Current(M):
    cgm_last: Optional[float] = None
    cgm_last_age_min: Optional[int] = None
    stale: bool                         # no reading, or age > limits.stale_after_min
    trend: Trend
    obs_source: Literal["warmup", "episode"]
    coverage_low: bool
    regimen: Setting
    actions: list[ActionAvailability]
    treatment: TreatmentHistory


class Metrics(M):                       # sensor glucose over [t_start_min, t_end_min); null when valid == 0
    t_start_min: int
    t_end_min: int
    scheduled: int
    valid: int
    coverage: float
    tir: Optional[float] = None         # 70 <= g <= 180
    tbr70: Optional[float] = None       # g < 70
    tbr54: Optional[float] = None       # g < 54 (subset of tbr70)
    tar180: Optional[float] = None      # g > 180
    mean: Optional[float] = None
    min: Optional[float] = None
    max: Optional[float] = None


class Clock(M):
    t_min: int
    day: int                            # native 0-based day
    hour: float
    decisions_done: int
    decisions_total: int = 28
    complete: bool
    label: str                          # "Day 4 · 00:00" or "14 days complete · 28/28"


class Condition(M):
    kind: str                           # the stored case's scenario id, or "standard"
    label: str                          # Standard conditions | Sustained elevation | Low-glucose tendency
    difficulty: Optional[str] = None
    note: Optional[str] = None


class ChildRef(M):
    id: str
    display_id: str
    prefix_len: int
    label: Optional[str] = None
    title: Optional[str] = None
    comparison_id: Optional[str] = None


class Lineage(M):
    root_id: str
    parent_id: Optional[str] = None
    parent_display_id: Optional[str] = None
    prefix_len: Optional[int] = None    # decisions shared with the parent
    branch_label: Optional[str] = None
    comparison_id: Optional[str] = None
    children: list[ChildRef] = []


class Verification(M):
    state: Literal["not_checked", "matched", "mismatch", "build_differs", "unable"]
    note: Optional[str] = None          # matched only: identical, or rounding-level differences across platforms
    scope: Optional[Literal["full", "partial_prefix"]] = None
    decisions: Optional[int] = None
    checks: list[Check] = []
    first_discrepancy: Optional[str] = None
    digest_short: Optional[str] = None  # first 12 hex of the recorded trajectory digest
    checked_at: Optional[str] = None


class CaseSummary(M):
    id: str
    display_id: str
    patient_id: str
    title: str
    created_at: str
    updated_at: str
    revision: int
    status: Literal["active", "complete", "truncated"]
    stage: Stage
    flow: Flow
    condition: Condition
    headline: str                       # "40 years / Female": age and sex only, the same for every stage
    parent_id: Optional[str] = None
    branch_label: Optional[str] = None
    verification_state: str = "not_checked"
    assessment_only: bool = False       # true only once the diagnosis is recorded and no treatment episode exists


# ---- guided visit ---------------------------------------------------------------------------
LabKey = Literal["hba1c_percent", "fasting_glucose_mg_dl", "serum_glucose_mg_dl", "fasting_insulin_pmol_l",
                 "creatinine_mg_dl", "egfr_ml_min_1_73m2", "bun_mg_dl", "uric_acid_mg_dl", "total_cholesterol_mg_dl",
                 "ldl_mg_dl", "hdl_mg_dl", "non_hdl_mg_dl", "triglycerides_mg_dl"]
PRE_MATCH_FIELDS = ("age_years", "sex", "height_m", "weight_kg", "bmi_kg_m2")


class LabOption(M):                     # a test that can still be requested for this case
    key: LabKey                         # native identifier, only ever one from the server's explicit safe map
    label: str                          # "HbA1c"
    hint: Optional[str] = None          # "longer-term glucose marker"
    group: Literal["Glucose", "Kidney and metabolic", "Lipids"]
    featured: bool = False              # shown first; the rest sit behind "All tests"


class LabResult(M):                     # one requested test, in request order; cached, never re-run
    key: LabKey
    label: str
    group: Literal["Glucose", "Kidney and metabolic", "Lipids"]
    state: Literal["returned", "unavailable"]
    display: str                        # "5.6 %" or "Unavailable for this patient"; built on the server
    value: Optional[float] = None       # a numeric zero is a value
    unit: Optional[str] = None
    estimated: bool = False
    provenance: Optional[str] = None    # "Synthetic result · model-estimated" | "Synthetic result"; no method name


class DiagnosisOption(M):
    key: DiagnosisKey
    label: str                          # Type 1 diabetes | Type 2 diabetes | Prediabetes | No diabetes


class Revealed(M):                      # only ever present after a match
    key: DiagnosisKey
    label: str
    disclosure: list[str]               # fixed sentences, served not bundled


class Intake(M):
    """Everything the browser may know before Start simulation. Positive allowlist: nothing about treatment,
    monitoring, timing strings, task, population, method or scenario realisation."""
    id: str
    display_id: str
    stage: Literal["report", "matched"]
    created_at: str
    updated_at: str
    patient_id: str
    title: str
    summary: str
    flow: Flow
    headline: str                       # "40 years / Female"
    patient: list[ChartField]           # age, sex, height, weight, BMI; timing is always null here
    condition: Condition                # the stored case's scenario; note is null before a match
    labs_open: bool                     # false once matched
    lab_options: list[LabOption]        # not yet requested
    lab_results: list[LabResult]        # requested, in order
    options: list[DiagnosisOption]      # the four answers, never preselected
    attempts: int                       # answers that did not match so far
    revealed: Optional[Revealed] = None # null until matched
    management_available: Optional[bool] = None    # null until matched: it would hint at the diagnosis
    chart: list[ChartGroup] = []        # full report, only where the diagnosis is supplied
    duration_days: int = 14
    decision_interval_hours: int = 12
    decisions_total: int = 28

    @model_validator(mode="after")
    def _allowlist(self):               # fail closed: a wider payload is a server error, never a response
        if any(f.key not in PRE_MATCH_FIELDS or f.timing is not None for f in self.patient):
            raise ValueError("intake carries a field that is not allowed before the match")
        if (self.revealed is None) != (self.stage == "report") or (self.stage == "report" and (
                self.condition.note or self.chart or self.management_available is not None)):
            raise ValueError("intake stage and revealed content disagree")
        return self


class CaseState(M):
    id: str
    display_id: str
    patient_id: str
    title: str
    stage: Literal["treatment", "review"]      # review = no further decision is possible
    flow: Flow
    diagnosis_label: Optional[str] = None      # guided: the revealed label; management: "Type 1 diabetes (supplied)"
    labs: list[LabResult] = []          # results requested before the match; orders are closed
    revision: int                       # committed decisions, 0..28
    status: Literal["active", "complete", "truncated"]
    terminal_reason: Optional[str] = None
    condition: Condition
    lineage: Lineage
    created_at: str
    updated_at: str
    chart: list[ChartGroup]
    clock: Clock
    pre_episode: PreEpisode
    blocks: list[Block]                 # one per committed decision, in order
    current: Current
    episode_metrics: Optional[Metrics] = None  # null at revision 0
    pre_episode_metrics: Metrics
    effective_changes: int
    capped_requests: int
    verification: Verification


# ---- comparison -----------------------------------------------------------------------------
class BranchSpec(M):
    kind: Literal["action", "strategy"]
    action: Optional[ActionName] = None        # kind=action: this action once, then the continuation
    strategy: Optional[StrategyName] = None    # kind=strategy: scripted policy for every block of the horizon


class BranchResult(M):
    label: str                          # A | B | C
    case_id: str
    display_id: str
    spec: BranchSpec
    title: str
    decisions: list[Decision]
    series: list[Optional[float]]       # horizon_blocks * 144
    metrics: Metrics                    # post-fork window, this branch's own valid readings
    effective_changes: int
    cap_hits: int
    status: Literal["active", "complete", "truncated"]


class Delta(M):                         # percentage points, B minus A, from unrounded fractions
    tir: float
    tbr70: float
    tbr54: float
    tar180: float


class Pair(M):
    a: str
    b: str
    scheduled: int
    common_valid: int
    common_coverage: float
    a_common: Optional[Metrics] = None  # both sides on the common valid timestamps
    b_common: Optional[Metrics] = None
    delta_pp: Optional[Delta] = None    # null when common_valid == 0
    identical: bool                     # sensor series equal at every slot, nulls included
    first_difference_t_min: Optional[int] = None


class Proof(M):
    ok: bool
    checks: list[Check]


class Comparison(M):
    id: str
    kind: Literal["multiverse", "arena"]
    parent_id: str
    parent_display_id: str
    prefix_len: int
    fork_t_min: int
    horizon_blocks: int
    continuation: Literal["hold", "replay_original", "strategy"]
    proof: Proof
    shared_t_start_min: int
    shared_series: list[Optional[float]]       # the parent's readings just before the fork (may include pre-episode)
    branches: list[BranchResult]
    pairs: list[Pair]                   # every branch against A; empty when proof.ok is false
    created_at: str


# ---- cohort job -----------------------------------------------------------------------------
class StrategyOutcome(M):
    strategy: StrategyName
    title: str
    metrics: Metrics                    # full episode, sensor glucose
    effective_changes: int
    cap_hits: int
    series: Optional[list[Optional[float]]] = None   # only in the unit detail response


class Unit(M):
    index: int
    status: Literal["pending", "done", "refused", "failed"]
    display_id: Optional[str] = None     # the stored patient's id
    code: Optional[str] = None
    outcomes: list[StrategyOutcome] = []
    pair: Optional[Pair] = None
    verdict: Optional[Literal["higher_tir_no_more_lows", "lower_tir_no_fewer_lows", "trade_off", "identical"]] = None


class CohortSummary(M):
    matched: int
    mean_delta_pp: Optional[Delta] = None      # mean of patient-level paired differences
    verdict_counts: dict[str, int] = {}
    per_strategy: list[dict] = []       # {strategy, title, mean_tir, mean_tbr70, mean_tbr54, mean_tar180, cap_hit_rate}


class Job(M):
    id: str
    kind: Literal["cohort"] = "cohort"
    status: Literal["incomplete", "complete"]
    strategies: list[StrategyName]
    filters: dict[str, str] = {}
    requested: int
    started: int
    completed: int
    refused: int
    failed: int
    units: list[Unit]
    summary: Optional[CohortSummary] = None
    created_at: str
    updated_at: str


# ---- requests -------------------------------------------------------------------------------
OpId = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class CreateCaseReq(M):
    """Open one stored patient as a new run."""
    op_id: str = OpId
    patient_id: str = PatientId


class LabReq(M):
    op_id: str = OpId
    test: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")


class DiagnosisReq(M):
    op_id: str = OpId
    answer: DiagnosisKey


class StartReq(M):
    op_id: str = OpId


class Visit(M):
    """GET /api/cases/{id} and every intake route. Exactly one of intake / case is set, by stage."""
    id: str
    stage: Stage
    flow: Flow
    intake: Optional[Intake] = None     # stage report | matched
    case: Optional[CaseState] = None    # stage treatment | review

    @model_validator(mode="after")
    def _one_side(self):
        early = self.stage in ("report", "matched")
        if (self.intake is not None) != early or (self.case is not None) == early:
            raise ValueError("visit must carry intake before treatment and case from treatment on")
        return self


class DiagnosisResult(M):
    matched: bool
    message: str                        # fixed sentence
    visit: Visit


class DecideReq(M):
    op_id: str = OpId
    expected_revision: int
    action: ActionName


class ContinueReq(M):
    op_id: str = OpId
    expected_revision: int
    strategy: StrategyName = "maintain"
    blocks: int = Field(ge=1, le=28)


class CompareReq(M):
    op_id: str = OpId
    kind: Literal["multiverse", "arena"] = "multiverse"
    prefix_len: int = Field(ge=0, le=27)
    branches: list[BranchSpec] = Field(min_length=2, max_length=3)
    continuation: Literal["hold", "replay_original"] = "hold"
    horizon_blocks: int = Field(ge=1, le=28)


class VerifyReq(M):
    op_id: str = OpId


class Filters(M):
    """The public keys of the patient library (`tag` matches any of a case's tags)."""
    age_band: Optional[str] = Field(None, max_length=40)
    sex: Optional[str] = Field(None, max_length=40)
    bmi_band: Optional[str] = Field(None, max_length=40)
    scenario: Optional[str] = Field(None, max_length=40)
    tag: Optional[str] = Field(None, max_length=60)


class CreateJobReq(M):
    """Two scripts on up to `patients` stored patients that match the filters (taken in library order)."""
    op_id: str = OpId
    strategies: list[StrategyName] = Field(min_length=2, max_length=2)
    patients: int = Field(ge=1, le=10)
    filters: Filters = Field(default_factory=Filters)


class AdvanceJobReq(M):
    op_id: str = OpId


class ErrorBody(M):
    code: str                           # fixed code, listed in errors.py
    message: str                        # fixed public sentence
    revision: Optional[int] = None      # present on stale_revision


class ErrorEnvelope(M):
    error: ErrorBody
