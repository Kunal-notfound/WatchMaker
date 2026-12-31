"""Diamond-pavé music-box barrels with gold matrix and rose-gold hardware."""

from __future__ import annotations

import math

from .. import mesh as M
from .common import (
    COLORS, QUALITY, SCULPT_NOTE, ellipsoid, emit, emit_shells, gear_x,
    gem_faceted, lathe_x, merge, radial_post, ring_lathe_x, seg,
)

# Deterministic gold rosette clusters (x, theta_deg) and protruding gold posts.
_ROSETTES = (
    (-3.18, 62.0), (-2.38, 118.0), (-1.40, 82.0), (-0.50, 138.0),
    (0.50, 70.0), (1.48, 112.0), (2.46, 78.0), (3.26, 128.0),
    (-2.72, 148.0), (0.14, 52.0), (2.82, 56.0), (-1.74, 48.0),
)
_POSTS = (
    (-3.42, 58.0), (-2.62, 64.0), (-1.82, 52.0), (-1.02, 60.0),
    (-0.22, 56.0), (0.58, 62.0), (1.38, 54.0), (2.18, 60.0),
    (2.98, 58.0), (3.58, 48.0), (-3.06, 126.0), (0.94, 120.0),
    (-1.56, 132.0), (2.44, 124.0),
)

# True circular section (no elliptical squash): the barrels are real cylinders
# with depth, end flanges and hubs visible from oblique angles.
RADIUS = 1.98
Z_CENTRE = 2.36
LENGTH = 8.0


def _geom_basis(theta: float, ry: float, rz: float):
    ct, st = math.cos(theta), math.sin(theta)
    y = ry * ct
    z = rz * st
    ny, nz = ct / ry, st / rz
    ln = math.hypot(ny, nz) or 1.0
    n = (0.0, ny / ln, nz / ln)
    e2 = (0.0, -n[2], n[1])
    if math.sqrt(sum(c * c for c in e2)) < 1e-9:
        e2 = (0.0, 1.0, 0.0)
    return y, z, n, e2


def build_drum_parts(group: dict, quality: str, suffix: str) -> list[M.Mesh]:
    out: list[M.Mesh] = []
    motif = "diamond_pave_music_drum_motif"
    subject = "diamond_pave_music_box_barrel"
    note = SCULPT_NOTE
    qf = QUALITY.get(quality, 1.0)
    zc = Z_CENTRE
    radius = RADIUS
    half_len = LENGTH / 2.0
    stone_sides = 6 if quality == "low" else 8
    segs = seg(32, quality, 12)

    # ------------------------------------------------------------------
    # Gold matrix barrel: gently tapered ends, true round cylinder.
    # ------------------------------------------------------------------
    barrel = lathe_x(
        [(-half_len, 1.78), (-half_len + 0.10, 1.90),
         (-half_len + 0.24, radius - 0.015), (half_len - 0.24, radius - 0.015),
         (half_len - 0.10, 1.90), (half_len, 1.78)],
        segs=segs, z_scale=1.0, z_center=zc)
    emit(out, barrel, group, f"dial_music_drum_{suffix}_barrel",
         COLORS["pave_dark"], "gold", "polished", motif, subject, note)

    # ------------------------------------------------------------------
    # Dense hex-packed brilliant stones covering the visible barrel arc.
    # Selected cells become gold rosette clusters around a centre stone.
    # ------------------------------------------------------------------
    cols = max(18, int(round(30 * (0.70 + 0.30 * qf))))
    rows = max(12, int(round(20 * (0.70 + 0.30 * qf))))
    x_min, x_max = -half_len + 0.22, half_len - 0.22
    theta0, theta1 = math.radians(8.0), math.radians(172.0)
    dx = (x_max - x_min) / max(1, cols - 1)
    dth = (theta1 - theta0) / max(1, rows - 1)
    arc = radius * dth
    rosette_pts = [(x, math.radians(deg)) for x, deg in _ROSETTES]
    stone_shells: list[M.Mesh] = []
    rosette_shells: list[M.Mesh] = []
    for ci in range(cols):
        x = x_min + ci * dx
        offset = 0.5 * dth if ci % 2 else 0.0
        for ri in range(rows):
            th = theta0 + ri * dth + offset
            if th > theta1 + 0.02 or th < theta0 - 0.02:
                continue
            near_rosette = any(
                abs(x - rx) < 0.16 and abs((th - rth) * radius) < 0.16
                for rx, rth in rosette_pts)
            if near_rosette:
                continue
            y, z, n, e2 = _geom_basis(th, radius, radius)
            center = (x, y + n[1] * 0.012, zc + z + n[2] * 0.012)
            stone_shells.append(gem_faceted(
                center, (1.0, 0.0, 0.0), e2, n,
                dx * 0.475, arc * 0.475, 0.070, depth=0.030,
                sides=stone_sides))
    # Gold rosettes: beads around a raised centre diamond.
    for rx, rth in rosette_pts:
        y, z, n, e2 = _geom_basis(rth, radius, radius)
        base = (rx, y + n[1] * 0.016, zc + z + n[2] * 0.016)
        for k in range(5):
            a = 2.0 * math.pi * k / 5.0 + 0.35
            off_x = 0.19 * math.cos(a)
            off_t = 0.19 * math.sin(a)
            c = (base[0] + off_x, base[1] + e2[1] * off_t + n[1] * 0.015,
                 base[2] + e2[2] * off_t + n[2] * 0.015)
            rosette_shells.append(gem_faceted(
                c, (1.0, 0.0, 0.0), e2, n, 0.078, 0.078, 0.066,
                depth=0.028, sides=6))
        stone_shells.append(gem_faceted(
            (base[0], base[1] + n[1] * 0.022, base[2] + n[2] * 0.022),
            (1.0, 0.0, 0.0), e2, n, 0.125, 0.125, 0.095,
            depth=0.030, sides=stone_sides))
    emit_shells(out, stone_shells, group, f"dial_music_drum_{suffix}_pave",
                COLORS["pave_stone"], "steel", "polished", motif, subject, note)

    # ------------------------------------------------------------------
    # Gold rosette beads, end rims and protruding gold studs.
    # ------------------------------------------------------------------
    band_shells = list(rosette_shells)
    for bx in (-half_len + 0.10, half_len - 0.10):
        band_shells.append(ring_lathe_x(
            [(bx - 0.06, radius - 0.02), (bx - 0.03, radius + 0.09),
             (bx + 0.03, radius + 0.09), (bx + 0.06, radius - 0.02),
             (bx + 0.06, radius - 0.16), (bx - 0.06, radius - 0.16)],
            segs=segs, z_scale=1.0, z_center=zc))
    emit_shells(out, band_shells, group, f"dial_music_drum_{suffix}_bands",
                COLORS["gold"], "gold", "polished", motif, subject, note)

    # ------------------------------------------------------------------
    # Rose-gold end hardware: dished flange on the inner end and a compact
    # bezel on the outer end, both true round and visibly deep.
    # ------------------------------------------------------------------
    inner = -1.0 if suffix == "upper" else 1.0
    outer = -inner

    def X(profile):
        return [(x * inner, r) for x, r in profile]

    def XO(profile):
        return [(x * outer, r) for x, r in profile]

    flange_profile = X([
        (3.96, 1.98), (4.03, 2.12), (4.12, 2.22), (4.21, 2.22),
        (4.28, 2.12), (4.28, 1.98), (4.23, 1.90), (4.23, 1.66),
        (4.30, 1.60), (4.30, 1.44), (4.24, 1.40), (4.24, 1.28),
        (4.07, 1.28), (3.96, 1.48),
    ])
    bezel_profile = XO([
        (3.96, 1.98), (4.03, 2.08), (4.13, 2.08), (4.20, 1.96),
        (4.20, 1.76), (4.09, 1.66), (3.96, 1.66),
    ])
    cap_shells = [
        ring_lathe_x(flange_profile, segs=segs, z_scale=1.0, z_center=zc),
        ring_lathe_x(bezel_profile, segs=segs, z_scale=1.0, z_center=zc),
    ]
    cap_shells.append(lathe_x(X([
        (4.24, 0.62), (4.31, 0.62), (4.36, 0.54), (4.43, 0.54),
        (4.48, 0.38), (4.48, 0.0)]), segs=segs, z_scale=1.0, z_center=zc))
    cap_shells.append(lathe_x(XO([
        (4.20, 0.58), (4.27, 0.58), (4.32, 0.50), (4.39, 0.50),
        (4.44, 0.35), (4.44, 0.0)]), segs=segs, z_scale=1.0, z_center=zc))
    emit_shells(out, cap_shells, group, f"dial_music_drum_{suffix}_caps",
                COLORS["rose_gold"], "rose_gold", "polished", motif, subject, note)

    # ------------------------------------------------------------------
    # Dark toothed pulley inside the inner flange and crown gear on the
    # outer end, with a bright slot on each rose-gold hub.
    # ------------------------------------------------------------------
    gear_shells = [
        gear_x(1.36, max(18, int(round(26 * (0.7 + 0.3 * qf)))),
               4.06 * inner, 4.19 * inner, z_scale=1.0,
               tooth_depth=0.11, z_center=zc),
        lathe_x(X([(4.08, 1.32), (4.19, 1.32), (4.19, 0.0)]),
                segs=segs, z_scale=1.0, z_center=zc),
        gear_x(1.58, max(18, int(round(28 * (0.7 + 0.3 * qf)))),
               4.04 * outer, 4.18 * outer, z_scale=1.0,
               tooth_depth=0.11, z_center=zc),
        lathe_x(XO([(4.08, 1.54), (4.18, 1.54), (4.18, 0.0)]),
                segs=segs, z_scale=1.0, z_center=zc),
    ]
    emit_shells(out, gear_shells, group, f"dial_music_drum_{suffix}_gears",
                COLORS["gear_dark"], "steel", "polished", motif, subject, note)

    # ------------------------------------------------------------------
    # Gold hubs, bright hub slots and protruding gold posts.
    # ------------------------------------------------------------------
    hub_shells = []
    for px, deg in _POSTS:
        t = math.radians(deg)
        y, z, n, e2 = _geom_basis(t, radius, radius)
        base = (px, y + n[1] * 0.014, zc + z + n[2] * 0.014)
        hub_shells.append(radial_post(base, n, 0.125, 0.042, segs=6))
    emit_shells(out, hub_shells, group, f"dial_music_drum_{suffix}_hubs",
                COLORS["gold_light"], "gold", "polished", motif, subject, note)
    slot_shells = [
        ellipsoid(4.50 * inner, 0.0, zc, 0.025, 0.085, 0.30, 6, 4),
        ellipsoid(4.46 * outer, 0.0, zc, 0.025, 0.085, 0.30, 6, 4),
    ]
    emit_shells(out, slot_shells, group, f"dial_music_drum_{suffix}_slots",
                COLORS["silver"], "steel", "polished", motif, subject, note)
    return out
