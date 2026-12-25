"""Scan the built wheel and source archive: an allowed list of files, and no hidden truth or private path inside.

    python tests/test_package.py DIST_DIR        (or: WARD_DIST=DIST_DIR pytest tests/test_package.py)
"""

import json
import os
import re
import sys
import tarfile
import zipfile
from pathlib import Path

PACKAGE = {f"diabetes_ward/{n}" for n in (
    "__init__.py", "shell.py", "stack.py", "taskset.py", "data/instruction.md", "data/tasks.json")}
SOURCE = {"src/" + n for n in PACKAGE} | {
    "examples/scripted_model.py", "tests/test_package.py", "tests/test_trial_secret.py", "build.py", "pyproject.toml", "README.md", "DESIGN.md",
    "PKG-INFO", ".gitignore"}
WHEEL_META = re.compile(r"diabetes_ward-[^/]+\.dist-info/(METADATA|WHEEL|RECORD)")
# What a leak would look like inside a file. Built from parts, so that this file does not match itself.
LEAKS = {
    "patient id": r"(?<![A-Za-z0-9])[A-Z]{2}[0-9]{3}(?![A-Za-z0-9])",
    "answer key or patient record": '"(' + "tru" + "th|la" + "bel|finger" + "print|J_" + "hold|J_" + 'greedy)"\\s*:',
    "private solver": "tasks/refer" + r"ence|solve\.sh|wardclient\.so" + "lve|[Rr]eference (sol|run|polic)",
    "private path": "/ho" + r"me/[a-z]|/Us" + r"ers/|[A-Za-z]:\\+(Us" + "ers|dw)|~/(rc" + "22|dw" + "ard)",
}


def files(dist: Path) -> dict[str, dict[str, bytes]]:
    (wheel,), (source,) = dist.glob("*.whl"), dist.glob("*.tar.gz")
    with zipfile.ZipFile(wheel) as z:
        inside_wheel = {n: z.read(n) for n in z.namelist()}
    with tarfile.open(source) as t:
        inside_source = {m.name.split("/", 1)[1]: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}
    return {"wheel": inside_wheel, "source": inside_source}


def problems(dist: Path) -> list[str]:
    found = []
    for kind, content in files(dist).items():
        if kind == "wheel":
            extra = {n for n in content if n not in PACKAGE and not WHEEL_META.fullmatch(n)}
            missing = PACKAGE - content.keys()
        else:
            extra, missing = content.keys() - SOURCE, {"src/" + n for n in PACKAGE} - content.keys()
        found += [f"{kind}: unexpected file {n}" for n in sorted(extra)]
        found += [f"{kind}: missing file {n}" for n in sorted(missing)]
        for name, data in content.items():
            text = data.decode("utf-8", errors="replace")
            found += [f"{kind}: {what} in {name}" for what, pattern in LEAKS.items() if re.search(pattern, text)]
        tasks = next(data for name, data in content.items() if name.endswith("data/tasks.json"))
        if [sorted(t) for t in json.loads(tasks)["tasks"]] != [["changes", "instance", "name", "reviews"]] * 3:
            found.append(f"{kind}: tasks.json holds more than the three public task descriptions")
    return found


def test_archives():
    assert problems(Path(os.environ["WARD_DIST"])) == []


if __name__ == "__main__":
    dist = Path(sys.argv[1])
    bad = problems(dist)
    for name, content in files(dist).items():
        print(f"{name}: {len(content)} files")
    print("\n".join(bad) or "clean: only listed files; no patient id, answer key, calibration value or private path")
    sys.exit(bool(bad))
