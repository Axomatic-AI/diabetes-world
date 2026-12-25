"""Trusted evidence of one ward episode: append-only events, atomic JSON documents, one hard size cap. PRIVATE."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Optional

EVENTS, STATE, SEALED, SNAPSHOT = "events.jsonl", "state.json", "sealed.json", "snapshot.json"
#: room kept below the cap for what must still be written when the event log is full (sealed, snapshot, state)
RESERVE_BYTES = 16 * 1024 * 1024


class EvidenceFull(RuntimeError):
    """The evidence cap would be exceeded. Nothing was written and nothing was cut."""


def encode(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


class Evidence:
    def __init__(self, root: "str | os.PathLike", *, cap_bytes: int, reserve_bytes: int = RESERVE_BYTES):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.cap, self.reserve = cap_bytes, min(reserve_bytes, cap_bytes // 2)
        self.count = 0
        self.event_bytes = 0
        self._sha = hashlib.sha256()
        self.full = False

    # ---- events ----------------------------------------------------------------------------------------------
    def load_events(self) -> list[bytes]:
        """Take over an existing log (restore). Returns its lines."""
        path = self.root / EVENTS
        lines = path.read_bytes().splitlines(keepends=True) if path.exists() else []
        for line in lines:
            self._sha.update(line)
            self.event_bytes += len(line)
        self.count = len(lines)
        return lines

    def next_eid(self) -> str:
        return "E%05d" % (self.count + 1)

    def room(self, extra: int) -> bool:
        return self.event_bytes + extra <= self.cap - self.reserve

    def append(self, **event: Any) -> str:
        eid = self.next_eid()
        line = encode({"seq": self.count + 1, "eid": eid, **event}) + b"\n"
        if not self.room(len(line)):
            self.full = True
            raise EvidenceFull("the evidence cap is reached")
        with open(self.root / EVENTS, "ab") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        self._sha.update(line)
        self.event_bytes += len(line)
        self.count += 1
        return eid

    @property
    def events_sha256(self) -> str:
        return self._sha.hexdigest()

    # ---- documents -------------------------------------------------------------------------------------------
    def write_json(self, name: str, obj: Any) -> None:
        data = encode(obj)
        if self.size(exclude=name) + len(data) > self.cap:
            self.full = True
            raise EvidenceFull("the evidence cap is reached")
        tmp = self.root / (name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.root / name)

    def read_json(self, name: str) -> Optional[Any]:
        path = self.root / name
        return json.loads(path.read_bytes()) if path.exists() else None

    def size(self, exclude: str = "") -> int:
        return sum(p.stat().st_size for p in self.root.iterdir() if p.is_file() and p.name != exclude)
