"""Rose-gold camo grand piano with a stretched white Bengal tiger."""

from __future__ import annotations

import math

from .. import mesh as M
from .common import (
    CAMO_PALETTE, COLORS, SCULPT_NOTE, ellipsoid, emit, emit_shells,
    extrude_poly, gem_tile, inset_poly, loop_tube, merge, oriented_ellipsoid,
    point_in_poly, seg, smooth_path, sweep3d, sweep_curve, tube_along,
)

# Asymmetric grand-piano wing: straight keyboard edge, curved bentside and
# rounded tail.  Local +y runs from keyboard toward the tail.
PIANO_BODY = [
    (-2.72, -2.72), (2.72, -2.72), (2.87, -2.05), (2.94, -1.12),
    (2.80, -0.24), (2.34, 0.44), (2.06, 1.10), (2.12, 1.78),
    (2.36, 2.34), (2.36, 2.94), (2.06, 3.50), (1.50, 3.96),
    (0.74, 4.25), (-0.10, 4.32), (-0.95, 4.10), (-1.66, 3.62),
    (-2.20, 2.96), (-2.58, 2.10), (-2.78, 1.10), (-2.82, 0.0),
    (-2.80, -1.42),
]


def _hash01(a: int, b: int, c: int = 0) -> float:
    v = math.sin(a * 12.9898 + b * 78.233 + c * 37.719) * 43758.5453
    return v - math.floor(v)


def _camo_tiles(inner_poly: list[tuple[float, float]],
                medallion_xy: tuple[float, float]):
    """Dense irregular green/white baguette mosaic covering the piano lid."""
    step = 0.252
    x0, y0 = -2.84, -2.70
    nx, ny = 24, 29
    occupied = [[False] * ny for _ in range(nx)]
    tiles: list[tuple[int, list[tuple[float, float]]]] = []
    shapes = ((1, 1), (2, 1), (1, 2), (2, 1), (1, 2), (2, 2), (3, 1), (1, 3))

    def cell_rect(ix: int, iy: int, w: int, hh: int):
        gap = 0.010
        jx = (_hash01(ix, iy, 7) - 0.5) * 0.006
        jy = (_hash01(ix, iy, 11) - 0.5) * 0.006
        tx0 = x0 + ix * step + gap + jx
        ty0 = y0 + iy * step + gap + jy
        tx1 = x0 + (ix + w) * step - gap + jx
        ty1 = y0 + (iy + hh) * step - gap + jy
        return [(tx0, ty0), (tx1, ty0), (tx1, ty1), (tx0, ty1)]

    for iy in range(ny):
        for ix in range(nx):
            if occupied[ix][iy]:
                continue
            h = _hash01(ix, iy, 3)
            w, hh = shapes[int(h * len(shapes)) % len(shapes)]
            if ix + w > nx or iy + hh > ny:
                w, hh = 1, 1
            if any(occupied[ix + dx][iy + dy]
                   for dx in range(w) for dy in range(hh)):
                w, hh = 1, 1
            # shrink to a unit cell if the larger footprint leaves the lid
            if w > 1 or hh > 1:
                probe = cell_rect(ix, iy, w, hh)
                if not all(point_in_poly(px, py, inner_poly)
                           for px, py in probe):
                    w, hh = 1, 1
            for dx in range(w):
                for dy in range(hh):
                    occupied[ix + dx][iy + dy] = True
            corners = cell_rect(ix, iy, w, hh)
            if all(point_in_poly(px, py, inner_poly) for px, py in corners):
                pass
            elif w == 1 and hh == 1:
                cx = (corners[0][0] + corners[2][0]) / 2.0
                cy = (corners[0][1] + corners[2][1]) / 2.0
                if not point_in_poly(cx, cy, inner_poly):
                    continue
                hs = step * 0.27
                corners = [(cx - hs, cy - hs), (cx + hs, cy - hs),
                           (cx + hs, cy + hs), (cx - hs, cy + hs)]
            else:
                continue
            cx = (corners[0][0] + corners[2][0]) / 2.0
            cy = (corners[0][1] + corners[2][1]) / 2.0
            if math.hypot(cx - medallion_xy[0], cy - medallion_xy[1]) < 0.40:
                continue
            tone_r = _hash01(ix, iy, 17)
            wave = 0.5 + 0.5 * math.sin(2.2 * cx + 1.4 * cy + 0.6)
            tone_v = 0.65 * tone_r + 0.35 * wave
            if tone_v < 0.17:
                tone = 0
            elif tone_v < 0.52:
                tone = 1
            elif tone_v < 0.88:
                tone = 2
            else:
                tone = 3
            tiles.append((tone, corners))
    return tiles


def build_piano_tiger(group: dict, quality: str) -> list[M.Mesh]:
    out: list[M.Mesh] = []
    motif_piano = "vantara_scene_piano"
    motif_tiger = "vantara_scene_piano_tiger"
    subject_piano = "rose_gold_camo_grand_piano"
    subject_tiger = "white_bengal_tiger_on_piano"
    su, sr = seg(20, quality, 8), seg(12, quality, 5)
    st = seg(14, quality, 6)
    s4 = seg(6, quality, 4)
    note = SCULPT_NOTE

    # ------------------------------------------------------------------
    # Curved rose-gold body, keybed, keys and layered stepped rim
    # ------------------------------------------------------------------
    keybed_poly = [(-2.88, -3.26), (2.88, -3.26), (2.82, -2.68),
                   (-2.82, -2.68)]
    keybed = extrude_poly(keybed_poly, 0.05, 0.31)
    body = extrude_poly(PIANO_BODY, 0.055, 0.36)
    emit(out, keybed, group, "vantara_piano_keybed", COLORS["rose_gold_dark"],
         "rose_gold", "polished", motif_piano, subject_piano, note)
    emit(out, body, group, "vantara_piano_body", COLORS["rose_gold_dark"],
         "rose_gold", "polished", motif_piano, subject_piano, note)

    inner_poly = inset_poly(PIANO_BODY, 0.21)
    lid_bed = extrude_poly(inner_poly, 0.355, 0.405)
    rim_outer = loop_tube(PIANO_BODY, 0.405, 0.090, 0.065,
                          segs=seg(8, quality, 5))
    rim_inner = loop_tube(inner_poly, 0.435, 0.055, 0.055,
                          segs=seg(8, quality, 5))
    rim_shells = [rim_outer, rim_inner, lid_bed]
    # raised rose-gold keyslip and fall-board rails
    rim_shells.append(extrude_poly(
        [(-2.47, -3.30), (2.47, -3.30), (2.47, -3.19), (-2.47, -3.19)],
        0.18, 0.33))
    rim_shells.append(extrude_poly(
        [(-2.46, -2.71), (2.46, -2.71), (2.46, -2.57), (-2.46, -2.57)],
        0.30, 0.415))
    for side in (-1.0, 1.0):
        rim_shells.append(extrude_poly(
            [(side * 2.98, -3.22), (side * 2.64, -3.22),
             (side * 2.64, -2.64), (side * 2.98, -2.64)],
            0.05, 0.355))
    emit_shells(out, rim_shells, group, "vantara_piano_rim",
                COLORS["rose_gold"], "rose_gold", "polished",
                motif_piano, subject_piano, note)
    # thin polished gold inlay line around the lid
    trim = loop_tube(inset_poly(PIANO_BODY, 0.20), 0.452, 0.028, 0.030,
                     segs=seg(6, quality, 4))
    emit(out, trim, group, "vantara_piano_gold_trim", COLORS["gold_light"],
         "gold", "polished", motif_piano, subject_piano, note)

    # Green/white baguette camo lid inlay: irregular mixed-size baguettes.
    medallion_xy = (1.42, 1.16)
    camo_groups: dict[int, list[M.Mesh]] = {i: [] for i in range(4)}
    for tone, corners in _camo_tiles(inner_poly, medallion_xy):
        camo_groups[tone].append(gem_tile(corners, 0.400, 0.454, 0.492, 0.84))
    for tone, (name, color) in enumerate(CAMO_PALETTE):
        shells = camo_groups[tone]
        if not shells:
            continue
        emit_shells(out, shells, group, f"vantara_piano_camo_{name}", color,
                    "dial", "polished", motif_piano, subject_piano, note)

    # Round gold rosette medallion on the sound-board corner.
    mx, my = medallion_xy
    med = [
        M.disc(0.34, 0.398, 0.475, segments=seg(28, quality, 12)).translated(mx, my, 0.0),
        M.torus(0.27, 0.045, z=0.487, segments=seg(24, quality, 12),
                wire_segments=seg(8, quality, 4)).translated(mx, my, 0.0),
        ellipsoid(mx, my, 0.51, 0.10, 0.10, 0.05, s4, 4),
    ]
    emit_shells(out, med, group, "vantara_piano_medallion", COLORS["gold"],
                "gold", "polished", motif_piano, subject_piano, note)
    petals = []
    for k in range(8):
        a = math.radians(k * 45.0 + 22.5)
        px, py = mx + 0.18 * math.cos(a), my + 0.18 * math.sin(a)
        petals.append(ellipsoid(px, py, 0.50, 0.080, 0.048, 0.032,
                                s4, 4, rot_deg=k * 45.0 + 22.5))
    emit_shells(out, petals, group, "vantara_piano_emblem", COLORS["gold_light"],
                "gold", "polished", motif_piano, subject_piano, note)

    # Keyboard: 22 white keys and staggered raised black keys.
    white_shells: list[M.Mesh] = []
    black_shells: list[M.Mesh] = []
    key_count = 22
    x0k, x1k = -2.38, 2.38
    key_w = (x1k - x0k) / key_count
    for k in range(key_count):
        cx = x0k + (k + 0.5) * key_w
        white_shells.append(extrude_poly([
            (cx - key_w * 0.43, -3.22), (cx + key_w * 0.43, -3.22),
            (cx + key_w * 0.43, -2.70), (cx - key_w * 0.43, -2.70),
        ], 0.31, 0.385))
    black_after = {0, 1, 3, 4, 5, 7, 8, 9, 11, 12, 13, 15, 16, 17, 19, 20}
    for k in range(key_count - 1):
        if k not in black_after:
            continue
        cx = x0k + (k + 1) * key_w
        black_shells.append(extrude_poly([
            (cx - key_w * 0.23, -3.03), (cx + key_w * 0.23, -3.03),
            (cx + key_w * 0.22, -2.70), (cx - key_w * 0.22, -2.70),
        ], 0.385, 0.455))
    emit_shells(out, white_shells, group, "vantara_piano_keys_white",
                COLORS["key_white"], "dial", "lacquered", motif_piano,
                subject_piano, note)
    emit_shells(out, black_shells, group, "vantara_piano_keys_black",
                COLORS["key_black"], "dial", "lacquered", motif_piano,
                subject_piano, note)

    # ------------------------------------------------------------------
    # White Bengal tiger: full torso, tucked hindquarters, forelegs/paws
    # ------------------------------------------------------------------
    spine_ctrl = [(-1.62, 1.38), (-1.28, 1.06), (-0.88, 0.74),
                  (-0.44, 0.40), (0.00, 0.04), (0.36, -0.40),
                  (0.64, -0.92), (0.78, -1.30)]
    spine = smooth_path([(x, y, 0.0) for x, y in spine_ctrl], 4)
    spine_xy = [(x, y) for x, y, _ in spine]
    nsp = len(spine_xy)
    w_ctrl = [0.46, 0.66, 0.74, 0.70, 0.62, 0.64, 0.56, 0.40]
    h_ctrl = [0.195, 0.275, 0.295, 0.275, 0.255, 0.265, 0.240, 0.185]
    z_ctrl = [0.655, 0.680, 0.700, 0.705, 0.710, 0.715, 0.690, 0.660]
    def _resample(vals):
        out_v = []
        for i in range(nsp):
            f = i * (len(vals) - 1) / (nsp - 1)
            i0 = min(len(vals) - 2, int(f))
            lt = f - i0
            out_v.append(vals[i0] + (vals[i0 + 1] - vals[i0]) * lt)
        return out_v
    sp_w, sp_h, sp_z = _resample(w_ctrl), _resample(h_ctrl), _resample(z_ctrl)
    core_shells = [
        tube_along(spine_xy, sp_z, sp_w, sp_h, segs=st),
        ellipsoid(-1.34, 0.98, 0.685, 0.60, 0.62, 0.250, su, sr,
                  rot_deg=42.0),
        ellipsoid(0.22, -0.24, 0.705, 0.57, 0.54, 0.255, su, sr,
                  rot_deg=-38.0),
    ]
    emit_shells(out, core_shells, group, "vantara_tiger_body",
                COLORS["tiger_white"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)
    body_shells = [
        # folded hind leg sweeping under the belly
        sweep_curve(
            [(-1.42, 0.44, 0.63), (-1.56, -0.04, 0.55),
             (-1.18, -0.40, 0.51), (-0.82, -0.30, 0.51)],
            [0.255, 0.225, 0.195, 0.170], [0.175, 0.155, 0.135, 0.120],
            segs=st, steps=3),
        ellipsoid(-0.72, -0.26, 0.535, 0.245, 0.215, 0.112, su, sr,
                  rot_deg=-22.0),
        # extended forelegs reaching the keyboard edge
        sweep_curve(
            [(0.28, -0.58, 0.72), (0.28, -1.10, 0.65),
             (0.32, -1.68, 0.58), (0.38, -2.18, 0.54)],
            [0.245, 0.230, 0.205, 0.185], [0.180, 0.168, 0.150, 0.135],
            segs=st, steps=3),
        ellipsoid(0.40, -2.33, 0.545, 0.255, 0.235, 0.120, su, sr,
                  rot_deg=-4.0),
        sweep_curve(
            [(0.60, -0.66, 0.72), (0.96, -1.10, 0.65),
             (1.26, -1.60, 0.58), (1.40, -2.00, 0.54)],
            [0.240, 0.222, 0.198, 0.180], [0.175, 0.160, 0.145, 0.130],
            segs=st, steps=3),
        ellipsoid(1.44, -2.15, 0.545, 0.25, 0.232, 0.120, su, sr,
                  rot_deg=-28.0),
    ]
    # splayed toes on the visible paws
    for (pt_c, ang, width) in (((0.40, -2.41, 0.55), -4.0, 0.078),
                               ((1.48, -2.21, 0.55), -28.0, 0.078),
                               ((-0.76, -0.37, 0.54), -22.0, 0.066)):
        ca, sa = math.cos(math.radians(ang)), math.sin(math.radians(ang))
        for off in (-0.115, 0.0, 0.115):
            px = pt_c[0] + ca * off + (-sa) * (-0.10)
            py = pt_c[1] + sa * off + ca * (-0.10)
            body_shells.append(ellipsoid(px, py, pt_c[2] + 0.01, width, 0.098,
                                         0.074, s4, 4, rot_deg=ang))
    emit_shells(out, body_shells, group, "vantara_piano_tiger_body",
                COLORS["tiger_white"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)

    tail_xy = [(-1.78, 1.34), (-2.22, 1.10), (-2.52, 0.62),
               (-2.50, 0.06), (-2.22, -0.46), (-1.84, -0.92),
               (-1.56, -1.34)]
    tail_z = [0.66, 0.64, 0.62, 0.60, 0.58, 0.57, 0.57]
    tail_w = [0.24, 0.22, 0.20, 0.185, 0.17, 0.155, 0.14]
    tail_h = [0.17, 0.16, 0.15, 0.14, 0.13, 0.12, 0.11]
    emit(out, tube_along(tail_xy, tail_z, tail_w, tail_h, segs=st), group,
         "vantara_tiger_tail", COLORS["tiger_white"], "dial", "lacquered",
         motif_tiger, subject_tiger, note)

    # ------------------------------------------------------------------
    # Head: built facing -y around the origin, then rotated into place
    # ------------------------------------------------------------------
    head_cx, head_cy, head_rot = 0.92, -1.52, 22.0

    def H(mesh: M.Mesh) -> M.Mesh:
        return mesh.rotated_z(head_rot).translated(head_cx, head_cy, -0.055)

    head_shells = [
        H(ellipsoid(0.0, 0.02, 0.99, 0.56, 0.52, 0.285, su, sr)),
        H(ellipsoid(0.0, 0.10, 1.10, 0.42, 0.34, 0.155, su, sr)),
        H(ellipsoid(0.0, -0.40, 1.02, 0.14, 0.20, 0.115, su, sr)),
        H(ellipsoid(0.0, -0.54, 0.735, 0.195, 0.16, 0.105, su, sr)),
    ]
    for side in (-1.0, 1.0):
        head_shells.append(H(ellipsoid(side * 0.36, -0.14, 0.90,
                                       0.27, 0.28, 0.21, su, sr)))
        head_shells.append(H(ellipsoid(side * 0.16, -0.48, 0.88,
                                       0.20, 0.18, 0.135, su, sr)))
        head_shells.append(H(ellipsoid(side * 0.42, 0.10, 1.20,
                                       0.16, 0.14, 0.115, su, sr)))
    emit_shells(out, head_shells, group, "vantara_tiger_head",
                COLORS["tiger_muzzle"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)

    eye_shells = [H(ellipsoid(side * 0.235, -0.405, 1.085, 0.10, 0.050,
                              0.072, s4, 4)) for side in (-1.0, 1.0)]
    emit_shells(out, eye_shells, group, "vantara_tiger_eyes",
                COLORS["tiger_eye"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)
    nose_shells = [
        H(ellipsoid(0.0, -0.625, 0.955, 0.105, 0.060, 0.060, su, sr)),
        H(ellipsoid(0.0, -0.640, 0.942, 0.065, 0.050, 0.044, su, sr)),
    ]
    for side in (-1.0, 1.0):
        nose_shells.append(H(ellipsoid(side * 0.42, 0.085, 1.235,
                                       0.075, 0.065, 0.062, s4, 4)))
    emit_shells(out, nose_shells, group, "vantara_tiger_nose",
                COLORS["tiger_nose"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)

    mouth_shells = [H(ellipsoid(0.0, -0.575, 0.760, 0.235, 0.165, 0.120,
                                su, sr))]
    emit_shells(out, mouth_shells, group, "vantara_tiger_mouth",
                COLORS["tiger_mouth"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)
    tongue_shells = [H(ellipsoid(0.0, -0.635, 0.742, 0.115, 0.105, 0.048,
                                 su, sr))]
    emit_shells(out, tongue_shells, group, "vantara_tiger_tongue",
                COLORS["tiger_tongue"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)
    teeth_shells = [
        H(ellipsoid(0.0, -0.615, 0.815, 0.125, 0.036, 0.028, s4, 4)),
    ]
    for side in (-1.0, 1.0):
        teeth_shells.append(H(ellipsoid(side * 0.140, -0.615, 0.790,
                                        0.046, 0.046, 0.125, s4, 4)))
        teeth_shells.append(H(ellipsoid(side * 0.105, -0.600, 0.720,
                                        0.036, 0.036, 0.075, s4, 4)))
        for k in (-0.5, 0.0, 0.5):
            teeth_shells.append(H(ellipsoid(side * 0.045 + k * 0.038,
                                            -0.635, 0.815,
                                            0.028, 0.024, 0.034, 4, 3)))
    emit_shells(out, teeth_shells, group, "vantara_tiger_teeth",
                COLORS["teeth"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)

    # ------------------------------------------------------------------
    # Dark stripes: curved bands wrapping over the back and flanks,
    # haunch/leg/tail rings, ear backs, eyeliner and facial bars.
    # ------------------------------------------------------------------
    stripe_shells: list[M.Mesh] = []

    def spine_at(t: float):
        f = t * (len(spine_xy) - 1)
        i = min(len(spine_xy) - 2, int(f))
        lt = f - i
        x = spine_xy[i][0] + (spine_xy[i + 1][0] - spine_xy[i][0]) * lt
        y = spine_xy[i][1] + (spine_xy[i + 1][1] - spine_xy[i][1]) * lt
        tx = spine_xy[i + 1][0] - spine_xy[i][0]
        ty = spine_xy[i + 1][1] - spine_xy[i][1]
        ln = math.hypot(tx, ty) or 1.0
        tx, ty = tx / ln, ty / ln
        w = sp_w[i] + (sp_w[i + 1] - sp_w[i]) * lt
        h = sp_h[i] + (sp_h[i + 1] - sp_h[i]) * lt
        zc = sp_z[i] + (sp_z[i + 1] - sp_z[i]) * lt
        return x, y, tx, ty, w, h, zc

    for t, wave, ua, ub in (
        (0.10, 0.10, -1.02, 1.02), (0.19, -0.10, -1.00, 1.00),
        (0.28, 0.12, -1.02, 0.98), (0.37, -0.10, -0.98, 1.02),
        (0.46, 0.10, -1.02, 1.02), (0.55, -0.12, -1.00, 1.00),
        (0.64, 0.10, -1.02, 0.98), (0.73, -0.08, -0.98, 1.02),
        (0.82, 0.10, -1.02, 1.02), (0.90, -0.06, -0.96, 0.96),
    ):
        cx, cy, tx, ty, w, h, zc = spine_at(t)
        ax, ay = -ty, tx
        pts = []
        for k in range(9):
            u = ua + (ub - ua) * k / 8.0
            jitter = wave * math.sin(math.pi * k / 8.0)
            px = cx + ax * (u * w) + tx * jitter
            py = cy + ay * (u * w) + ty * jitter
            pz = zc + h * math.sqrt(max(0.02, 1.0 - min(1.0, abs(u)) ** 2)) + 0.012
            pts.append((px, py, pz))
        stripe_shells.append(sweep3d(
            pts, [0.042] * len(pts), [0.028] * len(pts), segs=s4))
    # haunch and flank stripes
    for (sx, sy, sz, rx_, ry_, ang) in (
        (-1.86, 1.30, 0.925, 0.40, 0.060, 55.0),
        (-1.38, 1.38, 0.945, 0.44, 0.065, 18.0),
        (-1.55, 0.86, 0.945, 0.40, 0.060, -28.0),
        (-1.92, 0.72, 0.905, 0.34, 0.055, 64.0),
        (-1.05, 0.62, 0.920, 0.32, 0.055, -42.0),
        (-1.70, 0.36, 0.860, 0.28, 0.050, 76.0),
        (-0.72, 0.40, 0.965, 0.29, 0.052, 42.0),
        (0.28, -0.60, 0.925, 0.24, 0.050, -15.0),
    ):
        stripe_shells.append(ellipsoid(sx, sy, sz, rx_, ry_, 0.032,
                                       s4, 4, rot_deg=ang))
    # foreleg stripes
    for (sx, sy, sz, rx_, ry_, ang) in (
        (0.30, -0.95, 0.835, 0.22, 0.052, 86.0),
        (0.32, -1.35, 0.775, 0.20, 0.050, 84.0),
        (0.36, -1.78, 0.705, 0.185, 0.048, 86.0),
        (0.40, -2.12, 0.655, 0.17, 0.046, 84.0),
        (0.86, -1.00, 0.835, 0.22, 0.052, -52.0),
        (1.12, -1.38, 0.775, 0.20, 0.050, -50.0),
        (1.32, -1.76, 0.705, 0.185, 0.048, -54.0),
        (1.42, -2.04, 0.655, 0.17, 0.046, -50.0),
        (-0.92, -0.17, 0.645, 0.16, 0.045, 75.0),
        (-1.40, -0.10, 0.660, 0.17, 0.045, 55.0),
    ):
        stripe_shells.append(ellipsoid(sx, sy, sz, rx_, ry_, 0.030,
                                       s4, 4, rot_deg=ang))
    # tail rings and dark tip
    for idx in range(0, len(tail_xy) - 1):
        x0, y0 = tail_xy[idx]
        x1, y1 = tail_xy[idx + 1]
        for f in (0.28, 0.78) if idx < 6 else (0.55,):
            x = x0 + (x1 - x0) * f
            y = y0 + (y1 - y0) * f
            zc = tail_z[idx] + (tail_z[idx + 1] - tail_z[idx]) * f
            hw = tail_w[idx] + (tail_w[idx + 1] - tail_w[idx]) * f
            hh = tail_h[idx] + (tail_h[idx + 1] - tail_h[idx]) * f
            ang = math.degrees(math.atan2(y1 - y0, x1 - x0)) + 90.0
            stripe_shells.append(ellipsoid(x, y, zc + hh * 0.78,
                                           hw * 0.98, 0.058, 0.036,
                                           s4, 4, rot_deg=ang))
    stripe_shells.append(ellipsoid(-1.52, -1.42, 0.60, 0.16, 0.16, 0.115,
                                   s4, 4))

    # Head markings: ears, eyeliner, brow/forehead bars, cheeks, tear lines
    head_stripes = [
        ellipsoid(-0.42, 0.11, 1.20, 0.18, 0.16, 0.13, su, sr),
        ellipsoid(0.42, 0.11, 1.20, 0.18, 0.16, 0.13, su, sr),
        ellipsoid(0.0, -0.10, 1.245, 0.22, 0.042, 0.030, s4, 4),
        ellipsoid(0.0, 0.06, 1.255, 0.19, 0.040, 0.028, s4, 4),
        ellipsoid(0.0, 0.22, 1.225, 0.16, 0.038, 0.028, s4, 4),
        ellipsoid(-0.18, -0.15, 1.215, 0.15, 0.038, 0.028, s4, 4, rot_deg=42.0),
        ellipsoid(0.18, -0.15, 1.215, 0.15, 0.038, 0.028, s4, 4, rot_deg=-42.0),
        ellipsoid(-0.27, 0.24, 1.14, 0.15, 0.038, 0.030, s4, 4, rot_deg=58.0),
        ellipsoid(0.27, 0.24, 1.14, 0.15, 0.038, 0.030, s4, 4, rot_deg=-58.0),
        # dark eye rims and pupils
        ellipsoid(-0.24, -0.365, 1.095, 0.145, 0.060, 0.080, s4, 4),
        ellipsoid(0.24, -0.365, 1.095, 0.145, 0.060, 0.080, s4, 4),
        ellipsoid(-0.232, -0.445, 1.080, 0.036, 0.028, 0.052, s4, 4),
        ellipsoid(0.232, -0.445, 1.080, 0.036, 0.028, 0.052, s4, 4),
        # tear lines from eye toward muzzle
        ellipsoid(-0.30, -0.46, 0.985, 0.045, 0.125, 0.026, s4, 4, rot_deg=24.0),
        ellipsoid(0.30, -0.46, 0.985, 0.045, 0.125, 0.026, s4, 4, rot_deg=-24.0),
        # muzzle/cheek side stripes
        ellipsoid(-0.50, -0.14, 0.94, 0.065, 0.17, 0.032, s4, 4, rot_deg=14.0),
        ellipsoid(0.50, -0.14, 0.94, 0.065, 0.17, 0.032, s4, 4, rot_deg=-14.0),
        ellipsoid(-0.53, 0.10, 0.955, 0.065, 0.155, 0.032, s4, 4, rot_deg=22.0),
        ellipsoid(0.53, 0.10, 0.955, 0.065, 0.155, 0.032, s4, 4, rot_deg=-22.0),
        ellipsoid(-0.41, -0.32, 0.86, 0.060, 0.135, 0.030, s4, 4, rot_deg=28.0),
        ellipsoid(0.41, -0.32, 0.86, 0.060, 0.135, 0.030, s4, 4, rot_deg=-28.0),
        # nostrils and mouth corners
        ellipsoid(-0.048, -0.665, 0.948, 0.028, 0.022, 0.022, 4, 3),
        ellipsoid(0.048, -0.665, 0.948, 0.028, 0.022, 0.022, 4, 3),
        ellipsoid(-0.20, -0.50, 0.805, 0.065, 0.060, 0.038, s4, 4),
        ellipsoid(0.20, -0.50, 0.805, 0.065, 0.060, 0.038, s4, 4),
    ]
    stripe_shells += [H(m) for m in head_stripes]
    emit_shells(out, stripe_shells, group, "vantara_tiger_stripes",
                COLORS["tiger_dark"], "dial", "lacquered", motif_tiger,
                subject_tiger, note)
    return out
