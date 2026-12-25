"""Case library: manifest, schema, ids, public blocks and filters. Needs no simulation engine."""
from __future__ import annotations

import hashlib
import json
import re

import pytest

PUBLIC_KEYS = {"id", "title", "task", "summary", "age_band", "sex", "bmi_band", "scenario", "tags"}
TASKS = {"management_only", "diagnosis_then_management"}
AGE_BANDS = {"18-29", "30-44", "45-59", "60+"}
BMI_BANDS = {"underweight", "normal", "overweight", "obese"}
SEXES = {"female", "male"}
SUPPORTED_SCENARIOS = {"standard", "challenge-a", "challenge-b"}   # neutral labels; the registry ids live only in `query`
QUERY_SCENARIO = {"standard": None, "challenge-a": "S02", "challenge-b": "S04"}
ID_RE = re.compile(r"^dw-(t1d|dx)-\d{3}$")
# words that would reveal simulator truth in any public block
TRUTH_WORDS = re.compile(r"hidden|latent|seed|fingerprint|digest|theta|true_|ground|truth|reward", re.I)
# words that would reveal the class of an assessment case
CLASS_WORDS = re.compile(r"type|t1d|t2d|diabet|prediab|insulin|hba1c|glyc|pump|\baid\b|cgm|proxy|screen|class|healthy|normal glucose", re.I)
MACHINE = re.compile(r"\b[A-Za-z]:[\\/]|/(?:home|Users|mnt|tmp|var)/|\\\\|\.venv|site-packages", re.I)


def test_manifest_is_complete_and_matches_files(cases_dir, manifest):
    assert manifest["schema"] == "diabetesworld.cases.1"
    rows = manifest["cases"]
    assert 20 <= len(rows) <= 50
    assert [r["id"] for r in rows] == sorted(r["id"] for r in rows)
    on_disk = {p.name for p in cases_dir.glob("*.json")} - {"MANIFEST.json"}
    assert on_disk == {r["file"] for r in rows}
    for r in rows:
        data = (cases_dir / r["file"]).read_bytes()
        assert len(data) == r["bytes"], r["id"]
        assert hashlib.sha256(data).hexdigest() == r["sha256"], r["id"]


def test_ids_are_unique_and_well_formed(docs):
    assert len(docs) == len(set(docs))
    for cid, d in docs.items():
        assert ID_RE.match(cid), cid
        assert d["case_id"] == cid == d["public"]["id"]
        assert cid.startswith("dw-t1d-") == (d["public"]["task"] == "management_only")
    for prefix in ("dw-t1d-", "dw-dx-"):
        nums = sorted(int(c[len(prefix):]) for c in docs if c.startswith(prefix))
        assert nums == list(range(1, len(nums) + 1)), f"{prefix} ids are not consecutive"


def test_schema_and_public_block(docs):
    for cid, d in docs.items():
        assert d["schema"] == "diabetesworld.case.1" and d["synthetic"] is True, cid
        assert set(d) == {"schema", "case_id", "synthetic", "public", "query", "stored_patient", "provenance"}, cid
        p = d["public"]
        assert set(p) == PUBLIC_KEYS, cid
        assert p["task"] in TASKS and p["age_band"] in AGE_BANDS and p["bmi_band"] in BMI_BANDS and p["sex"] in SEXES, cid
        assert p["scenario"] in SUPPORTED_SCENARIOS, cid
        assert p["tags"] == sorted(set(p["tags"])) and p["tags"], cid
        assert 20 < len(p["summary"]) < 400 and p["title"], cid
        assert p["task"] == d["query"]["task"], cid
        assert d["query"].get("scenario") == QUERY_SCENARIO[p["scenario"]], cid
        assert (p["scenario"] != "standard") == ("challenge" in p["tags"]) == (d["query"]["profile"] == "CHALLENGE"), cid
        assert not re.search(r"\bS\d\d\b", json.dumps(p)), cid
        assert d["stored_patient"]["sha256"] and set(d["stored_patient"]) == {"patient", "sha256"}, cid


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)


def test_stored_patient_hash_verifies(docs):
    for cid, d in docs.items():
        sp = d["stored_patient"]
        assert hashlib.sha256(_canon(sp["patient"]).encode("utf-8")).hexdigest() == sp["sha256"], cid


def test_patients_are_distinct(docs):
    shas = [d["stored_patient"]["sha256"] for d in docs.values()]
    assert len(set(shas)) == len(shas)


def test_no_simulator_truth_words_in_public_blocks(docs):
    for cid, d in docs.items():
        text = json.dumps(d["public"])
        assert not TRUTH_WORDS.search(text), cid


def test_assessment_cases_do_not_reveal_or_split_classes(docs):
    dx = {c: d for c, d in docs.items() if c.startswith("dw-dx-")}
    assert len(dx) >= 6
    shapes, tag_sets = set(), set()
    for cid, d in dx.items():
        p = d["public"]
        text = " ".join(str(p[k]) for k in ("id", "title", "summary", "tags", "scenario", "task"))
        assert not CLASS_WORDS.search(text.replace("diagnosis", "").replace("Diagnosis", "")), cid
        shapes.add(tuple(re.sub(r"\d+(\.\d+)?", "#", p[k]) for k in ("title", "summary")) + (p["sex"] != "", ))
        tag_sets.add(tuple(p["tags"]))
        assert p["scenario"] == "standard"
        assert d["query"]["population"] == "mixed_assessment" and "age_range" not in d["query"], cid
        assert d["provenance"]["source_id"] and "diag" not in d["provenance"]["derivation"].lower()
    # one template for every class: titles and summaries differ only in numbers and sex
    norm = {tuple(re.sub(r"female|male", "S", re.sub(r"\d+(\.\d+)?", "#", p["public"][k])) for k in ("title", "summary"))
            for p in dx.values()}
    assert len(norm) == 1, norm
    assert len(tag_sets) == 1


def test_assessment_query_blocks_are_uniform(docs):
    keys = {tuple(sorted(d["query"])) for c, d in docs.items() if c.startswith("dw-dx-")}
    assert len(keys) == 1


def test_no_machine_specific_text(cases_dir):
    for p in sorted(cases_dir.glob("*.json")):
        m = MACHINE.search(p.read_text("utf-8"))
        assert m is None, f"{p.name}: {m.group(0)!r}"


def test_provenance_is_neutral(docs):
    for cid, d in docs.items():
        pr = d["provenance"]
        assert set(pr) == {"origin", "source_set", "source_id", "derivation", "library_version"}, cid
        assert pr["source_set"] in {"reference", "extended_reference", "assessment_draw"}, cid


def test_filters_resolve(docs):
    """Every public filter value is used, and each filter selects at least one case."""
    values = {k: {d["public"][k] for d in docs.values()} for k in ("task", "age_band", "sex", "bmi_band", "scenario")}
    values["tag"] = {t for d in docs.values() for t in d["public"]["tags"]}
    for name, vals in values.items():
        assert vals, name
        for v in vals:
            n = sum((v in d["public"]["tags"]) if name == "tag" else d["public"][name] == v for d in docs.values())
            assert n >= 1, (name, v)
    assert values["task"] == TASKS
    assert values["scenario"] <= SUPPORTED_SCENARIOS and len(values["scenario"]) >= 2


def test_variety(docs):
    mg = [d["public"] for c, d in docs.items() if c.startswith("dw-t1d-")]
    assert len(mg) >= 20
    assert len({p["age_band"] for p in mg}) == 4 and len({p["sex"] for p in mg}) == 2
    assert len({p["bmi_band"] for p in mg}) >= 3
    assert len({t for p in mg for t in p["tags"] if t.endswith("-history")}) >= 3


def test_query_seeds_are_unique_per_case(docs):
    seeds = [d["query"]["seed"] for d in docs.values()]
    assert len(set(seeds)) == len(seeds)
