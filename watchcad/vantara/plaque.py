"""Green baguette plaque with a reclining tawny lion and dark mane."""

from __future__ import annotations

import math

from .. import mesh as M
from .common import (
    CAMO_PALETTE, COLORS, SCULPT_NOTE, arc_points, clean_poly, ellipsoid,
    emit, emit_shells, extrude_poly, loop_tube, merge, oriented_ellipsoid, seg,
    smooth_path, sweep_curve, triangulate, tube_along,
)


def _hash01(a: int, b: int, c: int = 0) -> float:
    v = math.sin(a * 12.9898 + b * 78.233 + c * 37.719) * 43758.5453
    return v - math.floor(v)


def _gem_tile(poly: list[tuple[float, float]], z0: float, z1: float,
              z2: float, shrink: float = 0.78) -> M.Mesh:
    """Bevelled baguette tile: prism base plus a smaller faceted crown."""
    pts = clean_poly(poly)
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    inner = [(cx + (x - cx) * shrink, cy + (y - cy) * shrink)
             for x, y in pts]
    return merge([
        extrude_poly(pts, z0, z1),
        extrude_poly(inner, z1 - 0.004, z2),
    ], "baguette")


def _plaque_inner_radius(theta_deg: float, inner_base: float, outer: float,
                         window: tuple[float, float, float],
                         clearance: float, s: float) -> float:
    """Inner radial boundary that clears the lower aperture/tourbillon."""
    th = math.radians(theta_deg)
    cy = float(window[1])
    radius = float(window[2]) + clearance
    b = -2.0 * cy * math.sin(th)
    constant = cy * cy - radius * radius
    disc = b * b - 4.0 * constant
    root = (-b + math.sqrt(max(0.0, disc))) / 2.0
    return max(inner_base, root + 0.10 * s)


def _mosaic_tiles(a0: float, a1: float, inner_at, outer: float,
                  emblem: tuple[float, float], emblem_r: float,
                  corner_a: float, s: float, quality: str):
    """Irregular mixed-size green/white baguette mosaic in polar space."""
    cols = max(14, int(round(26 * (0.72 + 0.28 * seg(10, quality, 4) / 10.0))))
    rows = max(8, int(round(12 * (0.72 + 0.28 * seg(10, quality, 4) / 10.0))))
    t_step = (a1 - a0) / cols
    f_step = 1.0 / rows
    occupied = [[False] * rows for _ in range(cols)]
    shapes = ((1, 1), (2, 1), (1, 2), (2, 1), (1, 2), (2, 2),
              (2, 1), (1, 1), (1, 2), (1, 1))
    tiles: list[tuple[int, list[tuple[float, float]]]] = []
    gap_a = 0.045
    gap_f = 0.018
    for ci in range(cols):
        for ri in range(rows):
            if occupied[ci][ri]:
                continue
            h = _hash01(ci, ri, 5)
            w, hh = shapes[int(h * len(shapes)) % len(shapes)]
            if ci + w > cols or ri + hh > rows:
                w, hh = 1, 1
            if any(occupied[ci + dx][ri + dy]
                   for dx in range(w) for dy in range(hh)):
                w, hh = 1, 1
            for dx in range(w):
                for dy in range(hh):
                    occupied[ci + dx][ri + dy] = True
            jt = (_hash01(ci, ri, 9) - 0.5) * t_step * 0.10
            jf = (_hash01(ci, ri, 13) - 0.5) * f_step * 0.10
            t_lo = a0 + ci * t_step + t_step * gap_a + jt
            t_hi = a0 + (ci + w) * t_step - t_step * gap_a + jt
            f_lo = ri * f_step + f_step * gap_f + jf
            f_hi = (ri + hh) * f_step - f_step * gap_f + jf
            pts: list[tuple[float, float]] = []
            for theta_deg, frac in ((t_lo, f_lo), (t_lo, f_hi),
                                    (t_hi, f_hi), (t_hi, f_lo)):
                r_in = inner_at(theta_deg)
                r = r_in + frac * (outer - r_in)
                pts.append((r * math.cos(math.radians(theta_deg)),
                            r * math.sin(math.radians(theta_deg))))
            mx = sum(p[0] for p in pts) / 4.0
            my = sum(p[1] for p in pts) / 4.0
            theta_mid = (t_lo + t_hi) / 2.0
            if theta_mid < corner_a and math.hypot(
                    mx - emblem[0], my - emblem[1]) < emblem_r + 0.28 * s:
                continue
            if math.hypot(mx - emblem[0], my - emblem[1]) < emblem_r + 0.10 * s:
                continue
            # Structured green density with occasional bright/clear baguettes.
            tone_v = (0.55 * _hash01(ci, ri, 17)
                      + 0.45 * (0.5 + 0.5 * math.sin(
                          0.85 * theta_mid + 0.65 * (f_lo + f_hi) * 5.0)))
            if tone_v < 0.15:
                tone = 0
            elif tone_v < 0.49:
                tone = 1
            elif tone_v < 0.885:
                tone = 2
            else:
                tone = 3
            # sparse clear/white stones scattered through the green field
            if _hash01(ci, ri, 23) > 0.93 and tone in (1, 2):
                tone = 3
            tiles.append((tone, pts))
    return tiles


def build_plaque_lion(layout: dict, stack: dict, quality: str,
                      display_r: float) -> list[M.Mesh]:
    out: list[M.Mesh] = []
    z_base = float(stack.get("z_dial_top", 0.0)) + 0.06
    s = display_r / 18.9952
    motif_plaque = "vantara_scene_plaque"
    motif_lion = "vantara_scene_plaque"
    subject_plaque = "curved_camo_baguette_lion_plaque"
    subject_lion = "reclining_tawny_lion_with_dark_mane"
    group = {"cx": 0.0, "cy": 0.0, "rot": 0.0, "scale": 1.0, "z_base": z_base,
             "z_scale": 2.9}
    su, sr = seg(20, quality, 10), seg(12, quality, 6)
    st = seg(12, quality, 6)
    sf = seg(6, quality, 4)
    note = SCULPT_NOTE

    # ------------------------------------------------------------------
    # Curved bed, irregular baguette mosaic and stepped rose-gold frame
    # ------------------------------------------------------------------
    outer = 17.45 * s
    inner_base = 10.55 * s
    a0, a1 = -62.0, -1.5
    corner_a = -48.5
    window = (float(layout["window"][0]), float(layout["window"][1]),
              float(layout["window"][2]))
    clearance = 0.42 * s

    def inner_at(theta: float) -> float:
        return _plaque_inner_radius(theta, inner_base, outer, window,
                                    clearance, s)

    arc_steps = seg(32, quality, 14)
    outer_arc = arc_points(0.0, 0.0, outer, a0, a1, arc_steps)
    inner_arc = []
    for i in range(arc_steps + 1):
        theta = a1 - (a1 - a0) * i / arc_steps
        r = inner_at(theta)
        inner_arc.append((r * math.cos(math.radians(theta)),
                          r * math.sin(math.radians(theta))))
    bed = extrude_poly(outer_arc + inner_arc, 0.020, 0.100)
    emit(out, bed, group, "vantara_plaque_bed", COLORS["camo_dark"],
         "dial", "polished", motif_plaque, subject_plaque, note)

    # Emblem sits in a solid rose-gold corner plate at the lower tip.
    em_theta = -54.5
    r_in_em = inner_at(em_theta)
    r_em = r_in_em + (outer - r_in_em) * 0.54
    ex = r_em * math.cos(math.radians(em_theta))
    ey = r_em * math.sin(math.radians(em_theta))
    emblem_r = 0.98 * s

    camo_groups: dict[int, list[M.Mesh]] = {i: [] for i in range(4)}
    for tone, poly in _mosaic_tiles(a0, a1, inner_at, outer - 0.17 * s,
                                    (ex, ey), emblem_r, corner_a, s, quality):
        camo_groups[tone].append(
            _gem_tile(poly, 0.085, 0.140, 0.175, shrink=0.84))
    for tone, (name, color) in enumerate(CAMO_PALETTE):
        shells = camo_groups[tone]
        if not shells:
            continue
        emit_shells(out, shells, group, f"vantara_plaque_camo_{name}", color,
                    "dial", "polished", motif_plaque, subject_plaque, note)

    # Solid rose-gold corner plate around the round emblem.
    plate_steps = 8
    corner_pts: list[tuple[float, float]] = []
    for i in range(plate_steps + 1):
        theta = corner_a - 0.5 + (a0 + 0.4 - (corner_a - 0.5)) * i / plate_steps
        r = outer - 0.20 * s
        corner_pts.append((r * math.cos(math.radians(theta)),
                           r * math.sin(math.radians(theta))))
    for i in range(plate_steps + 1):
        theta = a0 + 0.4 + ((corner_a - 0.5) - (a0 + 0.4)) * (
            plate_steps - i) / plate_steps
        r = inner_at(theta) + 0.20 * s
        corner_pts.append((r * math.cos(math.radians(theta)),
                           r * math.sin(math.radians(theta))))
    corner_plate = extrude_poly(corner_pts, 0.070, 0.175)
    emit(out, corner_plate, group, "vantara_plaque_corner",
         COLORS["rose_gold"], "rose_gold", "polished", motif_plaque,
         subject_plaque, note)

    rail_steps = seg(26, quality, 12)
    inner_path = []
    for i in range(rail_steps + 1):
        theta = a0 + (a1 - a0) * i / rail_steps
        r = inner_at(theta) + 0.17 * s
        inner_path.append((r * math.cos(math.radians(theta)),
                           r * math.sin(math.radians(theta))))
    outer_path = arc_points(0.0, 0.0, outer - 0.15 * s, a0, a1, rail_steps)
    frame_shells = [
        tube_along(inner_path, 0.155, [0.135 * s] * len(inner_path),
                   [0.120] * len(inner_path), segs=seg(8, quality, 5)),
        tube_along(outer_path, 0.155, [0.160 * s] * len(outer_path),
                   [0.128] * len(outer_path), segs=seg(8, quality, 5)),
    ]
    lip_path = arc_points(0.0, 0.0, outer - 0.055 * s, a0, a1, rail_steps)
    frame_shells.append(tube_along(
        lip_path, 0.230, [0.048 * s] * len(lip_path),
        [0.052] * len(lip_path), segs=sf))
    for theta, _sgn in ((a0, -1.0), (a1, 1.0)):
        r0 = inner_at(theta) + 0.06 * s
        r1 = outer - 0.06 * s
        p0 = (r0 * math.cos(math.radians(theta)),
              r0 * math.sin(math.radians(theta)))
        p1 = (r1 * math.cos(math.radians(theta)),
              r1 * math.sin(math.radians(theta)))
        frame_shells.append(tube_along([p0, p1], 0.160,
                                       [0.17 * s, 0.17 * s],
                                       [0.122, 0.122], segs=seg(6, quality, 4)))
    emit_shells(out, frame_shells, group, "vantara_plaque_frame",
                COLORS["rose_gold"], "rose_gold", "polished", motif_plaque,
                subject_plaque, note)

    # Circular 4-spoke rose-gold emblem at the lower corner.
    emblem_shells = [
        M.disc(0.82 * s, 0.178, 0.200,
               segments=seg(28, quality, 12)).translated(ex, ey, 0.0),
        M.torus(0.90 * s, 0.110 * s, z=0.215,
                segments=seg(28, quality, 12),
                wire_segments=seg(8, quality, 5)).translated(ex, ey, 0.0),
        ellipsoid(ex, ey, 0.232, 0.175 * s, 0.175 * s, 0.085 * s, su, sr),
    ]
    for k in range(4):
        a = math.radians(45.0 + k * 90.0)
        emblem_shells.append(tube_along(
            [(ex + 0.12 * s * math.cos(a), ey + 0.12 * s * math.sin(a)),
             (ex + 0.66 * s * math.cos(a), ey + 0.66 * s * math.sin(a))],
            0.232, [0.105 * s, 0.080 * s], [0.060, 0.046],
            segs=seg(8, quality, 5)))
    emit_shells(out, emblem_shells, group, "vantara_plaque_emblem",
                COLORS["rose_gold_light"], "rose_gold", "polished",
                motif_plaque, subject_plaque, note)
    emit(out, M.disc(0.70 * s, 0.196, 0.214,
                     segments=seg(24, quality, 10)).translated(ex, ey, 0.0),
         group, "vantara_plaque_emblem_recess", COLORS["gear_dark"], "steel",
         "polished", motif_plaque, subject_plaque, note)
    emit(out, ellipsoid(ex, ey, 0.300, 0.120 * s, 0.120 * s, 0.062 * s,
                        su, sr), group, "vantara_plaque_emblem_stone",
         COLORS["gold_light"], "gold", "polished", motif_plaque,
         subject_plaque, note)

    # ------------------------------------------------------------------
    # Lion: head toward the inner/upper corner, body diagonal across the
    # plaque and tail curling toward the lower emblem.
    # ------------------------------------------------------------------
    lion_r = 13.35 * s
    lion_angle_deg = -32.0
    lion_angle = math.radians(lion_angle_deg)
    lion_group = {
        "cx": lion_r * math.cos(lion_angle),
        "cy": lion_r * math.sin(lion_angle),
        "rot": 32.0, "scale": s * 1.38, "z_base": z_base,
        "z_scale": 3.0,
    }

    # Torso: full rump, slightly tucked waist, deep chest and neck.
    torso_ctrl = [
        (0.0, -1.52, 0.56), (0.0, -1.18, 0.59), (0.0, -0.80, 0.60),
        (0.0, -0.36, 0.595), (0.0, 0.06, 0.60), (0.0, 0.46, 0.615),
        (0.0, 0.82, 0.64), (0.0, 1.04, 0.68),
    ]
    torso_w_ctrl = [0.40, 0.70, 0.74, 0.62, 0.64, 0.68, 0.55, 0.38]
    torso_h_ctrl = [0.19, 0.28, 0.30, 0.265, 0.27, 0.29, 0.26, 0.19]
    torso_z_ctrl = [0.54, 0.58, 0.595, 0.595, 0.60, 0.625, 0.665, 0.705]
    torso = smooth_path(torso_ctrl, 3)
    n_t = len(torso)
    tw = [torso_w_ctrl[min(len(torso_w_ctrl) - 1,
                           int(round(i * (len(torso_w_ctrl) - 1) / (n_t - 1))))]
          for i in range(n_t)]
    th = [torso_h_ctrl[min(len(torso_h_ctrl) - 1,
                           int(round(i * (len(torso_h_ctrl) - 1) / (n_t - 1))))]
          for i in range(n_t)]
    tz = [torso_z_ctrl[min(len(torso_z_ctrl) - 1,
                           int(round(i * (len(torso_z_ctrl) - 1) / (n_t - 1))))]
          for i in range(n_t)]
    body_shells = [
        tube_along([(x, y) for x, y, _ in torso], tz, tw, th, segs=st),
        ellipsoid(0.02, -1.00, 0.59, 0.72, 0.74, 0.285, su, sr),
        ellipsoid(0.02, 0.46, 0.62, 0.67, 0.56, 0.285, su, sr),
        ellipsoid(0.0, 0.88, 0.69, 0.51, 0.42, 0.24, su, sr),
    ]
    emit_shells(out, body_shells, lion_group, "vantara_lion_body",
                COLORS["lion_tan"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    # Muscular folded hind legs and forward-stretched forelegs with claws.
    leg_shells = []
    claw_shells = []
    # foreleg on the outer side, stretched forward past the head
    fore_a = [(-0.50, 0.44, 0.60), (-0.68, 0.86, 0.50),
              (-0.79, 1.30, 0.40), (-0.82, 1.68, 0.35),
              (-0.76, 1.90, 0.33)]
    leg_shells.append(sweep_curve(
        fore_a, [0.28, 0.25, 0.215, 0.19, 0.17],
        [0.235, 0.215, 0.180, 0.155, 0.135], segs=st, steps=3))
    leg_shells.append(ellipsoid(-0.74, 1.99, 0.33, 0.255, 0.255, 0.125,
                                su, sr, rot_deg=-8.0))
    for k in (-1, 0, 1):
        tx = -0.74 + k * 0.115
        leg_shells.append(ellipsoid(tx, 2.14, 0.335, 0.078, 0.105, 0.072,
                                    sf, 4))
        claw_shells.append(oriented_ellipsoid(
            tx, 2.25, 0.305, 0.040, 0.088, 0.050, rz_deg=k * 5.0,
            seg_u=sf, rings=4))
    # foreleg closer to the chest, bent inward
    fore_b = [(0.48, 0.42, 0.60), (0.69, 0.78, 0.50),
              (0.70, 1.14, 0.40), (0.56, 1.40, 0.35),
              (0.40, 1.54, 0.33)]
    leg_shells.append(sweep_curve(
        fore_b, [0.26, 0.24, 0.205, 0.18, 0.16],
        [0.225, 0.205, 0.175, 0.150, 0.130], segs=st, steps=3))
    leg_shells.append(ellipsoid(0.36, 1.63, 0.33, 0.245, 0.235, 0.12,
                                su, sr, rot_deg=-26.0))
    for k in (-1, 0, 1):
        ox = 0.36 + k * 0.105 * 0.90 - 0.10 * 0.44
        oy = 1.63 + k * 0.105 * 0.44 - 0.10 * 0.90
        leg_shells.append(ellipsoid(ox, oy, 0.335, 0.075, 0.100, 0.070,
                                    sf, 4, rot_deg=-26.0))
        claw_shells.append(oriented_ellipsoid(
            ox + 0.02, oy + 0.085, 0.305, 0.038, 0.082, 0.048,
            rz_deg=-26.0 + k * 5.0, seg_u=sf, rings=4))
    # folded hind legs tucked along the flank, paws pointing forward
    for side, xout, ypaw, ang in (
        (-1.0, -0.86, 0.10, 8.0), (1.0, 0.84, -0.06, -10.0)):
        leg_shells.append(sweep_curve(
            [(side * 0.42, -0.92, 0.48), (side * 0.50, -0.66, 0.43),
             (side * 0.48, -0.34, 0.40), (side * 0.42, -0.02, 0.375),
             (side * 0.38, ypaw + 0.10, 0.36)],
            [0.28, 0.245, 0.21, 0.18, 0.155],
            [0.22, 0.195, 0.17, 0.145, 0.125], segs=st, steps=3))
        leg_shells.append(ellipsoid(side * 0.38, ypaw + 0.16, 0.35,
                                    0.21, 0.21, 0.11, su, sr,
                                    rot_deg=side * 4.0))
        for k in (-1, 0, 1):
            tx = side * 0.38 + k * 0.10
            leg_shells.append(ellipsoid(tx, ypaw + 0.28, 0.352, 0.070, 0.095,
                                        0.065, sf, 4))
            claw_shells.append(oriented_ellipsoid(
                tx, ypaw + 0.375, 0.322, 0.035, 0.078, 0.045,
                rz_deg=k * 4.0, seg_u=sf, rings=4))
    emit_shells(out, leg_shells, lion_group, "vantara_lion_legs",
                COLORS["lion_mid"], "dial", "lacquered", motif_lion,
                subject_lion, note)
    emit_shells(out, claw_shells, lion_group, "vantara_lion_claws",
                COLORS["lion_claw"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    # ------------------------------------------------------------------
    # Voluminous dark mane framing the face, with wavy locks and ridges
    # ------------------------------------------------------------------
    mane_shells = [
        ellipsoid(0.0, 1.00, 0.70, 0.80, 0.56, 0.24, su, sr),
        ellipsoid(0.0, 0.78, 0.56, 0.76, 0.38, 0.20, su, sr),
        ellipsoid(0.0, 1.30, 0.86, 0.58, 0.26, 0.17, su, sr),
    ]
    lock_paths: list[tuple[list[tuple[float, float, float]],
                           list[float], list[float]]] = []
    one_side_locks = [
        # crown roll from forehead back over the ear
        ([(0.10, 1.42, 1.12), (0.34, 1.34, 1.12), (0.62, 1.14, 1.00),
          (0.84, 0.86, 0.84), (0.92, 0.54, 0.68)],
         [0.15, 0.19, 0.19, 0.16, 0.11], [0.11, 0.13, 0.13, 0.11, 0.08]),
        # side ruff framing the cheek
        ([(0.44, 1.46, 0.94), (0.70, 1.26, 0.86), (0.88, 0.94, 0.76),
          (0.94, 0.62, 0.64), (0.84, 0.34, 0.54)],
         [0.14, 0.18, 0.18, 0.15, 0.10], [0.11, 0.13, 0.13, 0.11, 0.08]),
        # lower chest ruff
        ([(0.24, 1.30, 0.68), (0.50, 1.06, 0.60), (0.68, 0.72, 0.52),
          (0.68, 0.40, 0.47), (0.52, 0.20, 0.44)],
         [0.13, 0.16, 0.16, 0.13, 0.09], [0.10, 0.12, 0.12, 0.10, 0.07]),
        # inner top wave behind the forehead
        ([(0.06, 1.32, 1.10), (0.24, 1.08, 1.06), (0.46, 0.80, 0.94),
          (0.64, 0.52, 0.78)],
         [0.12, 0.16, 0.16, 0.11], [0.09, 0.11, 0.11, 0.08]),
    ]
    for pts, w, d in one_side_locks:
        lock_paths.append((pts, w, d))
        lock_paths.append(([(-x_, y_, z_) for x_, y_, z_ in pts], w, d))
    for side in (-1.0, 1.0):
        mane_shells.append(ellipsoid(
            side * 0.66, 0.70, 0.62, 0.34, 0.62, 0.25, su, sr,
            rot_deg=side * 14.0))
    for pts, w, d in lock_paths:
        mane_shells.append(sweep_curve(pts, w, d, segs=st, steps=3))
    emit_shells(out, mane_shells, lion_group, "vantara_lion_mane",
                COLORS["lion_dark"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    highlight_shells = []
    for pts, w, d in lock_paths:
        ridged = [(x, y, z + 0.075) for x, y, z in pts[:4]]
        hw = [max(0.028, v * 0.28) for v in w[:4]]
        hd = [max(0.024, v * 0.26) for v in d[:4]]
        highlight_shells.append(sweep_curve(
            ridged, hw, hd, segs=sf, steps=3))
    for side in (-1.0, 1.0):
        highlight_shells.append(sweep_curve(
            [(side * 0.16, 1.24, 1.06), (side * 0.40, 1.02, 0.99),
             (side * 0.62, 0.74, 0.86), (side * 0.74, 0.46, 0.72)],
            [0.055, 0.058, 0.050, 0.034],
            [0.040, 0.042, 0.036, 0.025], segs=sf, steps=3))
    emit_shells(out, highlight_shells, lion_group,
                "vantara_lion_mane_highlights", COLORS["lion_hi"], "dial",
                "lacquered", motif_lion, subject_lion, note)

    # ------------------------------------------------------------------
    # Head: skull, cheeks, rounded ears, muzzle, amber eyes and nose
    # ------------------------------------------------------------------
    head_shells = [
        ellipsoid(0.0, 1.52, 0.96, 0.64, 0.60, 0.32, su, sr),
        ellipsoid(0.0, 1.88, 1.02, 0.39, 0.40, 0.21, su, sr),
    ]
    for side in (-1.0, 1.0):
        head_shells.append(ellipsoid(side * 0.45, 1.60, 0.82, 0.25, 0.29,
                                     0.21, su, sr))
        head_shells.append(oriented_ellipsoid(
            side * 0.52, 1.42, 1.205, 0.195, 0.155, 0.150,
            rz_deg=side * 14.0, seg_u=su, rings=sr))
    for shell in head_shells:
        shell.translated(0.0, 0.13, 0.0)
    emit_shells(out, head_shells, lion_group, "vantara_lion_head",
                COLORS["lion_tan"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    muzzle_shells = [
        ellipsoid(0.0, 1.88, 0.87, 0.32, 0.34, 0.21, su, sr),
        ellipsoid(0.0, 2.03, 0.76, 0.19, 0.17, 0.10, su, sr),
    ]
    for side in (-1.0, 1.0):
        muzzle_shells.append(ellipsoid(side * 0.155, 1.99, 0.83,
                                       0.215, 0.205, 0.160, su, sr))
    for shell in muzzle_shells:
        shell.translated(0.0, 0.13, 0.0)
    emit_shells(out, muzzle_shells, lion_group, "vantara_lion_muzzle",
                COLORS["lion_light"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    # inner ears
    ear_inner = []
    for side in (-1.0, 1.0):
        ear_inner.append(oriented_ellipsoid(
            side * 0.52, 1.53, 1.205, 0.110, 0.050, 0.085,
            rz_deg=side * 14.0, seg_u=sf, rings=4))
    for shell in ear_inner:
        shell.translated(0.0, 0.13, 0.0)
    emit_shells(out, ear_inner, lion_group, "vantara_lion_ear_inner",
                COLORS["lion_dark"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    eye_shells = []
    for side in (-1.0, 1.0):
        eye_shells.append(oriented_ellipsoid(
            side * 0.275, 1.985, 1.115, 0.108, 0.058, 0.082,
            rz_deg=side * -17.0, seg_u=su, rings=sr))
    for shell in eye_shells:
        shell.translated(0.0, 0.13, 0.0)
    emit_shells(out, eye_shells, lion_group, "vantara_lion_eyes",
                COLORS["lion_eye"], "dial", "lacquered", motif_lion,
                subject_lion, note)
    pupil_shells = [
        oriented_ellipsoid(side * 0.268, 2.035, 1.115, 0.036, 0.022, 0.060,
                           rz_deg=side * -17.0, seg_u=sf, rings=4)
        for side in (-1.0, 1.0)
    ]
    for shell in pupil_shells:
        shell.translated(0.0, 0.13, 0.0)
    emit_shells(out, pupil_shells, lion_group, "vantara_lion_pupils",
                COLORS["lion_pupil"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    face_shells = [
        ellipsoid(0.0, 2.250, 0.955, 0.105, 0.062, 0.062, su, sr),
        ellipsoid(0.0, 2.275, 0.970, 0.070, 0.042, 0.040, su, sr),
        ellipsoid(-0.044, 2.282, 0.942, 0.024, 0.019, 0.019, 4, 3),
        ellipsoid(0.044, 2.282, 0.942, 0.024, 0.019, 0.019, 4, 3),
    ]
    for side in (-1.0, 1.0):
        # brow ridge only above the amber eye; the eye stays proud of the face
        face_shells.append(oriented_ellipsoid(
            side * 0.295, 1.950, 1.205, 0.135, 0.060, 0.034,
            rz_deg=side * -17.0, seg_u=sf, rings=4))
        # mouth line from nose down and around the muzzle
        face_shells.append(sweep_curve(
            [(side * 0.012, 2.225, 0.805), (side * 0.080, 2.190, 0.710),
             (side * 0.185, 2.110, 0.674), (side * 0.280, 2.030, 0.702),
             (side * 0.322, 1.965, 0.760)],
            [0.025, 0.026, 0.025, 0.022, 0.016],
            [0.025, 0.026, 0.025, 0.022, 0.016], segs=sf, steps=3))
        # whisker pads' dark dots
        for (wx, wy, wz, wr) in (
            (0.190, 2.115, 0.795, 0.020),
            (0.265, 2.080, 0.780, 0.018),
            (0.150, 2.070, 0.800, 0.018),
            (0.225, 2.040, 0.790, 0.016),
        ):
            face_shells.append(ellipsoid(
                side * wx, wy, wz, wr, wr, wr * 0.72, 4, 3))
    face_shells.append(sweep_curve(
        [(0.0, 2.225, 0.805), (0.0, 2.165, 0.710), (0.0, 2.095, 0.680)],
        [0.022, 0.023, 0.019], [0.022, 0.023, 0.019], segs=sf, steps=2))
    for shell in face_shells:
        shell.translated(0.0, 0.13, 0.0)
    emit_shells(out, face_shells, lion_group, "vantara_lion_face",
                COLORS["lion_nose"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    # ------------------------------------------------------------------
    # Tail: thick tan tail curving down toward the lower emblem, with
    # dark rings and a tufted tip
    # ------------------------------------------------------------------
    tail_pts = [(-0.10, -1.48, 0.50), (-0.42, -1.92, 0.42),
                (-1.05, -2.30, 0.34), (-1.95, -2.42, 0.28),
                (-2.85, -2.34, 0.26), (-3.52, -2.46, 0.26),
                (-3.90, -2.86, 0.27), (-3.78, -3.24, 0.29),
                (-3.28, -3.34, 0.31), (-2.82, -3.10, 0.34)]
    tail_w = [0.185, 0.170, 0.150, 0.132, 0.120, 0.112, 0.108, 0.105,
              0.100, 0.088]
    tail_h = [0.160, 0.150, 0.136, 0.122, 0.112, 0.105, 0.100, 0.096,
              0.090, 0.078]
    emit(out, sweep_curve(tail_pts, tail_w, tail_h, segs=st, steps=3),
         lion_group, "vantara_lion_tail", COLORS["lion_tan"], "dial",
         "lacquered", motif_lion, subject_lion, note)

    # darker tail rings near the tuft, wrapping the end of the tail
    ring_shells = []
    smoothed = smooth_path(tail_pts, 3)
    for idx in (14, 17, 20, 23):
        if idx + 1 >= len(smoothed):
            continue
        x0, y0, z0 = smoothed[idx]
        x1, y1, z1 = smoothed[idx + 1]
        ang = math.degrees(math.atan2(y1 - y0, x1 - x0)) + 90.0
        ring_shells.append(ellipsoid(
            (x0 + x1) / 2.0, (y0 + y1) / 2.0, (z0 + z1) / 2.0 + 0.010,
            0.135, 0.055, 0.085, sf, 4, rot_deg=ang))
    emit_shells(out, ring_shells, lion_group, "vantara_lion_tail_rings",
                COLORS["lion_mid"], "dial", "lacquered", motif_lion,
                subject_lion, note)

    tuft_shells = [
        oriented_ellipsoid(-2.66, -2.98, 0.385, 0.20, 0.32, 0.155,
                           rz_deg=38.0, seg_u=su, rings=sr),
        oriented_ellipsoid(-2.48, -2.82, 0.40, 0.14, 0.23, 0.13,
                           rz_deg=42.0, seg_u=su, rings=sr),
        sweep_curve([(-2.82, -3.10, 0.40), (-2.58, -2.92, 0.42),
                     (-2.36, -2.72, 0.42)],
                    [0.060, 0.055, 0.040], [0.050, 0.045, 0.035],
                    segs=sf, steps=2),
    ]
    emit_shells(out, tuft_shells, lion_group, "vantara_lion_tail_tuft",
                COLORS["lion_dark"], "dial", "lacquered", motif_lion,
                subject_lion, note)
    return out
