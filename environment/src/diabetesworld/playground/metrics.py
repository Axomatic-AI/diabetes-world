"""Sensor-glucose outcomes on the sensor readings. Fractions are unrounded; None is 'no value'."""
from __future__ import annotations

import math
from typing import Optional, Sequence

from diabetesworld.playground.schemas import Delta, Metrics, Pair

Series = Sequence[Optional[float]]
STEP_MIN = 5


def _finite(series: Series) -> list[float]:
    return [g for g in series if g is not None and math.isfinite(g)]


def metrics(series: Series, t_start_min: int) -> Metrics:
    g, scheduled = _finite(series), len(series)
    n = len(g)
    base = dict(t_start_min=t_start_min, t_end_min=t_start_min + STEP_MIN * scheduled, scheduled=scheduled, valid=n,
                coverage=n / scheduled if scheduled else 0.0)
    if n == 0:
        return Metrics(**base)
    return Metrics(**base, tir=sum(70 <= x <= 180 for x in g) / n, tbr70=sum(x < 70 for x in g) / n,
                   tbr54=sum(x < 54 for x in g) / n, tar180=sum(x > 180 for x in g) / n,
                   mean=math.fsum(g) / n, min=min(g), max=max(g))


def pair(label_a: str, a: Series, label_b: str, b: Series, t_start_min: int) -> Pair:
    """Both sides restricted to slots where both are finite; differences are B minus A in percentage points."""
    if len(a) != len(b):
        raise ValueError("paired series differ in length")
    keep = [x is not None and y is not None and math.isfinite(x) and math.isfinite(y) for x, y in zip(a, b)]
    ma = metrics([x if k else None for x, k in zip(a, keep)], t_start_min)
    mb = metrics([y if k else None for y, k in zip(b, keep)], t_start_min)
    first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    n = sum(keep)
    delta = None if n == 0 else Delta(**{k: 100 * (getattr(mb, k) - getattr(ma, k))
                                         for k in ("tir", "tbr70", "tbr54", "tar180")})
    return Pair(a=label_a, b=label_b, scheduled=len(a), common_valid=n, common_coverage=ma.coverage,
                a_common=ma if n else None, b_common=mb if n else None, delta_pp=delta, identical=first is None,
                first_difference_t_min=None if first is None else t_start_min + STEP_MIN * first)


def verdict(p: Pair) -> Optional[str]:
    """Declared rule for a cohort unit, B versus A on common timestamps."""
    if p.identical:
        return "identical"
    d = p.delta_pp
    if d is None:
        return None
    if d.tir > 0 and d.tbr70 <= 0 and d.tbr54 <= 0:
        return "higher_tir_no_more_lows"
    if d.tir < 0 and d.tbr70 >= 0 and d.tbr54 >= 0:
        return "lower_tir_no_fewer_lows"
    return "trade_off"
