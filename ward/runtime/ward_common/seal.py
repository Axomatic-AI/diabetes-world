"""The seal of an evidence folder, `seal.json`: task, trial, and name, size and SHA-256 of every other file in the folder,
authenticated with HMAC-SHA256. The key is the trial secret: new for every trial, in no image and in no evidence folder.
Whoever starts the trial gives it to the hospital and to the verifier, never to the agent, as WARD_TRIAL_SECRET_FILE or
WARD_TRIAL_SECRET. Without either, the hospital makes one and leaves it at SECRET, where the verifier looks for it.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

from . import SCHEMA, canon

SEAL, SECRET = "seal.json", Path("/var/lib/ward/secret/trial.secret")


def trial_secret(*, new: bool = False) -> bytes:
    """The secret of this trial; ValueError if there is none. ``new``: the hospital begins an episode, so a secret that
    nobody supplied is made now, in place of one left by an earlier episode."""
    file, text = os.environ.get("WARD_TRIAL_SECRET_FILE"), os.environ.get("WARD_TRIAL_SECRET")
    path = Path(file or SECRET)
    try:
        if new and not file and not text:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write(secrets.token_hex(32))
        secret = text.encode() if text and not file else path.read_bytes()
    except OSError as e:
        raise ValueError(f"no trial secret at {path} ({type(e).__name__}); set WARD_TRIAL_SECRET_FILE or "
                         "WARD_TRIAL_SECRET") from None
    if len(secret.strip()) < 32:
        raise ValueError("the trial secret is shorter than 32 characters")
    return secret.strip()


def _files(folder: Path) -> dict:
    return {p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} if p.is_file()
            else "not a file" for p in folder.iterdir() if p.name != SEAL}


def _hmac(doc: dict, key: bytes) -> str:
    return hmac.new(key, canon({k: v for k, v in doc.items() if k != "hmac_sha256"}).encode(), hashlib.sha256).hexdigest()


def make(folder: Path, key: bytes, *, task: str, trial_id: str) -> dict:
    doc = {"schema": SCHEMA["seal"], "task": task, "trial_id": trial_id, "files": _files(folder)}
    return {**doc, "hmac_sha256": _hmac(doc, key)}


def problem(folder: Path, seal: dict, key: bytes) -> "str | None":
    """Why this folder is not the one that was sealed; None if it is, to the byte."""
    try:
        genuine = hmac.compare_digest(str(seal.get("hmac_sha256")).encode(), _hmac(seal, key).encode())
    except ValueError:                                     # something no seal of ours can hold, such as NaN
        genuine = False
    if not genuine:
        return f"{SEAL} was not made with the secret of this trial"
    then, now = seal["files"], _files(folder)
    for name in sorted({*then, *now}):
        if then.get(name) != now.get(name):
            return f"{name} was " + ("removed" if name not in now else "added" if name not in then else "changed")
    return None
