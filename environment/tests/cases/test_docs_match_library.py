"""The case library document lists every case and states the right counts."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[2] / "docs" / "CASE_LIBRARY.md"
pytestmark = pytest.mark.skipif(not DOC.is_file(), reason="documentation not present in this tree")


def test_every_case_is_listed(docs):
    text = DOC.read_text("utf-8")
    for cid in docs:
        assert f"| {cid} |" in text, cid


def test_counts_are_stated_correctly(docs):
    text = DOC.read_text("utf-8")
    mg = sum(c.startswith("dw-t1d-") for c in docs)
    assert f"| Cases | {len(docs)} |" in text
    assert f"| Distinct patients | {len({d['stored_patient']['sha256'] for d in docs.values()})} (" in text
    assert re.search(rf"\| Management cases .*\| {mg}, ", text) and re.search(rf"\| Assessment cases .*\| {len(docs) - mg} \(", text)
    for key in ("age_band", "sex", "bmi_band", "scenario"):
        for v in {d["public"][key] for d in docs.values()}:
            n = sum(d["public"][key] == v for d in docs.values())
            assert re.search(rf"`{re.escape(v)}` \({n}\)", text), (key, v, n)
