from __future__ import annotations
import math
from dataclasses import dataclass
import numpy as np
from .params import PhysioParams
from .state import PhysioState

_isfinite = math.isfinite


class PhysiologyError(ArithmeticError):
    pass


class NonFiniteError(PhysiologyError, ValueError):
    pass


class NegativeCompartmentError(PhysiologyError):
    pass


class UnitPlausibilityError(PhysiologyError, ValueError):
    pass


GLUCOSE_INPUT_MIN_MGDL = 40.0
GLUCOSE_INPUT_MAX_MGDL = 1000.0


GLUCOSE_OBSERVATION_MIN_MGDL = 20.0


def check_glucose_input(value: float, name: str, kind: str = "parameter") -> float:
    if kind not in ("parameter", "observation"):
        raise ValueError(f"kind must be 'parameter' or 'observation', got {kind!r}")
    lo = GLUCOSE_INPUT_MIN_MGDL if kind == "parameter" else GLUCOSE_OBSERVATION_MIN_MGDL
    if not _isfinite(value):
        raise NonFiniteError(f"{name}={value!r} is not finite")
    if value < lo:
        raise UnitPlausibilityError(
            f"{name}={value!r} mg/dL is below {lo} mg/dL for kind={kind!r} and is not a"
            f" plausible input. If this is mmol/L, convert first: {value} mmol/L ="
            f" {value * 18.0182:.1f}"
            f" mg/dL. (Integrated state may legitimately go lower; this guard is for INPUTS only.)")
    if value > GLUCOSE_INPUT_MAX_MGDL:
        raise UnitPlausibilityError(
            f"{name}={value!r} mg/dL exceeds {GLUCOSE_INPUT_MAX_MGDL} mg/dL and is not a plausible"
            f" input.")
    return float(value)


_NONNEG = ("G", "IG", "Isc1", "Isc2", "Ip", "Qsto1", "Qsto2", "Qgut")


def _check_values(t, G, IG, X, I1, I2, Ip, Q1, Q2, Qg):
    if not _isfinite(G + IG + X + I1 + I2 + Ip + Q1 + Q2 + Qg):
        raise NonFiniteError(f"non-finite state at t~{t} min: "
                             f"{dict(G=G, IG=IG, X=X, Isc1=I1, Isc2=I2, Ip=Ip, Qsto1=Q1, Qsto2=Q2, Qgut=Qg)}")
    if not (G >= 0.0 and IG >= 0.0 and I1 >= 0.0 and I2 >= 0.0 and Ip >= 0.0
            and Q1 >= 0.0 and Q2 >= 0.0 and Qg >= 0.0):
        raise NegativeCompartmentError(
            f"negative compartment at t~{t} min: "
            f"{dict(G=G, IG=IG, Isc1=I1, Isc2=I2, Ip=Ip, Qsto1=Q1, Qsto2=Q2, Qgut=Qg)}")


def _f(G, IG, X, I1, I2, Ip, Q1, Q2, Qg, u, c, K, d=0.0, cr=(0.0, 70.0), nl=(0.0, 0.0)):
    SG, SGGb, p2, p2SI, Ipb, kd, ka2, ke, kgri, kempt, kabs, fkabs_VG, invVI, invalpha = K
    dG = (-(SG + X) * G + SGGb + fkabs_VG * Qg + d
          + cr[0] * (cr[1] - G if G < cr[1] else 0.0))
    if nl[0] != 0.0 and G < nl[1]:
        dG = dG + nl[0] * (nl[1] - G) * (nl[1] - G)
    return (
        dG,
        -invalpha * (IG - G),
        -p2 * X + p2SI * (Ip - Ipb),
        -kd * I1 + u * invVI,
        kd * I1 - ka2 * I2,
        ka2 * I2 - ke * Ip,
        -kgri * Q1 + c,
        -kempt * Q2 + kgri * Q1,
        kempt * Q2 - kabs * Qg,
    )


def _rk4(s, h, u, c, K, d=0.0, cr=(0.0, 70.0), nl=(0.0, 0.0)):
    f = _f
    k1 = f(*s, u, c, K, d, cr, nl)
    h2 = 0.5 * h
    k2 = f(*[a + h2 * b for a, b in zip(s, k1)], u, c, K, d, cr, nl)
    k3 = f(*[a + h2 * b for a, b in zip(s, k2)], u, c, K, d, cr, nl)
    k4 = f(*[a + h * b for a, b in zip(s, k3)], u, c, K, d, cr, nl)
    h6 = h / 6.0
    return tuple(a + h6 * (b1 + 2.0 * b2 + 2.0 * b3 + b4)
                 for a, b1, b2, b3, b4 in zip(s, k1, k2, k3, k4))


def step_interval(state: PhysioState, params: PhysioParams, *, dt_min: int, u_U: float,
                  cho_g: float, n_substeps: int | None = None,
                  glucose_disturbance: float = 0.0,
                  counter_regulation: tuple[float, float] = (0.0, 70.0),
                  nonlinear_counter_regulation: tuple[float, float] = (0.0, 0.0)) -> PhysioState:
    if isinstance(dt_min, bool) or not isinstance(dt_min, (int, np.integer)) or dt_min < 1:
        raise ValueError(f"dt_min must be an int >= 1, got {dt_min!r}")
    dt_min = int(dt_min)
    if n_substeps is None:
        n_substeps = dt_min
    if isinstance(n_substeps, bool) or not isinstance(n_substeps, (int, np.integer)) \
            or n_substeps < dt_min or n_substeps % dt_min:
        raise ValueError(f"n_substeps must be a multiple of dt_min ({dt_min}), got {n_substeps!r}")
    if not (_isfinite(u_U) and _isfinite(cho_g)):
        raise NonFiniteError(f"non-finite input u_U={u_U!r} cho_g={cho_g!r}")
    if u_U < 0 or cho_g < 0:
        raise ValueError(f"inputs must be >= 0 (u_U={u_U}, cho_g={cho_g})")
    for nm, v in (("nonlinear_counter_regulation", nonlinear_counter_regulation),):
        if len(v) != 2 or not all(_isfinite(x) and x >= 0 for x in v):
            raise ValueError(f"{nm} must be a finite (k2 >= 0, threshold2 >= 0) pair, got {v!r}")
    beta = params.beta_min
    if len(state.u_delay) != beta:
        raise ValueError(f"u_delay length {len(state.u_delay)} != beta_min {beta}")

    s = (state.G, state.IG, state.X, state.Isc1, state.Isc2, state.Ip,
         state.Qsto1, state.Qsto2, state.Qgut)
    _check_values(state.t_min, *s)

    BW = params.BW
    uflux = u_U * 1000.0 / BW / dt_min
    cflux = cho_g * 1000.0 / BW / dt_min
    seq = list(state.u_delay) + [uflux] * dt_min
    new_line = tuple(seq[dt_min:])

    K = (params.SG, params.SG * params.Gb, params.p2, params.p2 * params.SI, params.Ipb,
         params.kd, params.ka2, params.ke, params.kgri, params.kempt, params.kabs,
         params.f * params.kabs / params.VG, 1.0 / params.VI, 1.0 / params.alpha)
    m = n_substeps // dt_min
    h = 1.0 / m
    t = state.t_min
    for k in range(dt_min):
        uin = seq[k]
        for j in range(m):
            s = _rk4(s, h, uin, cflux, K, glucose_disturbance, counter_regulation,
                     nonlinear_counter_regulation)
            _check_values(t + k + (j + 1) * h, *s)
    return PhysioState(t + dt_min, *s, new_line)


@dataclass
class Trajectory:
    t_end: np.ndarray
    G: np.ndarray
    IG: np.ndarray
    X: np.ndarray
    Ip: np.ndarray
    Qgut: np.ndarray
    final_state: PhysioState


def simulate(state: PhysioState, params: PhysioParams, u_series, cho_series, *,
             dt_min: int = 5, n_substeps: int | None = None) -> Trajectory:
    u = np.asarray(u_series, dtype=float)
    c = np.asarray(cho_series, dtype=float)
    if u.shape != c.shape or u.ndim != 1:
        raise ValueError("u_series and cho_series must be 1-D and equal length")
    n = u.shape[0]
    out = np.empty((5, n))
    t_end = np.empty(n, dtype=np.int64)
    s = state
    for i in range(n):
        s = step_interval(s, params, dt_min=dt_min, u_U=float(u[i]), cho_g=float(c[i]),
                          n_substeps=n_substeps)
        out[:, i] = (s.G, s.IG, s.X, s.Ip, s.Qgut)
        t_end[i] = s.t_min
    return Trajectory(t_end, out[0], out[1], out[2], out[3], out[4], s)
