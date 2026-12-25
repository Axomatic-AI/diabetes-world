"""Every fenced Python block of the README, the Quickstart and the SDK reference runs, in order, as printed.

A block directly after the line `<!-- fragment -->` is a fragment and is skipped. Blocks of one page share their variables,
as a reader following the page would. The working folder is a temporary one, because some blocks write a file.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGES = ["README.md", "docs/QUICKSTART.md", "docs/SDK_REFERENCE.md"]
BLOCK = re.compile(r"(<!-- fragment -->\s*\n)?```python\n(.*?)```", re.S)


def blocks(page):
    text = (ROOT / page).read_text(encoding="utf-8")
    return [code for marker, code in BLOCK.findall(text) if not marker]


@pytest.mark.parametrize("page", PAGES)
def test_python_blocks_run_as_printed(page, tmp_path, monkeypatch):
    code_blocks = blocks(page)
    assert code_blocks, f"{page} has no Python block to run"
    monkeypatch.chdir(tmp_path)
    namespace = {"__name__": "docs_snippet"}
    for number, code in enumerate(code_blocks, 1):
        try:
            exec(compile(code, f"{page} block {number}", "exec"), namespace)
        except Exception as e:      # name the block, not just the traceback
            pytest.fail(f"{page}, Python block {number} fails: {type(e).__name__}: {e}\n{code}")


def test_every_page_with_python_blocks_is_covered():
    pages = {p.relative_to(ROOT).as_posix() for p in [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]
             if "```python" in p.read_text(encoding="utf-8")}
    assert pages <= set(PAGES), f"pages with Python blocks that no test runs: {sorted(pages - set(PAGES))}"
