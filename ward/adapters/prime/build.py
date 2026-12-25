"""Build the wheel and the source archive: copy the public task descriptions into the package, then `uv build`.

    python build.py --out DIR

Only two files are taken from `ward/tasks`: the instruction and the public task list. No patient, label, calibration
or control result goes into the package; `tests/test_package.py` checks both archives.
"""

import argparse
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "src/diabetes_ward/data"
FILES = ("instruction.md", "tasks.json")


def copy_descriptions(source: Path) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        (DATA / name).write_bytes((source / name).read_bytes().replace(b"\r\n", b"\n"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    source = HERE.parents[1] / "tasks"
    if source.is_dir():  # inside the repository; an unpacked source archive already holds the copies
        shutil.rmtree(DATA, ignore_errors=True)
        copy_descriptions(source)
    subprocess.run(["uv", "build", "--out-dir", str(args.out.resolve()), str(HERE)], check=True)
