"""The vendored frozen engine (``_vendor``): opening a stored case with it.

A case is opened by handing the engine the stored patient record. No patient is ever drawn: the generator is not
part of this package, and the engine refuses a request that would need it.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

from diabetesworld import cases as _cases

VENDOR = Path(__file__).resolve().parent / "_vendor"
_CODE = VENDOR / "world_model"


def _load():
    """Import the engine from ``_vendor``. Path variables of the research tree are ignored while it loads."""
    hidden = {k: os.environ.pop(k) for k in ("DG_T0V1_PACKAGE", "DG_T0Q_PACKAGE") if k in os.environ}
    sys.path.insert(0, str(_CODE))
    try:
        from wm.v7 import api, builder, source
    finally:
        os.environ.update(hidden)
    for module in (api, builder, source):
        if _CODE not in Path(module.__file__).resolve().parents:
            raise ImportError(f"another package named 'wm' is loaded ({module.__file__}); "
                              "diabetesworld needs its own engine")
    return api, builder, source


_api, _B, _S = _load()

# `request_lab("hba1c_percent")` first asks whether this host can COMPUTE the estimate (that needs the generator
# and its imputers). Nothing is computed for a stored patient: the value, or its absence, is part of the stored
# record. Without this line every HbA1c request would be refused. Parity with the research tree is tested.
_B._IMPUTER.update(ok=True, reason=None)

N_DECISIONS: int = _api.N_DECISIONS
ACTIONS: tuple[str, ...] = ("MAINTAIN", "BASAL_UP", "BASAL_DOWN", "MEAL_COVER_UP", "MEAL_COVER_DOWN")
DEFAULT_ENGINE: str = _B.DEFAULT_ENGINE
ENGINES: tuple[str, ...] = tuple(_B.ENGINES)
REFUSALS: tuple[type[Exception], ...] = _api.REFUSALS


def case_document(case_id: str, cases_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    """The stored case file. Private: it contains hidden simulator truth."""
    return _cases.load(case_id, cases_dir)


#: engine refusal code -> what a user of the package is told instead of the engine's own reason
_MESSAGES = {
    "patient_ineligible": "this patient is not eligible for that condition; choose another patient or condition",
    "scenario_needs_v6": "this condition is not available with the requested engine; leave engine unset",
    "UNKNOWN_PROFILE": "unknown profile; use REALISTIC or CHALLENGE",
    "RESERVED_PROFILE": "that profile is not available; use REALISTIC or CHALLENGE",
    "CHALLENGE_NEEDS_SCENARIO": "profile CHALLENGE needs a scenario",
    "SCENARIO_NEEDS_CHALLENGE": "a scenario cannot be combined with profile REALISTIC",
    "management_refused_non_t1d": "management is available for type 1 diabetes cases only",
    "stored_patient_corrupt": "the stored patient record does not match its checksum",
}
#: words of the research tree that no message may carry, whatever the refusal
_INTERNAL = re.compile(r"wm\.|diabetesgym|t0q|p0-|rel-|draw|generator|pool|[A-Za-z]:\\|/home/", re.IGNORECASE)


def product_message(code: str, reason: str, cases_dir: str | os.PathLike | None = None) -> str:
    """The one translation of an engine refusal into a message for users. The code is kept by the caller."""
    text = _MESSAGES.get(code) or _cases.public_scenarios(reason, cases_dir)
    return "the simulator refused this request" if _INTERNAL.search(text) else text


def open_case(case_id: str, *, engine: str | None = None, seed: int | None = None, scenario: str | None = None,
              profile: str | None = None, cases_dir: str | os.PathLike | None = None):
    """A new ``wm.v7.api.Case`` at decision 0. The patient's sha256 and provenance stamp are checked.

    ``seed`` changes the episode randomness, never the patient. ``scenario`` is a public label of the library
    ("challenge-a", ...; "standard" means none) and implies the CHALLENGE profile; naming one is the opt-in for
    those the engine marks provisional. Advanced: an engine registry id (S01-S12) is accepted too.
    """
    doc = _cases.load(case_id, cases_dir)
    query = dict(doc["query"])
    if engine is None:
        engine = DEFAULT_ENGINE
    elif engine not in ENGINES:
        raise _B.CaseError("unknown_engine", f"unknown engine {engine!r}; leave engine unset to use the default")
    if seed is not None:
        query["seed"] = seed
    if scenario == "standard":
        scenario, profile = None, profile or "REALISTIC"
    elif scenario is not None:
        labels = _cases.scenario_labels(cases_dir)
        if scenario not in labels and not re.fullmatch(r"S(0[1-9]|1[0-2])", str(scenario)):
            raise _B.CaseError("unknown_scenario", f"unknown scenario {scenario!r}; available: "
                               f"{['standard', *sorted(labels)]}. Registry ids of supported conditions are also "
                               "accepted.")
        scenario = labels.get(scenario, scenario)
    if profile == "REALISTIC" and scenario is None:
        query.pop("scenario", None)
    if scenario is not None:
        query["scenario"] = scenario
        profile = profile or "CHALLENGE"
    if profile is not None:
        query["profile"] = profile
    drawn = _B.drawn_from_private(doc["stored_patient"])
    _S.assert_product_route(drawn)
    return _api.request_case(query, engine=engine, drawn=drawn,
                             allow_experimental_scenarios=True if scenario is not None else None)
