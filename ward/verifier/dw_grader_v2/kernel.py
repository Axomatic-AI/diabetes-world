"""V2 scoring kernel: exact time means over linear glucose segments, then lagged memory.

Pure NumPy/SciPy; no I/O and no simulator import.

Each five-minute segment is linear in time, so a time mean equals a mean over the glucose values
between its end points. A segment is split at low_edge and high_edge; every piece's mean is taken
in closed form, or by 8-point Gauss-Legendre when the piece is narrower than 1 mg/dL (where a
closed-form difference loses digits), and the pieces are weighted by their share of the segment.
"""
import numpy as np
from scipy.signal import lfilter
from scipy.special import erf, erfc

from .config import PRIMARY, V2Config

_NARROW = 1.0                  # mg/dL
_CHUNK = 1 << 19               # intervals integrated at once, to bound memory
_UNITS_FLOOR = 35.0            # the units heuristic: see looks_mmol
_DAY_INTERVALS = 288           # shorter segments can legitimately sit at or below the floor
MMOL_MESSAGE = (f"units check failed (fewer than 5% of values above {_UNITS_FLOOR:g}): looks like mmol/L; "
                'multiply by 18.016 or pass mg/dL (declare units="mg/dL" if these already are)')
MAX_ABS_GLUCOSE = 1e12         # mg/dL; larger is refused so that squares and widths cannot overflow


def _rule(order):
    x, w = np.polynomial.legendre.leggauss(order)
    return (x + 1.0) / 2.0, w / 2.0          # nodes and weights for a mean over [0, 1]


_GL8 = _rule(8)
_GL16 = _rule(16)


def _quad_mean(f, lo, width, rule):
    total = 0.0
    for node, weight in zip(*rule):
        total = total + weight * f(lo + node * width)
    return total


def _gauss_integral(lo, hi, k, c):
    """Integral of exp(-k (g-c)^2) over [lo, hi], k > 0."""
    root = np.sqrt(k)
    a, b = (lo - c) * root, (hi - c) * root
    diff = np.where(a >= 0, erfc(a) - erfc(b),
                    np.where(b <= 0, erfc(-b) - erfc(-a), erf(b) - erf(a)))
    return np.sqrt(np.pi) / (2.0 * root) * diff


def _centre_k(cfg):
    return cfg.eps / cfg.centre_scale ** 2


def _centre(g, cfg):
    return np.exp(-_centre_k(cfg) * (g - cfg.centre) ** 2)


def _middle_mean(lo, hi, cfg):
    """Mean of the centre term over a piece inside [low_edge, high_edge]."""
    k = _centre_k(cfg)
    width = hi - lo
    if k == 0:
        return np.ones_like(width)
    out = np.empty_like(width)
    narrow = width < _NARROW
    out[narrow] = _quad_mean(lambda g: _centre(g, cfg), lo[narrow], width[narrow], _GL8)
    wide = ~narrow
    out[wide] = _gauss_integral(lo[wide], hi[wide], k, cfg.centre) / width[wide]
    return out


def _tail_means(lo, hi, edge, scale, cfg):
    """(mean of centre*tail, mean of 1-tail) over pieces lying beyond one edge."""
    width = hi - lo
    base = np.empty_like(width)
    severity = np.empty_like(width)
    narrow = width < _NARROW
    wide = ~narrow
    n_lo, n_w = lo[narrow], width[narrow]
    w_lo, w_hi, w_w = lo[wide], hi[wide], width[wide]
    k = _centre_k(cfg)

    if cfg.tail == "gauss":
        a = np.log(2.0) / scale ** 2
        base[narrow] = _quad_mean(
            lambda g: _centre(g, cfg) * np.exp(-a * (g - edge) ** 2), n_lo, n_w, _GL8)
        severity[narrow] = _quad_mean(
            lambda g: -np.expm1(-a * (g - edge) ** 2), n_lo, n_w, _GL8)
        # centre*tail is one Gaussian: complete the square.
        total = k + a
        mean_at = (cfg.centre * k + edge * a) / total
        height = np.exp(-k * a / total * (cfg.centre - edge) ** 2)
        base[wide] = height * _gauss_integral(w_lo, w_hi, total, mean_at) / w_w
        severity[wide] = 1.0 - _gauss_integral(w_lo, w_hi, a, edge) / w_w
        return base, severity

    def tail(g):
        return 1.0 / (1.0 + ((g - edge) / scale) ** 2)

    base[narrow] = _quad_mean(lambda g: _centre(g, cfg) * tail(g), n_lo, n_w, _GL8)
    severity[narrow] = _quad_mean(
        lambda g: ((g - edge) / scale) ** 2 * tail(g), n_lo, n_w, _GL8)
    # atan(z1) - atan(z0) written as one arctan2: no cancellation (z0, z1 share a sign).
    z0, z1 = (w_lo - edge) / scale, (w_hi - edge) / scale
    tail_mean = np.arctan2(z1 - z0, 1.0 + z0 * z1) * scale / w_w
    severity[wide] = 1.0 - tail_mean
    if k == 0:
        base[wide] = tail_mean
        return base, severity
    # centre*tail has no elementary antiderivative: 16-point Gauss-Legendre on panels no wider
    # than the tail scale, which keeps the integrand's poles (edge +- i*scale) far away.
    panels = np.ceil(w_w / scale).astype(np.int64)
    values = np.empty_like(w_w)
    for count in np.unique(panels):
        pick = panels == count
        start, step = w_lo[pick], w_w[pick] / count
        acc = 0.0
        for i in range(int(count)):
            acc = acc + _quad_mean(lambda g: _centre(g, cfg) * tail(g),
                                   start + i * step, step, _GL16)
        values[pick] = acc / count
    base[wide] = values
    return base, severity


def _terms(g0, g1, cfg):
    """Time means for segments given as 1-D arrays of start and end values."""
    lo, hi = np.minimum(g0, g1), np.maximum(g0, g1)
    width = hi - lo
    flat = width == 0
    denom = np.where(flat, 1.0, width)
    b = np.zeros_like(lo)
    xl = np.zeros_like(lo)
    xh = np.zeros_like(lo)

    # (piece start, piece end, membership of a constant segment sitting at lo)
    for side, edge, scale, x, start, end, point in (
            ("low", cfg.low_edge, cfg.low_scale, xl,
             lo, np.minimum(hi, cfg.low_edge), lo < cfg.low_edge),
            ("high", cfg.high_edge, cfg.high_scale, xh,
             np.maximum(lo, cfg.high_edge), hi, lo > cfg.high_edge)):
        idx = np.nonzero(np.where(flat, point, end > start))[0]
        if idx.size:
            s, e = start[idx], end[idx]
            share = np.where(flat[idx], 1.0, (e - s) / denom[idx])
            base, severity = _tail_means(s, e, edge, scale, cfg)
            b[idx] += share * base
            x[idx] = share * severity

    start, end = np.maximum(lo, cfg.low_edge), np.minimum(hi, cfg.high_edge)
    idx = np.nonzero(np.where(flat, (lo >= cfg.low_edge) & (lo <= cfg.high_edge), end > start))[0]
    if idx.size:
        s, e = start[idx], end[idx]
        share = np.where(flat[idx], 1.0, (e - s) / denom[idx])
        b[idx] += share * _middle_mean(s, e, cfg)

    return np.clip(b, 0.0, 1.0), np.clip(xl, 0.0, 1.0), np.clip(xh, 0.0, 1.0)


def real_mgdl(G):
    """Float64 array of real, finite, unmasked values of accepted magnitude; batch and stream share it."""
    if np.ma.isMaskedArray(G) and np.ma.is_masked(G):
        raise ValueError("glucose boundaries contain masked (missing) values")
    raw = np.asarray(G)
    if raw.dtype.kind not in "fiu":
        raise ValueError(f"glucose boundaries must be real numbers in mg/dL, got dtype {raw.dtype}")
    g = raw.astype(np.float64, copy=False)
    if not np.isfinite(g).all():
        raise ValueError("glucose boundaries contain nonfinite values")
    if (np.abs(g) > MAX_ABS_GLUCOSE).any():
        raise ValueError(f"glucose boundaries exceed the accepted magnitude {MAX_ABS_GLUCOSE:g} mg/dL")
    return g


def mostly_low(n_above, n):
    """True when fewer than 5% of n values are above the floor (the 95th percentile is at or below it)."""
    return 20 * n_above < n


def looks_mmol(n_above, n):
    """Heuristic for undeclared units: nothing above the floor, or, for more than a day, mostly_low."""
    return (n_above == 0) | ((n > _DAY_INTERVALS) & mostly_low(n_above, n))


def units_check_wanted(check_units: bool, units: str | None) -> bool:
    """An explicit declaration always wins over the heuristic. Nothing is converted."""
    if units is None:
        return check_units
    if units != "mg/dL":
        raise ValueError(f'units must be "mg/dL" (multiply mmol/L by 18.016), got {units!r}')
    return False


def _as_glucose(G):
    g = real_mgdl(G)
    if g.ndim < 1 or g.shape[-1] < 2 or g.size == 0:
        raise ValueError(f"need at least two boundaries on the last axis, got shape {g.shape}")
    if (g <= 0).any():
        raise ValueError("glucose boundaries must be positive mg/dL values")
    return g


def interval_terms(G, cfg: V2Config = PRIMARY):
    """G[..., n+1] boundaries in mg/dL -> (B, XL, XH), each [..., n] time means per segment."""
    g = _as_glucose(G)
    shape = g.shape[:-1] + (g.shape[-1] - 1,)
    g0, g1 = g[..., :-1].ravel(), g[..., 1:].ravel()
    out = tuple(np.empty(g0.size) for _ in range(3))
    for at in range(0, g0.size, _CHUNK):
        piece = slice(at, at + _CHUNK)
        for target, values in zip(out, _terms(g0[piece], g1[piece], cfg)):
            target[piece] = values
    return tuple(a.reshape(shape) for a in out)


def _memory(x, rho, m0):
    """(memory before each interval, memory after the last); M(j) = rho M(j-1) + (1-rho) X(j)."""
    initial = np.broadcast_to(np.asarray(m0, dtype=np.float64), x.shape[:-1])[..., None]
    if not (np.isfinite(initial).all() and (initial >= 0).all() and (initial <= 1).all()):
        raise ValueError("initial memory must lie in [0, 1]")
    if x.shape[-1] == 0:
        return x.copy(), initial[..., 0].copy()
    after, _ = lfilter([1.0 - rho], [1.0, -rho], x, axis=-1, zi=rho * initial)
    before = np.concatenate([initial, after[..., :-1]], axis=-1)
    return before, after[..., -1].copy()


def utilities(B, XL, XH, cfg: V2Config = PRIMARY, mL0=0.0, mH0=0.0):
    """(U, mL_end, mH_end) with one-step-lag memory, never reset inside the arrays given.

    To continue a course, pass the returned memories back as mL0, mH0.
    """
    B, XL, XH = (np.asarray(a, dtype=np.float64) for a in (B, XL, XH))
    if not (B.shape == XL.shape == XH.shape) or B.ndim < 1:
        raise ValueError(f"B, XL, XH must share one shape, got {B.shape}, {XL.shape}, {XH.shape}")
    if not all(np.isfinite(a).all() for a in (B, XL, XH)):
        raise ValueError("interval terms contain nonfinite values")
    before_L, end_L = _memory(XL, np.exp(-cfg.step_min / cfg.tau_L), mL0)
    before_H, end_H = _memory(XH, np.exp(-cfg.step_min / cfg.tau_H), mH0)
    U = B * np.exp(-(cfg.lam_L * XL * before_L + cfg.lam_H * XH * before_H))
    if B.ndim == 1:
        end_L, end_H = float(end_L), float(end_H)
    return U, end_L, end_H


def _block_means(values, cfg):
    return values.reshape(*values.shape[:-1], cfg.n_blocks, cfg.block_intervals).mean(axis=-1)


def score_episode(G, cfg: V2Config = PRIMARY, *, check_units: bool = True, units: str | None = None):
    """Score complete courses G[4033] or G[n, 4033] (initial G0, then 4,032 endpoints).

    Returns U, r (28 block means), J, C = 1-J, B, XL, XH and J_nomem (lambda = 0, same B).
    """
    g = _as_glucose(G)
    expected = cfg.n_intervals + 1
    if g.ndim not in (1, 2) or g.shape[-1] != expected:
        raise ValueError(f"need shape ({expected},) or (n, {expected}) for complete episodes, "
                         f"got {g.shape}")
    if units_check_wanted(check_units, units) and np.any(looks_mmol((g > _UNITS_FLOOR).sum(axis=-1), g.shape[-1])):
        raise ValueError(MMOL_MESSAGE)
    B, XL, XH = interval_terms(g, cfg)
    U, _, _ = utilities(B, XL, XH, cfg)
    r = _block_means(U, cfg)
    J = r.mean(axis=-1)
    J_nomem = _block_means(B, cfg).mean(axis=-1)
    if g.ndim == 1:
        J, J_nomem = float(J), float(J_nomem)
    return {"U": U, "r": r, "J": J, "C": 1.0 - J, "B": B, "XL": XL, "XH": XH, "J_nomem": J_nomem}
