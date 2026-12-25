from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

SEEDKEY_VERSION = "wm.seedkey.v1"
STREAMS = ("patient", "physiology", "meals", "activity", "sensor", "policy")


@dataclass(frozen=True)
class SeedKey:
    run_seed: int
    patient_id: str
    stream: str
    day: int = 0
    event_ix: int = 0

    def __post_init__(self):
        if self.stream not in STREAMS:
            raise ValueError(f"unknown stream {self.stream!r}; expected one of {STREAMS}")
        for n in ("run_seed", "day", "event_ix"):
            v = getattr(self, n)
            if isinstance(v, bool) or not isinstance(v, (int, np.integer)):
                raise TypeError(f"SeedKey.{n} must be an int, got {v!r}")
        if not isinstance(self.patient_id, str) or "|" in self.patient_id:
            raise ValueError("patient_id must be a str without '|'")

    def canonical(self) -> str:
        return (f"{SEEDKEY_VERSION}|{int(self.run_seed)}|{self.patient_id}|{self.stream}"
                f"|{int(self.day)}|{int(self.event_ix)}")

    def digest(self) -> bytes:
        return hashlib.sha256(self.canonical().encode("utf-8")).digest()

    def generator(self) -> np.random.Generator:
        ss = np.random.SeedSequence(int.from_bytes(self.digest(), "big"))
        return np.random.Generator(np.random.PCG64(ss))


class RngStreams:
    def __init__(self, run_seed: int, patient_id: str):
        self.run_seed = int(run_seed)
        self.patient_id = str(patient_id)
        self._open: dict[tuple, np.random.Generator] = {}

    def key(self, stream: str, day: int = 0, event_ix: int = 0) -> SeedKey:
        return SeedKey(self.run_seed, self.patient_id, stream, int(day), int(event_ix))

    def fresh(self, stream: str, day: int = 0, event_ix: int = 0) -> np.random.Generator:
        return self.key(stream, day, event_ix).generator()

    def generator(self, stream: str, day: int = 0, event_ix: int = 0) -> np.random.Generator:
        k = (stream, int(day), int(event_ix))
        g = self._open.get(k)
        if g is None:
            g = self._open[k] = self.fresh(*k)
        return g

    def positions(self) -> dict:
        return {f"{s}|{d}|{e}": _plain(g.bit_generator.state)
                for (s, d, e), g in sorted(self._open.items())}

    def snapshot(self) -> dict:
        return {"run_seed": self.run_seed, "patient_id": self.patient_id,
                "open": self.positions()}

    def restore(self, snap: dict) -> None:
        self.run_seed = int(snap["run_seed"])
        self.patient_id = str(snap["patient_id"])
        self._open = {}
        for name, st in snap["open"].items():
            s, d, e = name.split("|")
            g = self.fresh(s, int(d), int(e))
            g.bit_generator.state = st
            self._open[(s, int(d), int(e))] = g


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (np.integer,)):
        return int(x)
    return x
