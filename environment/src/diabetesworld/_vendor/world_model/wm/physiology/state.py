from __future__ import annotations
import struct
from dataclasses import dataclass
from .params import PhysioParams

_FIELDS = ("G", "IG", "X", "Isc1", "Isc2", "Ip", "Qsto1", "Qsto2", "Qgut")


@dataclass
class PhysioState:
    t_min: int
    G: float
    IG: float
    X: float
    Isc1: float
    Isc2: float
    Ip: float
    Qsto1: float
    Qsto2: float
    Qgut: float
    u_delay: tuple

    def copy(self) -> "PhysioState":
        return PhysioState(self.t_min, self.G, self.IG, self.X, self.Isc1, self.Isc2,
                           self.Ip, self.Qsto1, self.Qsto2, self.Qgut, tuple(self.u_delay))


def initial_steady_state(params: PhysioParams, G0: float, t_min: int = 0,
                         glucose_kind: str = "parameter") -> PhysioState:
    from .engine import check_glucose_input
    check_glucose_input(G0, "G0", glucose_kind)
    ub = params.ub_mU_kg_min
    k = ub / params.VI
    return PhysioState(
        t_min=int(t_min), G=float(G0), IG=float(G0), X=0.0,
        Isc1=k / params.kd, Isc2=k / params.ka2, Ip=k / params.ke,
        Qsto1=0.0, Qsto2=0.0, Qgut=0.0, u_delay=(ub,) * params.beta_min)


def state_to_bytes(s: PhysioState) -> bytes:
    vals = [getattr(s, n) for n in _FIELDS]
    n = len(s.u_delay)
    return struct.pack(f">q9di{n}d", s.t_min, *vals, n, *s.u_delay)


def state_from_bytes(b: bytes) -> PhysioState:
    t, *rest = struct.unpack_from(">q9d", b, 0)
    off = struct.calcsize(">q9d")
    (n,) = struct.unpack_from(">i", b, off)
    line = struct.unpack_from(f">{n}d", b, off + 4)
    if off + 4 + 8 * n != len(b):
        raise ValueError("checkpoint length mismatch")
    return PhysioState(t, *rest, tuple(line))
