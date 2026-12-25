from __future__ import annotations

import os
from pathlib import Path

WM = Path(__file__).resolve().parent
REPO = WM.parents[1]
ASSETS = REPO / "assets"

DEFAULTS = {
    "DG_T0V1_PACKAGE": ASSETS / "t0_v1_package",
    "DG_T0Q_PACKAGE": ASSETS / "t0q_package",
    "DG_V7_GEN_SRC": REPO / "generator",
    "DG_P0_MODELS_DIR": ASSETS / "generator_models",
    "DG_ENRICH_MODELS": ASSETS / "hba1c_estimator",
}


def get(var: str) -> Path:
    return Path(os.environ.get(var) or DEFAULTS[var])


def require_dir(var: str) -> Path:
    p = get(var)
    if not p.is_dir():
        src = "from " + var if os.environ.get(var) else f"default; set {var} to override"
        raise FileNotFoundError(f"{var}: directory {p} does not exist ({src})")
    return p


T0V1_PACKAGE = get("DG_T0V1_PACKAGE")
T0Q_PACKAGE = get("DG_T0Q_PACKAGE")
REFERENCE_SEEDS = ASSETS / "reference_cases" / "seeds"
REFERENCE_POOL = ASSETS / "reference_cases" / "pool.json"

DATASETS = Path(os.environ.get("DG_DATASETS") or REPO / "datasets")
