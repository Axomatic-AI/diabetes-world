"""Loads rewardkit for the separate judge step (`sme_v2/worker.py`). The verifier never loads it."""
import os


def _import_rewardkit():
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")     # no price-list download at import
    os.environ["LITELLM_MODE"] = "PRODUCTION"                         # no .env loading
    try:
        import rewardkit
    except ImportError:
        raise SystemExit("judge_software_missing: use the image built with `--target judge`") from None
    return rewardkit
