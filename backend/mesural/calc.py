"""Thermal calculations.

Dew point uses the Magnus formula (Alduchov & Eskridge 1996 constants):
    gamma = ln(RH/100) + b*T / (c + T)
    Td    = c*gamma / (b - gamma)
with b = 17.62, c = 243.12 °C, valid roughly for -45 °C .. 60 °C.
See docs/thermal-calculations.md.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

MAGNUS_B = 17.62
MAGNUS_C = 243.12


def dew_point(temp_c: float, rh: float) -> float | None:
    if rh <= 0 or rh > 100 or not math.isfinite(temp_c):
        return None
    gamma = math.log(rh / 100.0) + MAGNUS_B * temp_c / (MAGNUS_C + temp_c)
    return MAGNUS_C * gamma / (MAGNUS_B - gamma)


def cooling_rate_per_hour(points: list[tuple[float, float]]) -> float | None:
    """Least-squares slope in °C/h. points = [(epoch_seconds, temp_c)]."""
    n = len(points)
    if n < 3:
        return None
    t0 = points[0][0]
    xs = [(p[0] - t0) / 3600.0 for p in points]
    ys = [p[1] for p in points]
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def time_to_drop(series: list[tuple[float, float]], degrees: float) -> float | None:
    """Seconds from the first reading until the temperature first falls by `degrees`."""
    if not series:
        return None
    start_t, start_v = series[0]
    for t, v in series:
        if start_v - v >= degrees:
            return t - start_t
    return None


@dataclass(frozen=True)
class CondensationRisk:
    surface_temp_c: float
    dew_point_c: float
    margin_c: float
    level: str  # "none" | "watch" | "possible"
    note: str


def condensation_risk(surface_c: float, air_c: float, rh: float) -> CondensationRisk | None:
    td = dew_point(air_c, rh)
    if td is None:
        return None
    margin = surface_c - td
    if margin <= 0:
        level = "possible"
    elif margin <= 2:
        level = "watch"
    else:
        level = "none"
    return CondensationRisk(
        round(surface_c, 2), round(td, 2), round(margin, 2), level,
        "Indici, no diagnòstic: superfície per sota o prop del punt de rosada ambiental.",
    )
