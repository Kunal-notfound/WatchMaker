"""Normalised planar outlines for non-circular watch cases.

The mesh kernel can revolve a circular profile, but many real cases are not
circles: the Nautilus uses a rounded porthole/cushion silhouette and the Royal
Oak an octagon with softened corners.  This module owns the small amount of
geometry that turns a named silhouette into a deterministic set of unit-radius
points.  A point is normalised so ``max(hypot(x, y)) == 1``; callers scale it by
the case radius.

Everything here is a *presentation* outline.  It is not a licensed drawing and
does not claim to be a manufacturer's exact cadastral profile.
"""

from __future__ import annotations

import math
from typing import Iterable

Point = tuple[float, float]

TAU = 2.0 * math.pi


def _normalise(points: Iterable[Point]) -> list[Point]:
    values = [(float(x), float(y)) for x, y in points]
    if not values:
        return []
    scale = max(math.hypot(x, y) for x, y in values)
    if not math.isfinite(scale) or scale <= 1e-9:
        return []
    return [(round(x / scale, 8), round(y / scale, 8)) for x, y in values]


def circle(count: int = 96) -> list[Point]:
    count = max(8, int(count))
    return [(math.cos(TAU * index / count), math.sin(TAU * index / count))
            for index in range(count)]


def superellipse(rx: float = 1.0, ry: float = 1.0, exponent: float = 3.0,
                 count: int = 96) -> list[Point]:
    """A squircle/cushion family: |x/rx|^p + |y/ry|^p = 1."""
    count = max(8, int(count))
    power = 2.0 / max(1e-3, float(exponent))
    points: list[Point] = []
    for index in range(count):
        angle = TAU * index / count
        cosine, sine = math.cos(angle), math.sin(angle)
        x = float(rx) * math.copysign(abs(cosine) ** power, cosine)
        y = float(ry) * math.copysign(abs(sine) ** power, sine)
        points.append((x, y))
    return _normalise(points)


def _rounded_polygon(vertices: list[Point], radius: float,
                     steps: int = 4) -> list[Point]:
    """Replace every polygon corner with a small quadratic arc."""
    count = len(vertices)
    radius = max(0.0, float(radius))
    steps = max(1, int(steps))
    out: list[Point] = []
    for index, vertex in enumerate(vertices):
        previous = vertices[(index - 1) % count]
        following = vertices[(index + 1) % count]
        a = _towards(vertex, previous, radius)
        b = _towards(vertex, following, radius)
        if a == vertex and b == vertex:
            out.append(vertex)
            continue
        out.append(a)
        for step in range(1, steps):
            t = step / steps
            # Quadratic Bezier: (1-t)^2 A + 2(1-t)t V + t^2 B.
            x = ((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * vertex[0]
                 + t ** 2 * b[0])
            y = ((1 - t) ** 2 * a[1] + 2 * (1 - t) * t * vertex[1]
                 + t ** 2 * b[1])
            out.append((x, y))
        out.append(b)
    return _normalise(out)


def _towards(start: Point, target: Point, distance: float) -> Point:
    dx, dy = target[0] - start[0], target[1] - start[1]
    length = math.hypot(dx, dy)
    if length <= 1e-12:
        return start
    step = min(distance, length / 2.0)
    return (start[0] + dx / length * step, start[1] + dy / length * step)


def regular_polygon(sides: int, *, rotation_deg: float = 0.0,
                    corner_radius: float = 0.0,
                    corner_steps: int = 4) -> list[Point]:
    sides = max(3, min(32, int(sides)))
    vertices: list[Point] = []
    for index in range(sides):
        angle = math.radians(rotation_deg) + TAU * index / sides
        vertices.append((math.cos(angle), math.sin(angle)))
    if corner_radius > 0:
        return _rounded_polygon(vertices, corner_radius, corner_steps)
    return _normalise(vertices)


def nautilus_outline() -> list[Point]:
    """The 5711's rounded porthole silhouette.

    The real case is neither a circle nor a rectangle: the flanks are broad,
    the top and bottom are gently domed, and the corners are generous.  A
    superellipse with a porthole-like exponent captures that family without
    pretending to be a mould drawing.
    """
    return superellipse(rx=1.0, ry=0.955, exponent=3.25, count=96)


def royal_oak_outline() -> list[Point]:
    """An octagon with softened corners, used by the 15500 bezel/case."""
    return regular_polygon(8, rotation_deg=22.5, corner_radius=0.075,
                           corner_steps=5)


def cushion_outline() -> list[Point]:
    return superellipse(rx=1.0, ry=0.96, exponent=2.8, count=96)


def tonneau_outline() -> list[Point]:
    """A barrel/tonneau plan with a longer vertical axis."""
    points = superellipse(rx=0.86, ry=1.0, exponent=2.6, count=96)
    # Widen the waist slightly so the flanks read as a barrel rather than an
    # ellipse.  A small, symmetric x gain near |y| < 0.55 is enough.
    out = []
    for x, y in points:
        gain = 1.0 + 0.08 * max(0.0, 1.0 - (abs(y) / 0.55) ** 2)
        out.append((x * gain, y))
    return _normalise(out)


NAMED = {
    "circle": circle,
    "round": circle,
    "cushion": cushion_outline,
    "nautilus": nautilus_outline,
    "octagon": royal_oak_outline,
    "royal-oak": royal_oak_outline,
    "royal_oak": royal_oak_outline,
    "tonneau": tonneau_outline,
    "square": lambda: regular_polygon(4, rotation_deg=45.0,
                                      corner_radius=0.10, corner_steps=4),
    "rectangle": lambda: superellipse(rx=1.0, ry=0.78, exponent=5.0,
                                      count=96),
}


def named(name: str, count: int | None = None) -> list[Point]:
    key = str(name or "").strip().lower().replace(" ", "-")
    factory = NAMED.get(key)
    if factory is None:
        raise KeyError(f"unknown case outline {name!r}")
    points = list(factory())
    if count and len(points) != count:
        points = resample(points, count)
    return points


def resample(points: list[Point], count: int) -> list[Point]:
    """Resample a closed polygon to a fixed point count by arc length.

    The contour's existing scale is preserved: callers may have normalised it
    so that a particular axis (not necessarily the longest radius) equals one.
    """
    count = max(8, int(count))
    if not points:
        return circle(count)
    closed = list(points) + [points[0]]
    lengths = [0.0]
    for index in range(len(closed) - 1):
        x0, y0 = closed[index]
        x1, y1 = closed[index + 1]
        lengths.append(lengths[-1] + math.hypot(x1 - x0, y1 - y0))
    total = lengths[-1]
    if total <= 1e-12:
        return circle(count)
    out: list[Point] = []
    cursor = 0
    for index in range(count):
        target = total * index / count
        while cursor < len(lengths) - 2 and lengths[cursor + 1] < target:
            cursor += 1
        span = max(1e-12, lengths[cursor + 1] - lengths[cursor])
        t = (target - lengths[cursor]) / span
        x0, y0 = closed[cursor]
        x1, y1 = closed[cursor + 1]
        out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    return out


def scaled(points: list[Point], radius: float) -> list[Point]:
    factor = float(radius)
    return [(x * factor, y * factor) for x, y in points]


def radius_at(points: list[Point], angle_deg: float) -> float:
    """Distance from the origin to a closed star-shaped outline at an angle.

    The ray/segment intersection is exact for the polyline.  If a numerically
    degenerate outline is supplied, the furthest vertex is a safe fallback.
    """
    if not points:
        return 1.0
    angle = math.radians(float(angle_deg))
    dx, dy = math.cos(angle), math.sin(angle)
    best = 0.0
    count = len(points)
    for index in range(count):
        ax, ay = points[index]
        bx, by = points[(index + 1) % count]
        ex, ey = bx - ax, by - ay
        denominator = dx * ey - dy * ex
        if abs(denominator) <= 1e-12:
            continue
        # Solve t * d = a + u * e.
        u = (ax * dy - ay * dx) / denominator
        if u < -1e-9 or u > 1.0 + 1e-9:
            continue
        if abs(dx) >= abs(dy) and abs(dx) > 1e-12:
            t = (ax + ex * u) / dx
        elif abs(dy) > 1e-12:
            t = (ay + ey * u) / dy
        else:
            continue
        if t >= 0:
            best = max(best, t)
    if best <= 1e-9:
        best = max(math.hypot(x, y) for x, y in points)
    return best


def outline_from_radii(radii: list[float], *,
                       count: int = 96) -> list[Point]:
    """Build a closed outline from a measured radius/angle profile."""
    if not radii:
        return circle(count)
    values = [max(1e-6, float(value)) for value in radii]
    if len(values) != count:
        values = _resample_values(values, count)
    points = []
    for index, radius in enumerate(values):
        angle = TAU * index / count
        points.append((radius * math.cos(angle), radius * math.sin(angle)))
    return _normalise(points)


def _resample_values(values: list[float], count: int) -> list[float]:
    count = max(8, int(count))
    if not values:
        return [1.0] * count
    out = []
    for index in range(count):
        position = index * len(values) / count
        left = int(math.floor(position)) % len(values)
        right = (left + 1) % len(values)
        t = position - math.floor(position)
        out.append(values[left] * (1 - t) + values[right] * t)
    return out


def smooth_radii(values: list[float], window: int = 5) -> list[float]:
    """Circular moving average, used to suppress hand/lug spikes."""
    if not values:
        return []
    window = max(1, int(window))
    half = window // 2
    count = len(values)
    out = []
    for index in range(count):
        sample = [values[(index + offset) % count]
                  for offset in range(-half, half + 1)]
        out.append(sum(sample) / len(sample))
    return out


def shape_metrics(points: list[Point]) -> dict:
    """Compact descriptors used by the image classifier."""
    count = len(points)
    radii = [math.hypot(x, y) for x, y in points]
    mean = sum(radii) / max(1, count)
    variance = sum((value - mean) ** 2 for value in radii) / max(1, count)
    cv = math.sqrt(max(0.0, variance)) / max(1e-9, mean)
    min_x = min(x for x, _ in points) if points else 0.0
    max_x = max(x for x, _ in points) if points else 0.0
    min_y = min(y for _, y in points) if points else 0.0
    max_y = max(y for _, y in points) if points else 0.0
    return {
        "points": count,
        "radius_cv": round(cv, 5),
        "width": round(max_x - min_x, 5),
        "height": round(max_y - min_y, 5),
        "aspect": round((max_x - min_x) / max(1e-9, max_y - min_y), 4),
        "min_radius": round(min(radii) if radii else 0.0, 5),
        "max_radius": round(max(radii) if radii else 0.0, 5),
    }
