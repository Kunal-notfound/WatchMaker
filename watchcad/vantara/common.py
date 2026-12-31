"""Shared palette, provenance helpers and 3-D mesh construction primitives."""

from __future__ import annotations

import math

from .. import mesh as M

QUALITY = {"low": 0.45, "medium": 0.75, "high": 1.0, "ultra": 1.35}

SCULPT_METHOD = "reference_guided_3d_sculpt"

# Visual-only presentation palette sampled by eye from public product imagery.
COLORS = {
    "skin": "#b97a4e", "skin_dark": "#8f5732", "skin_light": "#d39a6a",
    "shirt": "#1e86d8", "shirt_dark": "#1562a2", "shirt_light": "#45a8ea",
    "pattern": "#f2dd55", "pattern_accent": "#90d95c", "pattern_cream": "#f4f6dc",
    "button": "#f3efe2", "hair": "#14110e", "hair_hi": "#2e2620",
    "beard": "#1a1512", "eyebrow": "#181310",
    "eye_white": "#f2ebe0", "iris": "#4a2e1b", "pupil": "#0e0a08",
    "teeth": "#f7f4ea", "mouth": "#491f1b", "tongue": "#b95852",
    "trouser": "#5a3320", "trouser_hi": "#74452a",
    "shoe": "#3a2216", "sole": "#1a120d",
    "gold": "#c9993f", "gold_light": "#e8c66a", "gold_dark": "#8f6624",
    "gold_deep": "#5e4216",
    "rose_gold": "#c58a6b", "rose_gold_light": "#dba98c",
    "rose_gold_dark": "#8f5a42",
    "plinth": "#0b0d10", "cushion": "#123039", "cushion_dark": "#0b1e25",
    "tiger_white": "#f5f3ec", "tiger_shade": "#d9d8d2",
    "tiger_dark": "#17181b", "tiger_eye": "#3fa8e8",
    "tiger_eye_dark": "#14222d", "tiger_nose": "#e48a9a",
    "tiger_muzzle": "#fbfaf5", "tiger_mouth": "#3b1719",
    "tiger_tongue": "#c65c65",
    "lion_tan": "#d69a4a", "lion_light": "#edc078", "lion_mid": "#b67a34",
    "lion_dark": "#3b2415", "lion_hi": "#6f4728", "lion_claw": "#141210",
    "lion_nose": "#3a2214", "lion_eye": "#d79a2c", "lion_pupil": "#1a0e06",
    "camo_dark": "#084526", "camo_mid": "#12833f",
    "camo_light": "#23a94a", "camo_bright": "#edf7ee",
    "pave_base": "#c79a45", "pave_stone": "#fbfaf4", "pave_gold": "#e3bd72",
    "pave_dark": "#8d6a30", "gear_dark": "#17191c",
    "key_white": "#f4efe2", "key_black": "#141416",
    "silver": "#d5d8dc",
}

CAMO_PALETTE = (
    ("dark", COLORS["camo_dark"]),
    ("mid", COLORS["camo_mid"]),
    ("light", COLORS["camo_light"]),
    ("bright", COLORS["camo_bright"]),
)

SCULPT_NOTE = (
    "visual-only reference-guided 3-D sculpt built after comparing multiple "
    "public web product images and video frames; references stay local and "
    "are not embedded or UV-mapped; full-volume rounded figures on the lowered "
    "dial stage under the tall domed sapphire; no brand wordmark, logo, "
    "certified gem setting or likeness claim"
)


def seg(base: int, quality: str, minimum: int = 4) -> int:
    raw = max(minimum, int(round(base * QUALITY.get(quality, 1.0))))
    return max(minimum, int(math.ceil(raw / 4.0) * 4) if base >= 16 else raw)


def ring_xy(cx: float, cy: float, rx: float, ry: float, n: int,
            power: float = 1.0) -> list[tuple[float, float]]:
    """CCW superellipse/ellipse ring."""
    pts = []
    for i in range(n):
        a = 2.0 * math.pi * i / n
        c, s = math.cos(a), math.sin(a)
        if power == 1.0:
            pts.append((cx + rx * c, cy + ry * s))
        else:
            pts.append((cx + rx * math.copysign(abs(c) ** power, c),
                        cy + ry * math.copysign(abs(s) ** power, s)))
    return pts


def smooth_path(points: list[tuple[float, float, float]], steps: int = 3) -> list[tuple[float, float, float]]:
    """Centripetal-ish Catmull-Rom sampling of a 3-D control polyline."""
    pts = [tuple(float(c) for c in p) for p in points]
    if len(pts) < 3 or steps <= 1:
        return pts
    out: list[tuple[float, float, float]] = []
    n = len(pts)
    for i in range(n - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(n - 1, i + 2)]
        for k in range(steps):
            t = k / steps
            t2, t3 = t * t, t * t * t
            coord = []
            for axis in range(3):
                coord.append(0.5 * ((2.0 * p1[axis])
                                    + (-p0[axis] + p2[axis]) * t
                                    + (2.0 * p0[axis] - 5.0 * p1[axis]
                                       + 4.0 * p2[axis] - p3[axis]) * t2
                                    + (-p0[axis] + 3.0 * p1[axis]
                                       - 3.0 * p2[axis] + p3[axis]) * t3))
            out.append((coord[0], coord[1], coord[2]))
    out.append(pts[-1])
    return out


def _interp_values(values: list[float], steps: int) -> list[float]:
    out: list[float] = []
    for i in range(len(values) - 1):
        for k in range(steps):
            out.append(values[i] + (values[i + 1] - values[i]) * k / steps)
    out.append(values[-1])
    return out


def ellipsoid(cx: float, cy: float, cz: float, rx: float, ry: float, rz: float,
              seg_u: int = 12, rings: int = 6, rot_deg: float = 0.0) -> M.Mesh:
    """Closed UV ellipsoid with single-vertex poles and coherent winding."""
    seg_u = max(6, int(seg_u))
    rings = max(4, int(rings))
    verts: list[tuple[float, float, float]] = [(cx, cy, cz - rz)]
    ring_ids: list[list[int]] = []
    for k in range(1, rings):
        lat = -math.pi / 2.0 + math.pi * k / rings
        cl, sl = math.cos(lat), math.sin(lat)
        ids = []
        for j in range(seg_u):
            phi = 2.0 * math.pi * j / seg_u
            x = rx * cl * math.cos(phi)
            y = ry * cl * math.sin(phi)
            if rot_deg:
                a = math.radians(rot_deg)
                x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
            ids.append(len(verts))
            verts.append((cx + x, cy + y, cz + rz * sl))
        ring_ids.append(ids)
    top = len(verts)
    verts.append((cx, cy, cz + rz))
    faces: list[tuple[int, int, int]] = []
    first = ring_ids[0]
    for j in range(seg_u):
        nxt = (j + 1) % seg_u
        faces.append((0, first[nxt], first[j]))
    for lower, upper in zip(ring_ids, ring_ids[1:]):
        for j in range(seg_u):
            nxt = (j + 1) % seg_u
            faces.append((lower[j], lower[nxt], upper[nxt]))
            faces.append((lower[j], upper[nxt], upper[j]))
    last = ring_ids[-1]
    for j in range(seg_u):
        nxt = (j + 1) % seg_u
        faces.append((top, last[j], last[nxt]))
    return M.ensure_outward(M.Mesh("ellipsoid", verts, faces))


def oriented_ellipsoid(cx: float, cy: float, cz: float,
                       rx: float, ry: float, rz: float,
                       rx_deg: float = 0.0, ry_deg: float = 0.0,
                       rz_deg: float = 0.0, seg_u: int = 10,
                       rings: int = 6) -> M.Mesh:
    m = ellipsoid(0.0, 0.0, 0.0, rx, ry, rz, seg_u=seg_u, rings=rings)
    if rx_deg:
        m.rotated("x", rx_deg)
    if ry_deg:
        m.rotated("y", ry_deg)
    if rz_deg:
        m.rotated("z", rz_deg)
    m.translated(cx, cy, cz)
    return m


def _signed_area(poly: list[tuple[float, float]]) -> float:
    area = 0.0
    for i, (x0, y0) in enumerate(poly):
        x1, y1 = poly[(i + 1) % len(poly)]
        area += x0 * y1 - x1 * y0
    return area / 2.0


def clean_poly(poly: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in poly:
        q = (float(p[0]), float(p[1]))
        if not out or math.hypot(q[0] - out[-1][0], q[1] - out[-1][1]) > 1e-8:
            out.append(q)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= 1e-8:
        out.pop()
    changed = True
    while changed and len(out) > 3:
        changed = False
        cleaned = []
        n = len(out)
        for i in range(n):
            a, b, c = out[i - 1], out[i], out[(i + 1) % n]
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            if (abs(cross) <= 1e-10 and math.hypot(c[0] - b[0], c[1] - b[1]) > 0
                    and (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) >= -1e-10):
                changed = True
            else:
                cleaned.append(b)
        out = cleaned
    if len(out) >= 3 and _signed_area(out) < 0:
        out.reverse()
    return out


def triangulate(poly: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    """Ear-clipping triangulation for a simple CCW polygon."""
    n = len(poly)
    if n < 3:
        return []
    idx = list(range(n))

    def cross(a, b, c):
        return ((b[0] - a[0]) * (c[1] - a[1])
                - (b[1] - a[1]) * (c[0] - a[0]))

    def inside(p, a, b, c):
        d1 = cross(a, b, p)
        d2 = cross(b, c, p)
        d3 = cross(c, a, p)
        return d1 >= -1e-10 and d2 >= -1e-10 and d3 >= -1e-10

    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(idx) > 3 and guard < n * n * 2:
        guard += 1
        clipped = False
        m = len(idx)
        for k in range(m):
            ia, ib, ic = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = poly[ia], poly[ib], poly[ic]
            if cross(a, b, c) <= 1e-10:
                continue
            blocked = False
            for other in idx:
                if other in (ia, ib, ic):
                    continue
                if inside(poly[other], a, b, c):
                    blocked = True
                    break
            if not blocked:
                tris.append((ia, ib, ic))
                idx.pop(k)
                clipped = True
                break
        if not clipped:
            break
    if len(idx) == 3 and cross(poly[idx[0]], poly[idx[1]], poly[idx[2]]) > 1e-10:
        tris.append((idx[0], idx[1], idx[2]))
    if not tris and n >= 3:
        for i in range(1, n - 1):
            if cross(poly[0], poly[i], poly[i + 1]) > 1e-10:
                tris.append((0, i, i + 1))
    return tris


def extrude_poly(poly: list[tuple[float, float]], z0: float, z1: float) -> M.Mesh:
    """Closed prism from an arbitrary simple 2-D polygon (ear-clipped caps)."""
    pts = clean_poly(poly)
    if len(pts) < 3 or z1 <= z0:
        raise M.MeshValidationError("extrude_poly needs a non-degenerate polygon and z1 > z0")
    tris = triangulate(pts)
    if not tris:
        raise M.MeshValidationError("polygon triangulation failed")
    n = len(pts)
    verts: list[tuple[float, float, float]] = [(x, y, z0) for x, y in pts]
    verts += [(x, y, z1) for x, y in pts]
    faces: list[tuple[int, int, int]] = []
    for a, b, c in tris:
        faces.append((a, c, b))
        faces.append((a + n, b + n, c + n))
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, j + n))
        faces.append((i, j + n, i + n))
    return M.ensure_outward(M.Mesh("extrusion", verts, faces))


def extrude_yz(poly: list[tuple[float, float]], x0: float, x1: float) -> M.Mesh:
    """Closed prism whose simple polygon lives in the (y, z) plane."""
    pts = clean_poly(poly)
    if len(pts) < 3 or x1 <= x0:
        raise M.MeshValidationError("extrude_yz needs a simple polygon and x1 > x0")
    tris = triangulate(pts)
    n = len(pts)
    verts = [(x0, y, z) for y, z in pts] + [(x1, y, z) for y, z in pts]
    faces: list[tuple[int, int, int]] = []
    for a, b, c in tris:
        faces.append((a, c, b))
        faces.append((a + n, b + n, c + n))
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, j + n))
        faces.append((i, j + n, i + n))
    return M.ensure_outward(M.Mesh("yz_extrusion", verts, faces))


def loft_z(rings: list[tuple[float, float, float, float, float, float]],
           segs: int = 16, power: float = 1.0) -> M.Mesh:
    """Closed organic loft through horizontal elliptical rings.

    Each ring is ``(z, cx, cy, rx, ry, rot_deg)`` ordered bottom to top.
    """
    if len(rings) < 2:
        raise M.MeshValidationError("loft_z needs at least two rings")
    segs = max(6, int(segs))
    verts: list[tuple[float, float, float]] = []
    for z, cx, cy, rx, ry, rot_deg in rings:
        pts = ring_xy(0.0, 0.0, rx, ry, segs, power=power)
        a = math.radians(rot_deg)
        ca, sa = math.cos(a), math.sin(a)
        for px, py in pts:
            qx, qy = px * ca - py * sa, px * sa + py * ca
            verts.append((cx + qx, cy + qy, z))
    faces: list[tuple[int, int, int]] = []
    for r in range(len(rings) - 1):
        a0, b0 = r * segs, (r + 1) * segs
        for j in range(segs):
            jn = (j + 1) % segs
            faces.append((a0 + j, a0 + jn, b0 + jn))
            faces.append((a0 + j, b0 + jn, b0 + j))
    z0, cx0, cy0 = rings[0][0], rings[0][1], rings[0][2]
    z1, cx1, cy1 = rings[-1][0], rings[-1][1], rings[-1][2]
    c0 = len(verts)
    verts.append((cx0, cy0, z0))
    c1 = len(verts)
    verts.append((cx1, cy1, z1))
    for j in range(segs):
        jn = (j + 1) % segs
        faces.append((c0, jn, j))
        faces.append((c1, (len(rings) - 1) * segs + j,
                      (len(rings) - 1) * segs + jn))
    return M.ensure_outward(M.Mesh("loft", verts, faces))


def sweep3d(path: list[tuple[float, float, float]],
            half_widths: list[float], half_depths: list[float],
            segs: int = 8, up_hint: tuple[float, float, float] = (0.0, 0.0, 1.0)) -> M.Mesh:
    """Sweep an elliptical section along a genuine 3-D centre-line."""
    pts = [tuple(float(c) for c in p) for p in path]
    if len(pts) < 2:
        raise M.MeshValidationError("sweep3d needs at least two points")
    n = len(pts)
    if len(half_widths) != n or len(half_depths) != n:
        raise M.MeshValidationError("sweep3d radii must match the path")
    segs = max(4, int(segs))
    up = up_hint

    def norm(v):
        length = math.sqrt(sum(c * c for c in v))
        return (v[0] / length, v[1] / length, v[2] / length) if length > 1e-9 else (1.0, 0.0, 0.0)

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1],
                a[2] * b[0] - a[0] * b[2],
                a[0] * b[1] - a[1] * b[0])

    verts: list[tuple[float, float, float]] = []
    for i, p in enumerate(pts):
        prev = pts[max(0, i - 1)]
        nxt = pts[min(n - 1, i + 1)]
        t = norm((nxt[0] - prev[0], nxt[1] - prev[1], nxt[2] - prev[2]))
        a = cross(t, up)
        if math.sqrt(sum(c * c for c in a)) < 1e-5:
            a = cross(t, (1.0, 0.0, 0.0))
        if math.sqrt(sum(c * c for c in a)) < 1e-5:
            a = cross(t, (0.0, 1.0, 0.0))
        a = norm(a)
        b = norm(cross(t, a))
        for j in range(segs):
            phi = 2.0 * math.pi * j / segs
            cw, sw = math.cos(phi) * half_widths[i], math.sin(phi) * half_depths[i]
            verts.append((p[0] + a[0] * cw + b[0] * sw,
                          p[1] + a[1] * cw + b[1] * sw,
                          p[2] + a[2] * cw + b[2] * sw))
    faces: list[tuple[int, int, int]] = []
    for i in range(n - 1):
        a0, b0 = i * segs, (i + 1) * segs
        for j in range(segs):
            jn = (j + 1) % segs
            faces.append((a0 + j, a0 + jn, b0 + jn))
            faces.append((a0 + j, b0 + jn, b0 + j))
    c0 = len(verts)
    verts.append(pts[0])
    c1 = len(verts)
    verts.append(pts[-1])
    for j in range(segs):
        jn = (j + 1) % segs
        faces.append((c0, jn, j))
        faces.append((c1, (n - 1) * segs + j, (n - 1) * segs + jn))
    return M.ensure_outward(M.Mesh("sweep3d", verts, faces))


def sweep_curve(points: list[tuple[float, float, float]],
                widths: list[float], depths: list[float],
                segs: int = 8, steps: int = 3,
                up_hint: tuple[float, float, float] = (0.0, 0.0, 1.0)) -> M.Mesh:
    path = smooth_path(points, steps)
    return sweep3d(path, _interp_values(widths, steps),
                   _interp_values(depths, steps), segs=segs, up_hint=up_hint)


def tube_along(path: list[tuple[float, float]], z_centers: list[float] | float,
               half_widths: list[float], half_heights: list[float],
               segs: int = 10, closed: bool = False) -> M.Mesh:
    """Sweep an elliptical section along a 2-D centre-line with world-Z depth."""
    pts = [p for i, p in enumerate(path)
           if i == 0 or math.hypot(p[0] - path[i - 1][0], p[1] - path[i - 1][1]) > 1e-8]
    if len(pts) < 2:
        raise M.MeshValidationError("tube path needs at least two points")
    n = len(pts)
    if isinstance(z_centers, (int, float)):
        z_centers = [float(z_centers)] * n
    segs = max(4, int(segs))
    verts: list[tuple[float, float, float]] = []
    for i, (x, y) in enumerate(pts):
        if closed:
            px, py = pts[(i - 1) % n]
            nx, ny = pts[(i + 1) % n]
        else:
            px, py = pts[max(0, i - 1)]
            nx, ny = pts[min(n - 1, i + 1)]
        tx, ty = nx - px, ny - py
        length = math.hypot(tx, ty) or 1.0
        tx, ty = tx / length, ty / length
        lnx, lny = -ty, tx
        for j in range(segs):
            phi = 2.0 * math.pi * j / segs
            c, s = math.cos(phi), math.sin(phi)
            verts.append((x + lnx * half_widths[i] * c,
                          y + lny * half_widths[i] * c,
                          z_centers[i] + half_heights[i] * s))
    faces: list[tuple[int, int, int]] = []
    steps = n if closed else n - 1
    for i in range(steps):
        a0 = i * segs
        b0 = ((i + 1) % n) * segs
        for j in range(segs):
            jn = (j + 1) % segs
            a, b = a0 + j, a0 + jn
            d, c = b0 + j, b0 + jn
            faces.append((a, b, c))
            faces.append((a, c, d))
    if not closed:
        c0 = len(verts)
        verts.append((pts[0][0], pts[0][1], z_centers[0]))
        c1 = len(verts)
        verts.append((pts[-1][0], pts[-1][1], z_centers[-1]))
        for j in range(segs):
            jn = (j + 1) % segs
            faces.append((c0, jn, j))
            faces.append((c1, (n - 1) * segs + j, (n - 1) * segs + jn))
    return M.ensure_outward(M.Mesh("tube", verts, faces))


def loop_tube(path: list[tuple[float, float]], z_center: float, half_width: float,
              half_height: float, segs: int = 8) -> M.Mesh:
    n = len(path)
    return tube_along(path, z_center, [half_width] * n, [half_height] * n,
                      segs=segs, closed=True)


def arc_points(cx: float, cy: float, radius: float, a0: float, a1: float,
               steps: int) -> list[tuple[float, float]]:
    return [(cx + radius * math.cos(math.radians(a0 + (a1 - a0) * i / steps)),
             cy + radius * math.sin(math.radians(a0 + (a1 - a0) * i / steps)))
            for i in range(steps + 1)]


def ellipse_points(cx: float, cy: float, rx: float, ry: float, steps: int) -> list[tuple[float, float]]:
    return [(cx + rx * math.cos(2.0 * math.pi * i / steps),
             cy + ry * math.sin(2.0 * math.pi * i / steps))
            for i in range(steps)]


def merge(shells: list[M.Mesh], name: str) -> M.Mesh:
    if not shells:
        raise M.MeshValidationError(f"cannot merge empty shell list for {name}")
    return M.ensure_outward(M.merge(shells, name))


def gem_faceted(center: tuple[float, float, float],
                e1: tuple[float, float, float], e2: tuple[float, float, float],
                normal: tuple[float, float, float], r1: float, r2: float,
                height: float, depth: float = 0.035, sides: int = 6) -> M.Mesh:
    """Closed faceted stone: bottom cone, girdle, crown table and pavilion."""
    cx, cy, cz = center
    nx, ny, nz = normal
    sides = max(4, int(sides))
    verts: list[tuple[float, float, float]] = [
        (cx - nx * depth, cy - ny * depth, cz - nz * depth),
        (cx + nx * height, cy + ny * height, cz + nz * height),
    ]
    for j in range(sides):
        a = 2.0 * math.pi * j / sides
        c, s = math.cos(a), math.sin(a)
        verts.append((cx + e1[0] * r1 * c + e2[0] * r2 * s,
                      cy + e1[1] * r1 * c + e2[1] * r2 * s,
                      cz + e1[2] * r1 * c + e2[2] * r2 * s))
    for j in range(sides):
        a = 2.0 * math.pi * j / sides
        c, s = math.cos(a), math.sin(a)
        h = height * 0.58
        k = 0.58
        verts.append((cx + nx * h + (e1[0] * r1 * c + e2[0] * r2 * s) * k,
                      cy + ny * h + (e1[1] * r1 * c + e2[1] * r2 * s) * k,
                      cz + nz * h + (e1[2] * r1 * c + e2[2] * r2 * s) * k))
    faces: list[tuple[int, int, int]] = []
    for j in range(sides):
        jn = (j + 1) % sides
        g0, g1 = 2 + j, 2 + jn
        t0, t1 = 2 + sides + j, 2 + sides + jn
        faces += [(0, g1, g0), (g0, g1, t1), (g0, t1, t0), (1, t0, t1)]
    return M.ensure_outward(M.Mesh("gem", verts, faces))


def style(mesh: M.Mesh, name: str, color: str, material_key: str, finish: str,
          motif: str, subject: str, note: str = SCULPT_NOTE,
          vertical_compression: bool = False) -> M.Mesh:
    mesh.name = name
    mesh.color = color
    mesh.material = material_key
    mesh.role = "custom"
    mesh.meta = dict(mesh.meta or {})
    mesh.meta.update({
        "material_key": material_key,
        "finish": finish,
        "provenance_tag": "visual_only",
        "motif": motif,
        "material_claim": False,
        "note": note,
        "role_group": "scene",
        "mounted_on": "dial_stage",
        "sculpt": {
            "solid": True,
            "method": SCULPT_METHOD,
            "subject": subject,
            "vertical_compression": vertical_compression,
            "scale": "inferred",
            "reference_bank": "public_web_images_and_video_frames_local_only",
        },
    })
    return mesh


def place(mesh: M.Mesh, group: dict) -> M.Mesh:
    scale = float(group.get("scale", 1.0))
    z_scale = float(group.get("z_scale", 1.0))
    z_offset = float(group.get("z_offset", 0.0))
    if abs(scale - 1.0) > 1e-9 or abs(z_scale - 1.0) > 1e-9:
        mesh.verts = [(x * scale, y * scale, z * z_scale + z_offset)
                      for x, y, z in mesh.verts]
    elif abs(z_offset) > 1e-9:
        mesh.verts = [(x, y, z + z_offset) for x, y, z in mesh.verts]
    rot = float(group.get("rot", 0.0))
    if abs(rot) > 1e-9:
        mesh.rotated_z(rot)
    mesh.translated(float(group.get("cx", 0.0)), float(group.get("cy", 0.0)),
                    float(group.get("z_base", 0.0)))
    return mesh


def emit(out: list[M.Mesh], mesh: M.Mesh, group: dict, name: str, color: str,
         material_key: str, finish: str, motif: str, subject: str,
         note: str = SCULPT_NOTE) -> None:
    place(mesh, group)
    styled = style(mesh, name, color, material_key, finish, motif, subject, note)
    styled.meta["sculpt"]["z_scale"] = round(float(group.get("z_scale", 1.0)), 3)
    out.append(styled)


def emit_shells(out: list[M.Mesh], shells: list[M.Mesh], group: dict, name: str,
                color: str, material_key: str, finish: str, motif: str,
                subject: str, note: str = SCULPT_NOTE) -> None:
    emit(out, merge(shells, name), group, name, color, material_key, finish,
         motif, subject, note)


def camo_tone(x: float, y: float, seed: int = 0) -> int:
    v = (math.sin(1.65 * x + 1.05 * y + seed * 1.7)
         + 0.72 * math.sin(1.25 * y - 1.55 * x + 0.9 + seed)
         + 0.35 * math.cos(2.6 * x + 0.6 * y - seed * 0.8))
    if v > 1.08:
        return 3
    if v > 0.15:
        return 2
    if v > -0.72:
        return 1
    return 0


def point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (
                x < (xj - xi) * (y - yi) / (yj - yi + 1e-15) + xi):
            inside = not inside
        j = i
    return inside


def inset_poly(poly: list[tuple[float, float]], margin: float) -> list[tuple[float, float]]:
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    out = []
    for x, y in poly:
        dx, dy = x - cx, y - cy
        d = math.hypot(dx, dy) or 1.0
        k = max(0.05, (d - margin) / d)
        out.append((cx + dx * k, cy + dy * k))
    return out


def lathe_x(profile: list[tuple[float, float]], segs: int = 24,
            z_scale: float = 1.0, z_center: float = 0.0) -> M.Mesh:
    """Closed solid of revolution around the X axis.

    ``profile`` is a list of ``(x, radius)`` points ordered along X.  A zero
    radius at either end becomes a single pole vertex; otherwise the ends are
    capped with flat discs.  ``z_scale`` flattens the circular section in Z.
    """
    if len(profile) < 2:
        raise M.MeshValidationError("lathe_x needs at least two profile points")
    segs = max(4, int(segs))
    verts: list[tuple[float, float, float]] = []
    rings: list[list[int]] = []
    for x, r in profile:
        if r <= 1e-9:
            rings.append([len(verts)])
            verts.append((float(x), 0.0, z_center))
        else:
            ids = []
            for j in range(segs):
                a = 2.0 * math.pi * j / segs
                ids.append(len(verts))
                verts.append((float(x), r * math.cos(a),
                              z_center + r * z_scale * math.sin(a)))
            rings.append(ids)
    faces: list[tuple[int, int, int]] = []
    for a_ids, b_ids in zip(rings, rings[1:]):
        if len(a_ids) == 1 and len(b_ids) == 1:
            continue
        if len(a_ids) == 1:
            c = a_ids[0]
            for j in range(segs):
                jn = (j + 1) % segs
                faces.append((c, b_ids[j], b_ids[jn]))
        elif len(b_ids) == 1:
            c = b_ids[0]
            for j in range(segs):
                jn = (j + 1) % segs
                faces.append((c, a_ids[jn], a_ids[j]))
        else:
            for j in range(segs):
                jn = (j + 1) % segs
                faces.append((a_ids[j], a_ids[jn], b_ids[jn]))
                faces.append((a_ids[j], b_ids[jn], b_ids[j]))
    if len(rings[0]) > 1:
        c = len(verts)
        verts.append((float(profile[0][0]), 0.0, z_center))
        for j in range(segs):
            jn = (j + 1) % segs
            faces.append((c, rings[0][jn], rings[0][j]))
    if len(rings[-1]) > 1:
        c = len(verts)
        verts.append((float(profile[-1][0]), 0.0, z_center))
        for j in range(segs):
            jn = (j + 1) % segs
            faces.append((c, rings[-1][j], rings[-1][jn]))
    return M.ensure_outward(M.Mesh("lathe_x", verts, faces))


def ring_lathe_x(profile: list[tuple[float, float]], segs: int = 24,
                 z_scale: float = 1.0, z_center: float = 0.0) -> M.Mesh:
    """Closed ring (annular solid) of revolution around the X axis.

    ``profile`` is a closed simple polygon in the ``(x, radius)`` half-plane
    with all radii > 0; it is revolved into a watertight torus-like shell.
    """
    if len(profile) < 3:
        raise M.MeshValidationError("ring_lathe_x needs a closed profile")
    segs = max(4, int(segs))
    n = len(profile)
    verts: list[tuple[float, float, float]] = []
    for x, r in profile:
        for j in range(segs):
            a = 2.0 * math.pi * j / segs
            verts.append((float(x), r * math.cos(a),
                          z_center + r * z_scale * math.sin(a)))
    faces: list[tuple[int, int, int]] = []
    for i in range(n):
        i2 = (i + 1) % n
        for j in range(segs):
            jn = (j + 1) % segs
            a = i * segs + j
            b = i * segs + jn
            c = i2 * segs + jn
            d = i2 * segs + j
            faces.append((a, b, c))
            faces.append((a, c, d))
    return M.ensure_outward(M.Mesh("ring_lathe_x", verts, faces))


def gear_x(radius: float, teeth: int, x0: float, x1: float,
           z_scale: float = 1.0, tooth_depth: float = 0.14,
           z_center: float = 0.0) -> M.Mesh:
    """Toothed gear wheel extruded along X, flattened in Z."""
    teeth = max(6, int(teeth))
    poly: list[tuple[float, float]] = []
    for i in range(teeth):
        base = 2.0 * math.pi * i / teeth
        for frac, rad in ((0.0, radius), (0.16, radius + tooth_depth),
                          (0.40, radius + tooth_depth), (0.56, radius)):
            a = base + frac * 2.0 * math.pi / teeth
            poly.append((rad * math.cos(a),
                         z_center + rad * z_scale * math.sin(a)))
    xa, xb = sorted((float(x0), float(x1)))
    return extrude_yz(poly, xa, xb)


def leaf_patch(cx: float, cy: float, z: float, length: float, width: float,
               angle_deg: float, thickness: float = 0.022,
               points: int = 8) -> M.Mesh:
    """Pointed leaf-shaped raised patch lying in the XY plane."""
    pts: list[tuple[float, float]] = []
    half = max(3, int(points) // 2)
    for i in range(half + 1):
        t = i / half
        x = -length / 2.0 + length * t
        w = width / 2.0 * math.sin(math.pi * t) ** 0.72
        pts.append((x, w))
    for i in range(half - 1, 0, -1):
        t = i / half
        x = -length / 2.0 + length * t
        w = width / 2.0 * math.sin(math.pi * t) ** 0.72
        pts.append((x, -w))
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    poly = [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in pts]
    return extrude_poly(poly, z, z + thickness)


def radial_post(base: tuple[float, float, float],
                normal: tuple[float, float, float], length: float,
                radius: float, segs: int = 8) -> M.Mesh:
    """Small rounded stud standing proud along a surface normal."""
    bx, by, bz = base
    nx, ny, nz = normal
    ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    nx, ny, nz = nx / ln, ny / ln, nz / ln
    tip = (bx + nx * length, by + ny * length, bz + nz * length)
    shaft = sweep3d([base, tip], [radius, radius * 0.92],
                    [radius, radius * 0.92], segs=segs,
                    up_hint=(0.0, 0.0, 1.0))
    cap = ellipsoid(tip[0], tip[1], tip[2], radius * 0.98, radius * 0.98,
                    radius * 0.98, segs, 4)
    return merge([shaft, cap], "post")


def gem_tile(poly: list[tuple[float, float]], z0: float, z1: float,
             z2: float, shrink: float = 0.78) -> M.Mesh:
    """Closed bevelled baguette tile: prism base plus a faceted crown."""
    pts = clean_poly(poly)
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    inner = [(cx + (x - cx) * shrink, cy + (y - cy) * shrink)
             for x, y in pts]
    return merge([
        extrude_poly(pts, z0, z1),
        extrude_poly(inner, z1 - 0.004, z2),
    ], "gem_tile")
