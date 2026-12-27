"""Plan geometry. All plan coordinates are normalised to the image: x in 0..1 of its width, y in 0..1 of its height.

Physical units exist only after calibration (`plan_width_m`, the real width of the whole plan image in metres).
Nothing here invents architectural dimensions: without calibration, physical values are None.
"""
from __future__ import annotations

import math

# The aspect is supplied by the stored image. No house dimensions in source code.


def point_in_polygon(x: float, y: float, polygon: list[list[float]]) -> bool:
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def polygon_area_norm(polygon: list[list[float]]) -> float:
    """Shoelace area in normalised units (fraction of the image area)."""
    area = 0.0
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def plan_size_m(plan_width_m: float | None, aspect: float | None) -> tuple[float, float] | None:
    if not plan_width_m or not aspect:
        return None
    return plan_width_m, plan_width_m * aspect


def physical_xy(x: float | None, y: float | None, plan_width_m: float | None, aspect: float | None) -> tuple[float | None, float | None]:
    size = plan_size_m(plan_width_m, aspect)
    if size is None or x is None or y is None:
        return None, None
    return round(x * size[0], 3), round(y * size[1], 3)


def room_area_calculated(polygon: list[list[float]] | None, plan_width_m: float | None, aspect: float | None) -> float | None:
    size = plan_size_m(plan_width_m, aspect)
    if not polygon or size is None:
        return None
    return round(polygon_area_norm(polygon) * size[0] * size[1], 2)


def width_from_calibration(p1: tuple[float, float], p2: tuple[float, float], known_m: float, aspect: float) -> float:
    """Plan width in metres from two normalised points and their real distance in metres."""
    dx = p2[0] - p1[0]
    dy = (p2[1] - p1[1]) * aspect  # distance in units of plan width
    units = math.hypot(dx, dy)
    if units <= 1e-6:
        raise ValueError("calibration points must differ")
    return known_m / units
