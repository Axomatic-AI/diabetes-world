"""A stored case library: manifest, integrity check and public patient facts. Read-only; nothing is written.

The packaged library is ``data/cases``. Another one can be named with ``cases_dir`` or the environment variable
``DIABETESWORLD_CASES_DIR``: a directory of ``diabetesworld.case.1`` files with its ``MANIFEST.json``.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from diabetesworld.errors import DiabetesWorldError, UnknownPatient
from diabetesworld.types import PatientInfo

CASES_DIR = Path(__file__).resolve().parent / "data" / "cases"
CASES_DIR_VARIABLE = "DIABETESWORLD_CASES_DIR"
CASE_SCHEMA = "diabetesworld.case.1"
MANIFEST_SCHEMA = "diabetesworld.cases.1"
FILTERS = ("task", "age_band", "sex", "bmi_band", "scenario", "tag")


def resolve_dir(cases_dir: str | os.PathLike | None = None) -> Path:
    """``cases_dir``, else $DIABETESWORLD_CASES_DIR, else the packaged library."""
    chosen = cases_dir if cases_dir is not None else os.environ.get(CASES_DIR_VARIABLE) or None
    return CASES_DIR if chosen is None else Path(chosen).resolve()


@functools.lru_cache(maxsize=8)
def _index(directory: Path) -> dict[str, dict[str, Any]]:
    try:
        manifest = json.loads((directory / "MANIFEST.json").read_text(encoding="utf-8"))
        if manifest.get("schema") != MANIFEST_SCHEMA:
            raise DiabetesWorldError("library_schema", f"unsupported manifest schema {manifest.get('schema')!r}")
        rows = {row["id"]: row for row in manifest["cases"]}
        if not all(Path(r["file"]).name == r["file"] and isinstance(r["sha256"], str) for r in rows.values()):
            raise ValueError("every case needs a plain file name and a sha256")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise DiabetesWorldError("library_unreadable",
                                 f"no readable case library in {directory}: {type(e).__name__}: {e}") from None
    return rows


def ids(cases_dir: str | os.PathLike | None = None) -> list[str]:
    return sorted(_index(resolve_dir(cases_dir)))


def load(case_id: str, cases_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    """The case file as a new dict, after checking its sha256 against the manifest."""
    directory = resolve_dir(cases_dir)
    row = _index(directory).get(case_id) if isinstance(case_id, str) else None
    if row is None:
        known = ids(directory)
        raise UnknownPatient("unknown_patient", f"no stored patient {case_id!r}; {len(known)} available, "
                             f"for example {known[:5]} (see list_patients())")
    try:
        data = (directory / row["file"]).read_bytes()
    except OSError as e:
        raise DiabetesWorldError("case_missing", f"{case_id}: case file cannot be read: {e}") from None
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise DiabetesWorldError("case_corrupt", f"{case_id}: case file does not match the manifest sha256")
    try:
        doc = json.loads(data.decode("utf-8"))
        ok = doc["schema"] == CASE_SCHEMA and doc["case_id"] == case_id \
            and all(isinstance(doc[k], dict) for k in ("public", "query", "stored_patient"))
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise DiabetesWorldError("case_schema", f"{case_id}: not a {CASE_SCHEMA} case file with that id")
    return doc


@functools.lru_cache(maxsize=8)
def _patients(directory: Path) -> tuple[PatientInfo, ...]:
    out = []
    for case_id in ids(directory):
        try:
            p = load(case_id, directory)["public"]
            out.append(PatientInfo(id=case_id, title=p["title"], task=p["task"], summary=p["summary"],
                                   age_band=p["age_band"], sex=p["sex"], bmi_band=p["bmi_band"],
                                   scenario=p["scenario"], tags=tuple(p.get("tags", ()))))
        except (KeyError, TypeError) as e:
            raise DiabetesWorldError("case_schema", f"{case_id}: incomplete public block: {e}") from None
    return tuple(out)


@functools.lru_cache(maxsize=8)
def _scenarios(directory: Path) -> dict[str, str]:
    out = {}
    for case_id in ids(directory):
        doc = load(case_id, directory)
        if doc["query"].get("scenario"):
            out[doc["public"]["scenario"]] = doc["query"]["scenario"]
    return out


def scenario_labels(cases_dir: str | os.PathLike | None = None) -> dict[str, str]:
    """Public scenario label -> engine registry id, as the stored cases pair them."""
    return dict(_scenarios(resolve_dir(cases_dir)))


def public_scenarios(text: str, cases_dir: str | os.PathLike | None = None) -> str:
    """``text`` with every registry id that has a public label replaced by that label."""
    for label, registry_id in scenario_labels(cases_dir).items():
        text = re.sub(rf"\b{re.escape(registry_id)}\b", label, text)
    return text


def patients(cases_dir: str | os.PathLike | None = None, **filters: str | None) -> list[PatientInfo]:
    """Stored patients matching every filter. A filter set to None is ignored."""
    unknown = sorted(set(filters) - set(FILTERS))
    if unknown:
        raise ValueError(f"unknown filter(s) {unknown}; supported: {list(FILTERS)}")
    wanted = {k: v for k, v in filters.items() if v is not None}
    return [p for p in _patients(resolve_dir(cases_dir))
            if all(v in p.tags if k == "tag" else getattr(p, k) == v for k, v in wanted.items())]


def available_values(cases_dir: str | os.PathLike | None = None) -> dict[str, list[str]]:
    all_patients = _patients(resolve_dir(cases_dir))
    return {k: sorted({t for p in all_patients for t in p.tags} if k == "tag"
                      else {getattr(p, k) for p in all_patients}) for k in FILTERS}
