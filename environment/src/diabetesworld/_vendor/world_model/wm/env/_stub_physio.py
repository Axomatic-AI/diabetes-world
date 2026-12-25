from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

ENGINE_NAME = "BOOTSTRAP_STUB"


class _PhysioProtocol(Protocol):
    PhysioParams: type
    PhysioState: type

    def step_interval(self, state, params, *, dt_min, u_U, cho_g, n_substeps=None): ...


@dataclass(frozen=True)
class PhysioParams:
    BW: float; VG: float; VI: float; SG: float; Gb: float; SI: float; p2: float
    kd: float; ka2: float; ke: float; kgri: float; kempt: float; kabs: float; f: float
    alpha: float; beta_min: int
    basal_U_h: float = 1.0

    @property
    def Ipb(self):
        return self.basal_U_h * 1000.0 / 60.0 / self.BW / (self.VI * self.ke)

    def replace(self, **kw):
        from dataclasses import replace
        return replace(self, **kw)


@dataclass
class PhysioState:
    t_min: int
    G: float; IG: float; X: float
    Isc1: float; Isc2: float; Ip: float
    Qsto1: float; Qsto2: float; Qgut: float
    u_delay: tuple


class StubNumericalError(ArithmeticError):
    pass


def initial_steady_state(params, G0, t_min=0):
    ub = params.basal_U_h * 1000.0 / 60.0 / params.BW
    k = ub / params.VI
    return PhysioState(int(t_min), float(G0), float(G0), 0.0, k / params.kd, k / params.ka2,
                       k / params.ke, 0.0, 0.0, 0.0, (ub,) * params.beta_min)


def _d(s, u, c, p, Ipb):
    G, IG, X, I1, I2, Ip, Q1, Q2, Qg = s
    return (-(p.SG + X) * G + p.SG * p.Gb + p.f * p.kabs * Qg / p.VG, -(IG - G) / p.alpha,
            -p.p2 * X + p.p2 * p.SI * (Ip - Ipb), -p.kd * I1 + u / p.VI, p.kd * I1 - p.ka2 * I2,
            p.ka2 * I2 - p.ke * Ip, -p.kgri * Q1 + c, -p.kempt * Q2 + p.kgri * Q1,
            p.kempt * Q2 - p.kabs * Qg)


def step_interval(state, params, *, dt_min, u_U, cho_g, n_substeps=None):
    n_substeps = n_substeps or dt_min
    uflux = u_U * 1000.0 / params.BW / dt_min
    cflux = cho_g * 1000.0 / params.BW / dt_min
    seq = list(state.u_delay) + [uflux] * dt_min
    new_line = tuple(seq[dt_min:])
    m = n_substeps // dt_min
    h = 1.0 / m
    Ipb = params.Ipb
    s = (state.G, state.IG, state.X, state.Isc1, state.Isc2, state.Ip,
         state.Qsto1, state.Qsto2, state.Qgut)
    for k in range(dt_min):
        for _ in range(m):
            u = seq[k]
            k1 = _d(s, u, cflux, params, Ipb)
            k2 = _d([a + 0.5 * h * b for a, b in zip(s, k1)], u, cflux, params, Ipb)
            k3 = _d([a + 0.5 * h * b for a, b in zip(s, k2)], u, cflux, params, Ipb)
            k4 = _d([a + h * b for a, b in zip(s, k3)], u, cflux, params, Ipb)
            s = tuple(a + h / 6.0 * (b1 + 2 * b2 + 2 * b3 + b4)
                      for a, b1, b2, b3, b4 in zip(s, k1, k2, k3, k4))
    if not all(math.isfinite(x) for x in s):
        raise StubNumericalError("non-finite state")
    return PhysioState(state.t_min + dt_min, *s, new_line)
