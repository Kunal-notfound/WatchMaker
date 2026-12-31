"""Seated tropical-shirt figure on a carved oval-back gold throne."""

from __future__ import annotations

import math

from .. import mesh as M
from .common import (
    COLORS, SCULPT_NOTE, ellipse_points, ellipsoid, emit, emit_shells,
    extrude_poly, leaf_patch, loft_z, loop_tube, merge, oriented_ellipsoid,
    ring_xy, seg, smooth_path, sweep3d, sweep_curve,
)

# Shirt torso rings: (z, rx, ry) around centre (0, -0.08).
_SHIRT_RINGS = (
    (0.48, 0.54, 0.39), (0.56, 0.64, 0.45), (0.68, 0.72, 0.49),
    (0.80, 0.76, 0.50), (0.89, 0.72, 0.45), (0.95, 0.58, 0.36),
    (0.98, 0.38, 0.26), (1.00, 0.24, 0.18),
)
_SHIRT_CY = -0.08


def _shirt_radii(z: float) -> tuple[float, float]:
    rings = _SHIRT_RINGS
    if z <= rings[0][0]:
        return rings[0][1], rings[0][2]
    if z >= rings[-1][0]:
        return rings[-1][1], rings[-1][2]
    for (z0, rx0, ry0), (z1, rx1, ry1) in zip(rings, rings[1:]):
        if z0 <= z <= z1:
            t = (z - z0) / (z1 - z0)
            return rx0 + (rx1 - rx0) * t, ry0 + (ry1 - ry0) * t
    return rings[-1][1], rings[-1][2]


def _shirt_front_y(x: float, z: float) -> float:
    rx, ry = _shirt_radii(z)
    v = 1.0 - (x / max(0.05, rx)) ** 2
    return _SHIRT_CY - ry * math.sqrt(max(0.04, min(1.0, v)))


def _front_leaf(cx: float, cz: float, length: float, width: float,
                angle_deg: float, thickness: float = 0.030) -> M.Mesh:
    """Leaf print lying on the curved shirt front (XZ plane, facing -Y)."""
    leaf = leaf_patch(0.0, 0.0, 0.0, length, width, angle_deg,
                      thickness=thickness, points=8)
    leaf.rotated("x", 90.0)
    leaf.translated(cx, _shirt_front_y(cx, cz) - 0.004, cz)
    return leaf


def build_throne_figure(group: dict, quality: str) -> list[M.Mesh]:
    out: list[M.Mesh] = []
    motif_man = "vantara_scene_figurine"
    motif_throne = "vantara_scene_throne"
    subject = "seated_figure_on_carved_gold_throne"
    subject_throne = "carved_oval_back_gold_throne"
    su, sr = seg(20, quality, 10), seg(12, quality, 6)
    st = seg(12, quality, 6)
    sf = seg(6, quality, 4)
    note = SCULPT_NOTE

    # ------------------------------------------------------------------
    # Black lacquer plinth, front button and thin gold lower trim
    # ------------------------------------------------------------------
    base_poly = ring_xy(0.0, -0.30, 2.15, 2.05, 32, power=0.36)
    base = extrude_poly(base_poly, 0.02, 0.15)
    button = merge([
        M.disc(0.20, 0.148, 0.185, segments=seg(24, quality, 12)).translated(
            0.0, -2.02, 0.0),
        M.torus(0.22, 0.032, z=0.18, segments=seg(20, quality, 10),
                wire_segments=sf).translated(0.0, -2.02, 0.0),
    ], "plinth_button")
    emit(out, merge([base, button], "vantara_throne_base"), group,
         "vantara_throne_base", COLORS["plinth"], "dial", "lacquered",
         motif_throne, subject_throne, note)
    trim = loop_tube(ring_xy(0.0, -0.30, 2.10, 2.00, 36, power=0.36),
                     0.155, 0.038, 0.028, segs=sf)
    emit(out, trim, group, "vantara_throne_plinth_trim", COLORS["gold_dark"],
         "gold", "polished", motif_throne, subject_throne, note)

    # ------------------------------------------------------------------
    # Throne back: oval gold plate, raised rolled rim, filigree and crest
    # ------------------------------------------------------------------
    back_plate = extrude_poly(
        ellipse_points(0.0, 0.95, 0.94, 1.12, seg(28, quality, 14)),
        0.42, 1.10)
    rim_path = ellipse_points(0.0, 0.95, 0.96, 1.14, seg(32, quality, 16))
    frame_back = loop_tube(rim_path, 1.12, 0.105, 0.115, segs=st)
    beaded = []
    n_bead = seg(30, quality, 14)
    for i in range(n_bead):
        a = 2.0 * math.pi * i / n_bead
        beaded.append(ellipsoid(0.97 * math.cos(a), 0.95 + 1.15 * math.sin(a),
                                1.19, 0.062, 0.062, 0.052, sf, 4))
    # Seat cushion: broad superellipse cushion plus a small lumbar pad.
    seat = merge([
        ellipsoid(0.0, -0.18, 0.54, 1.00, 0.86, 0.105, su, sr),
        ellipsoid(0.0, 0.34, 0.62, 0.66, 0.34, 0.07, su, sr),
    ], "seat")
    emit(out, seat, group,
         "vantara_throne_cushion", COLORS["cushion"],
         "dial", "matte", motif_throne, subject_throne, note)

    # Armrests, arm pads, carved cabriole legs, apron and crest ornaments.
    frame_shells = [frame_back, back_plate] + beaded
    pad_shells = []
    for side in (-1.0, 1.0):
        arm = sweep_curve(
            [(side * 0.98, 0.36, 0.72), (side * 1.08, -0.02, 0.80),
             (side * 1.08, -0.56, 0.80), (side * 1.02, -0.96, 0.78),
             (side * 0.90, -1.14, 0.74), (side * 0.80, -1.02, 0.70)],
            [0.155, 0.145, 0.14, 0.13, 0.11, 0.085],
            [0.125, 0.12, 0.12, 0.11, 0.10, 0.08],
            segs=st, steps=2)
        frame_shells.append(arm)
        scroll = loop_tube(ellipse_points(side * 0.92, -1.04, 0.16, 0.165, 16),
                           0.76, 0.045, 0.045, segs=sf)
        frame_shells.append(scroll)
        pad_shells.append(ellipsoid(side * 1.03, -0.42, 0.86, 0.16, 0.42, 0.08,
                                    su, sr))
        # carved front cabriole support and foot
        frame_shells.append(sweep_curve(
            [(side * 0.98, 0.26, 0.68), (side * 1.04, 0.00, 0.58),
             (side * 1.06, -0.48, 0.45), (side * 1.02, -0.92, 0.30),
             (side * 1.06, -1.20, 0.18), (side * 1.14, -1.34, 0.10)],
            [0.17, 0.16, 0.15, 0.14, 0.125, 0.11],
            [0.12, 0.115, 0.11, 0.10, 0.09, 0.08], segs=st, steps=2))
        frame_shells.append(ellipsoid(side * 1.15, -1.33, 0.09, 0.15, 0.15, 0.075,
                                      su, sr))
        # rear leg tucked under the oval back
        frame_shells.append(sweep_curve(
            [(side * 0.82, 0.86, 0.58), (side * 0.88, 0.96, 0.36),
             (side * 0.88, 1.00, 0.14)],
            [0.16, 0.14, 0.12], [0.11, 0.10, 0.09], segs=st, steps=2))
    apron = sweep_curve(
        [(-1.08, -1.14, 0.46), (-0.54, -1.22, 0.45), (0.0, -1.25, 0.44),
         (0.54, -1.22, 0.45), (1.08, -1.14, 0.46)],
        [0.10, 0.095, 0.095, 0.095, 0.10],
        [0.085, 0.085, 0.085, 0.085, 0.085], segs=st, steps=2)
    frame_shells += [
        apron,
        ellipsoid(0.0, -1.25, 0.54, 0.21, 0.11, 0.085, su, sr),
        oriented_ellipsoid(0.0, 2.10, 1.16, 0.24, 0.14, 0.085, seg_u=su, rings=sr),
    ]
    emit_shells(out, frame_shells, group, "vantara_throne_frame",
                COLORS["gold"], "gold", "polished", motif_throne,
                subject_throne, note)
    emit_shells(out, pad_shells, group, "vantara_throne_arm_pads",
                COLORS["cushion"], "dial", "matte", motif_throne,
                subject_throne, note)

    # Openwork scroll relief on the back plate (a separate highlight colour).
    filigree: list[M.Mesh] = []
    inner_ring = loop_tube(ellipse_points(0.0, 0.95, 0.72, 0.90, 28),
                           1.145, 0.050, 0.045, segs=sf)
    filigree.append(inner_ring)
    for side in (-1.0, 1.0):
        filigree.append(loop_tube(
            ellipse_points(side * 0.56, 0.30, 0.17, 0.22, 14),
            1.12, 0.046, 0.042, segs=sf))
        filigree.append(loop_tube(
            ellipse_points(side * 0.55, 0.94, 0.18, 0.23, 14),
            1.12, 0.046, 0.042, segs=sf))
        filigree.append(sweep_curve(
            [(side * 0.10, 0.44, 1.16), (side * 0.26, 0.60, 1.165),
             (side * 0.40, 0.82, 1.16), (side * 0.36, 1.08, 1.15),
             (side * 0.18, 1.26, 1.14)],
            [0.05, 0.048, 0.046, 0.042, 0.036],
            [0.040, 0.040, 0.038, 0.036, 0.032], segs=sf, steps=2))
        filigree.append(loop_tube(
            ellipse_points(side * 0.16, 1.86, 0.12, 0.14, 12),
            1.12, 0.044, 0.040, segs=sf))
    filigree.append(oriented_ellipsoid(0.0, 1.72, 1.155, 0.18, 0.28, 0.060,
                                       seg_u=su, rings=sr))
    filigree.append(oriented_ellipsoid(0.0, 2.10, 1.18, 0.24, 0.14, 0.070,
                                       seg_u=su, rings=sr))
    emit_shells(out, filigree, group, "vantara_throne_filigree",
                COLORS["gold_light"], "gold", "polished", motif_throne,
                subject_throne, note)

    # ------------------------------------------------------------------
    # Figure: brown trousers and shoes
    # ------------------------------------------------------------------
    trouser_shells = [
        ellipsoid(0.0, -0.24, 0.56, 0.60, 0.40, 0.17, su, sr),
    ]
    for side in (-1.0, 1.0):
        trouser_shells.append(sweep_curve(
            [(side * 0.28, -0.32, 0.57), (side * 0.35, -0.68, 0.60),
             (side * 0.38, -0.98, 0.60), (side * 0.40, -1.18, 0.50),
             (side * 0.42, -1.34, 0.32)],
            [0.27, 0.27, 0.24, 0.20, 0.17],
            [0.18, 0.185, 0.17, 0.15, 0.14], segs=seg(12, quality, 6),
            steps=3))
        # soft pressed crease along the front of each thigh
        trouser_shells.append(sweep_curve(
            [(side * 0.28, -0.56, 0.755), (side * 0.35, -0.84, 0.785),
             (side * 0.38, -1.04, 0.765)],
            [0.045, 0.040, 0.032], [0.026, 0.024, 0.020],
            segs=sf, steps=2))
    emit_shells(out, trouser_shells, group, "vantara_figurine_trousers",
                COLORS["trouser"], "dial", "lacquered", motif_man, subject, note)
    shoe_shells = []
    for side in (-1.0, 1.0):
        shoe_shells.append(oriented_ellipsoid(
            side * 0.44, -1.52, 0.22, 0.245, 0.38, 0.14,
            rx_deg=-7.0, seg_u=su, rings=sr))
        shoe_shells.append(oriented_ellipsoid(
            side * 0.44, -1.50, 0.225, 0.20, 0.27, 0.105,
            rx_deg=-10.0, seg_u=su, rings=sr))
        shoe_shells.append(ellipsoid(side * 0.44, -1.50, 0.105, 0.255, 0.39,
                                     0.035, su, sr))
    emit_shells(out, shoe_shells, group, "vantara_figurine_shoes",
                COLORS["shoe"], "dial", "lacquered", motif_man, subject, note)

    # ------------------------------------------------------------------
    # Torso: shaped tropical shirt with sleeves, collar, buttons and print
    # ------------------------------------------------------------------
    rings = [(z, 0.0, _SHIRT_CY, rx, ry, 0.0) for z, rx, ry in _SHIRT_RINGS]
    torso = merge([
        loft_z(rings, segs=seg(20, quality, 10), power=0.92),
        sweep_curve([(-0.64, -0.05, 0.88), (-0.84, -0.12, 0.84),
                     (-0.98, -0.20, 0.80), (-1.04, -0.24, 0.78)],
                    [0.30, 0.29, 0.26, 0.24], [0.25, 0.24, 0.22, 0.20],
                    segs=seg(10, quality, 6), steps=2),
        sweep_curve([(0.64, -0.05, 0.88), (0.84, -0.12, 0.84),
                     (0.98, -0.20, 0.80), (1.04, -0.24, 0.78)],
                    [0.30, 0.29, 0.26, 0.24], [0.25, 0.24, 0.22, 0.20],
                    segs=seg(10, quality, 6), steps=2),
    ], "shirt")
    emit(out, torso, group, "vantara_figurine_body", COLORS["shirt"], "dial",
         "lacquered", motif_man, subject, note)

    # Blue print leaves scattered across the shaped chest and short sleeves.
    pattern_yellow: list[M.Mesh] = []
    pattern_green: list[M.Mesh] = []
    idx = 0
    for row, z0 in enumerate((0.60, 0.68, 0.76, 0.84, 0.92, 0.99)):
        xs = (-0.56, -0.38, -0.20, 0.20, 0.38, 0.56) if row % 2 == 0 else \
             (-0.47, -0.29, -0.11, 0.11, 0.29, 0.47)
        for x0 in xs:
            rx, _ = _shirt_radii(z0)
            if abs(x0) > rx * 0.90:
                continue
            ang = 25.0 + ((idx * 47) % 70)
            leaf = _front_leaf(x0, z0, 0.22, 0.105, ang, thickness=0.016)
            (pattern_green if idx % 3 == 0 else pattern_yellow).append(leaf)
            idx += 1
    # A few print leaves on the upper sleeves.
    for (x0, y0, z0, ang, green) in (
        (-0.82, -0.14, 1.055, 20.0, False), (-0.96, -0.22, 1.005, 65.0, True),
        (-0.86, -0.22, 0.985, 42.0, False), (0.82, -0.14, 1.055, 30.0, True),
        (0.96, -0.22, 1.005, 70.0, False), (0.86, -0.22, 0.985, 35.0, False),
    ):
        leaf = ellipsoid(x0, y0, z0, 0.115, 0.060, 0.028,
                         seg(8, quality, 4), seg(4, quality, 3), rot_deg=ang)
        (pattern_green if green else pattern_yellow).append(leaf)
    emit_shells(out, pattern_yellow, group, "vantara_figurine_shirt_pattern",
                COLORS["pattern"], "dial", "lacquered", motif_man, subject, note)
    emit_shells(out, pattern_green, group,
                "vantara_figurine_shirt_pattern_accent", COLORS["pattern_accent"],
                "dial", "lacquered", motif_man, subject, note)

    # Collar flaps, button placket and buttons.
    collar_shells = [
        oriented_ellipsoid(-0.17, -0.34, 1.005, 0.16, 0.10, 0.050,
                           rz_deg=28.0, seg_u=su, rings=sr),
        oriented_ellipsoid(0.17, -0.34, 1.005, 0.16, 0.10, 0.050,
                           rz_deg=-28.0, seg_u=su, rings=sr),
    ]
    placket_pts = [(0.0, _shirt_front_y(0.0, z) - 0.018, z)
                   for z in (0.52, 0.60, 0.68, 0.76, 0.84, 0.90)]
    collar_shells.append(sweep_curve(
        placket_pts, [0.070, 0.068, 0.066, 0.064, 0.060, 0.055],
        [0.028, 0.028, 0.026, 0.026, 0.024, 0.022], segs=sf, steps=2))
    emit_shells(out, collar_shells, group, "vantara_figurine_collar",
                COLORS["shirt_light"], "dial", "lacquered", motif_man, subject,
                note)

    button_shells = []
    for z in (0.58, 0.66, 0.74, 0.82, 0.88):
        button_shells.append(ellipsoid(
            0.0, _shirt_front_y(0.0, z) - 0.050, z, 0.058, 0.038, 0.058,
            seg(10, quality, 5), seg(4, quality, 3)))
    emit_shells(out, button_shells, group, "vantara_figurine_buttons",
                COLORS["button"], "dial", "lacquered", motif_man, subject, note)

    # ------------------------------------------------------------------
    # Arms and articulated hands: right arm gestures palm-up to his right,
    # left hand rests relaxed over the armrest.
    # ------------------------------------------------------------------
    arm_shells = [
        # right arm (viewer-left): raised, elbow bent, palm up
        sweep_curve([(-0.98, -0.20, 0.86), (-1.10, -0.36, 0.82),
                     (-1.18, -0.54, 0.86), (-1.24, -0.68, 0.92)],
                    [0.205, 0.185, 0.16, 0.14], [0.19, 0.17, 0.15, 0.13],
                    segs=seg(10, quality, 6), steps=3),
        # left arm (viewer-right): forearm rests forward on the armrest
        sweep_curve([(0.98, -0.20, 0.86), (1.06, -0.36, 0.86),
                     (1.04, -0.56, 0.88), (1.02, -0.72, 0.86)],
                    [0.205, 0.185, 0.16, 0.14], [0.19, 0.17, 0.15, 0.13],
                    segs=seg(10, quality, 6), steps=3),
    ]
    emit_shells(out, arm_shells, group, "vantara_figurine_arms", COLORS["skin"],
                "dial", "lacquered", motif_man, subject, note)

    hand_shells = [
        # right open palm, facing upward
        ellipsoid(-1.28, -0.78, 0.955, 0.165, 0.19, 0.075, su, sr, rot_deg=18.0),
        # left hand resting over the armrest front
        ellipsoid(1.00, -0.82, 0.845, 0.155, 0.17, 0.095, su, sr, rot_deg=-14.0),
    ]
    right_digits = (
        [(-1.34, -0.86, 0.965), (-1.46, -0.98, 0.975), (-1.57, -1.08, 0.98)],
        [(-1.28, -0.90, 0.97), (-1.38, -1.04, 0.98), (-1.47, -1.16, 0.985)],
        [(-1.22, -0.90, 0.965), (-1.30, -1.04, 0.975), (-1.37, -1.16, 0.98)],
        [(-1.16, -0.86, 0.955), (-1.22, -0.98, 0.965), (-1.27, -1.08, 0.97)],
    )
    for pts in right_digits:
        hand_shells.append(sweep_curve(
            pts, [0.052, 0.047, 0.036], [0.046, 0.042, 0.032], segs=sf, steps=2))
    hand_shells.append(sweep_curve(
        [(-1.14, -0.74, 0.95), (-1.06, -0.84, 0.96), (-1.00, -0.94, 0.97)],
        [0.060, 0.055, 0.040], [0.052, 0.048, 0.035], segs=sf, steps=2))
    left_digits = (
        [(0.94, -0.90, 0.84), (0.92, -1.00, 0.80), (0.90, -1.08, 0.76)],
        [(0.99, -0.91, 0.84), (0.98, -1.02, 0.795), (0.97, -1.10, 0.755)],
        [(1.04, -0.91, 0.84), (1.04, -1.01, 0.80), (1.04, -1.09, 0.76)],
        [(1.09, -0.89, 0.84), (1.10, -0.98, 0.805), (1.11, -1.05, 0.77)],
    )
    for pts in left_digits:
        hand_shells.append(sweep_curve(
            pts, [0.050, 0.045, 0.034], [0.044, 0.040, 0.030], segs=sf, steps=2))
    hand_shells.append(sweep_curve(
        [(0.88, -0.80, 0.85), (0.80, -0.86, 0.84), (0.74, -0.94, 0.82)],
        [0.058, 0.052, 0.038], [0.050, 0.046, 0.034], segs=sf, steps=2))
    emit_shells(out, hand_shells, group, "vantara_figurine_hands", COLORS["skin"],
                "dial", "lacquered", motif_man, subject, note)

    # ------------------------------------------------------------------
    # Head: sculpted skull, cheeks, ears, neck and nose
    # ------------------------------------------------------------------
    head_shells = [
        ellipsoid(0.0, -0.08, 1.10, 0.43, 0.42, 0.22, su, sr),
        ellipsoid(0.0, -0.10, 1.04, 0.36, 0.36, 0.19, su, sr),
        ellipsoid(0.0, -0.50, 1.115, 0.065, 0.085, 0.10, su, sr),
        ellipsoid(0.0, -0.555, 1.045, 0.085, 0.085, 0.075, su, sr),
        sweep_curve([(0.0, -0.05, 0.96), (0.0, -0.06, 1.02), (0.0, -0.07, 1.08)],
                    [0.22, 0.21, 0.20], [0.20, 0.19, 0.18],
                    segs=seg(10, quality, 6), steps=2),
    ]
    for side in (-1.0, 1.0):
        head_shells.append(ellipsoid(side * 0.23, -0.40, 1.01, 0.15, 0.14, 0.13,
                                     su, sr))
        head_shells.append(oriented_ellipsoid(
            side * 0.43, -0.06, 1.10, 0.075, 0.10, 0.12,
            rz_deg=side * -10.0, seg_u=su, rings=sr))
        head_shells.append(ellipsoid(side * 0.055, -0.575, 1.015, 0.028, 0.022,
                                     0.020, sf, 4))
    emit_shells(out, head_shells, group, "vantara_figurine_head", COLORS["skin"],
                "dial", "lacquered", motif_man, subject, note)

    # Eye whites, irises/pupils, lids, brows, eyeliner and nostrils.
    eye_shells = [
        oriented_ellipsoid(side * 0.165, -0.445, 1.135, 0.118, 0.038, 0.078,
                           rz_deg=side * -5.0, seg_u=su, rings=sr)
        for side in (-1.0, 1.0)
    ]
    emit_shells(out, eye_shells, group, "vantara_figurine_eyes",
                COLORS["eye_white"], "dial", "lacquered", motif_man, subject, note)
    iris_shells = [
        ellipsoid(side * 0.160, -0.478, 1.135, 0.032, 0.022, 0.038, sf, 4)
        for side in (-1.0, 1.0)
    ]
    emit_shells(out, iris_shells, group, "vantara_figurine_irises",
                COLORS["iris"], "dial", "lacquered", motif_man, subject, note)
    pupil_shells = [
        ellipsoid(side * 0.158, -0.494, 1.135, 0.016, 0.016, 0.024, sf, 4)
        for side in (-1.0, 1.0)
    ]
    emit_shells(out, pupil_shells, group, "vantara_figurine_pupils",
                COLORS["pupil"], "dial", "lacquered", motif_man, subject, note)
    face_shells = [
        oriented_ellipsoid(-0.175, -0.452, 1.215, 0.135, 0.038, 0.030,
                           rz_deg=8.0, seg_u=su, rings=sr),
        oriented_ellipsoid(0.175, -0.452, 1.215, 0.135, 0.038, 0.030,
                           rz_deg=-8.0, seg_u=su, rings=sr),
    ]
    for side in (-1.0, 1.0):
        face_shells.append(oriented_ellipsoid(
            side * 0.165, -0.462, 1.178, 0.108, 0.026, 0.020,
            rz_deg=side * -5.0, seg_u=sf, rings=4))
    emit_shells(out, face_shells, group, "vantara_figurine_face",
                COLORS["eyebrow"], "dial", "lacquered", motif_man, subject, note)

    # Open smiling mouth, tongue, lips and teeth.
    mouth_shells = [
        ellipsoid(0.0, -0.490, 0.962, 0.185, 0.050, 0.062, su, sr),
    ]
    emit_shells(out, mouth_shells, group, "vantara_figurine_mouth",
                COLORS["mouth"], "dial", "lacquered", motif_man, subject, note)
    emit_shells(out, [ellipsoid(0.0, -0.505, 0.940, 0.105, 0.032, 0.028, sf, 4)],
                group, "vantara_figurine_tongue", COLORS["tongue"], "dial",
                "lacquered", motif_man, subject, note)
    lip_shells = [
        ellipsoid(0.0, -0.505, 0.902, 0.135, 0.042, 0.028, su, sr),
        oriented_ellipsoid(-0.075, -0.512, 1.008, 0.090, 0.036, 0.026,
                           ry_deg=-12.0, seg_u=sf, rings=4),
        oriented_ellipsoid(0.075, -0.512, 1.008, 0.090, 0.036, 0.026,
                           ry_deg=12.0, seg_u=sf, rings=4),
    ]
    emit_shells(out, lip_shells, group, "vantara_figurine_lips",
                COLORS["skin_dark"], "dial", "lacquered", motif_man, subject, note)
    teeth_shells = [
        ellipsoid(0.0, -0.522, 0.990, 0.145, 0.030, 0.024, su, sr),
    ]
    emit_shells(out, teeth_shells, group, "vantara_figurine_teeth",
                COLORS["teeth"], "dial", "lacquered", motif_man, subject, note)

    # Full trimmed beard, moustache and sideburns.
    beard_shells = [
        ellipsoid(0.0, -0.43, 0.865, 0.25, 0.15, 0.090, su, sr),
        ellipsoid(0.0, -0.22, 0.90, 0.35, 0.20, 0.15, su, sr),
        oriented_ellipsoid(-0.085, -0.515, 1.022, 0.10, 0.042, 0.036,
                           rz_deg=12.0, seg_u=sf, rings=4),
        oriented_ellipsoid(0.085, -0.515, 1.022, 0.10, 0.042, 0.036,
                           rz_deg=-12.0, seg_u=sf, rings=4),
    ]
    for side in (-1.0, 1.0):
        beard_shells.append(sweep_curve(
            [(side * 0.42, -0.20, 1.06), (side * 0.43, -0.32, 0.95),
             (side * 0.33, -0.42, 0.88), (side * 0.14, -0.46, 0.85)],
            [0.105, 0.10, 0.085, 0.07], [0.095, 0.09, 0.078, 0.062],
            segs=seg(8, quality, 5), steps=3))
        beard_shells.append(ellipsoid(side * 0.32, -0.36, 0.89, 0.14, 0.14,
                                      0.12, sf, 4))
    emit_shells(out, beard_shells, group, "vantara_figurine_beard",
                COLORS["beard"], "dial", "lacquered", motif_man, subject, note)

    # ------------------------------------------------------------------
    # Long centre-parted wavy black hair with highlighted sculpted locks
    # ------------------------------------------------------------------
    hair_shells = [
        ellipsoid(0.0, 0.04, 1.175, 0.45, 0.40, 0.10, su, sr),
        ellipsoid(0.0, 0.14, 1.03, 0.50, 0.36, 0.24, su, sr),
        ellipsoid(0.0, -0.14, 1.235, 0.32, 0.14, 0.050, su, sr),
    ]
    left_lock = [(-0.02, -0.18, 1.245), (-0.28, -0.20, 1.215),
                 (-0.43, -0.18, 1.13), (-0.49, -0.12, 0.98),
                 (-0.48, -0.02, 0.82), (-0.44, 0.06, 0.66)]
    right_lock = [(0.02, -0.18, 1.245), (0.28, -0.20, 1.215),
                  (0.43, -0.18, 1.13), (0.49, -0.12, 0.98),
                  (0.48, -0.02, 0.82), (0.44, 0.06, 0.66)]
    for path in (left_lock, right_lock):
        hair_shells.append(sweep_curve(
            path, [0.09, 0.13, 0.14, 0.13, 0.10, 0.065],
            [0.075, 0.095, 0.10, 0.095, 0.075, 0.05], segs=seg(10, quality, 6),
            steps=3))
    # bulked wavy curls escaping behind the shoulders
    for side in (-1.0, 1.0):
        hair_shells.append(ellipsoid(side * 0.44, 0.02, 0.98, 0.16, 0.30, 0.26,
                                     su, sr))
        hair_shells.append(ellipsoid(side * 0.42, 0.20, 0.74, 0.15, 0.22, 0.13,
                                     su, sr, rot_deg=side * 18.0))
    emit_shells(out, hair_shells, group, "vantara_figurine_hair",
                COLORS["hair"], "dial", "lacquered", motif_man, subject, note)

    hi_shells = []
    # crown waves swept back from the centre parting
    for side in (-1.0, 1.0):
        hi_shells.append(sweep_curve(
            [(side * 0.035, -0.22, 1.245), (side * 0.12, -0.08, 1.255),
             (side * 0.28, 0.06, 1.250), (side * 0.44, 0.08, 1.16),
             (side * 0.50, 0.00, 1.04)],
            [0.044, 0.048, 0.046, 0.040, 0.030],
            [0.030, 0.034, 0.032, 0.028, 0.022], segs=sf, steps=3))
        hi_shells.append(sweep_curve(
            [(side * 0.14, -0.20, 1.240), (side * 0.24, -0.02, 1.250),
             (side * 0.40, 0.10, 1.205), (side * 0.52, 0.04, 1.10)],
            [0.040, 0.044, 0.038, 0.028], [0.028, 0.030, 0.026, 0.020],
            segs=sf, steps=3))
        hi_shells.append(sweep_curve(
            [(side * 0.43, -0.22, 1.14), (side * 0.50, -0.14, 1.00),
             (side * 0.49, -0.04, 0.84), (side * 0.45, 0.04, 0.70)],
            [0.040, 0.038, 0.032, 0.024], [0.030, 0.028, 0.024, 0.018],
            segs=sf, steps=3))
        hi_shells.append(sweep_curve(
            [(side * 0.50, 0.00, 0.98), (side * 0.51, 0.06, 0.86),
             (side * 0.47, 0.08, 0.74)],
            [0.034, 0.032, 0.022], [0.026, 0.024, 0.018], segs=sf, steps=2))
    emit_shells(out, hi_shells, group, "vantara_figurine_hair_highlights",
                COLORS["hair_hi"], "dial", "lacquered", motif_man, subject, note)

    # Enlarge the seated figure relative to the chair so the blue tropical
    # shirt, patterned print, beard, hair and gesturing hand read clearly at
    # dial scale (the reference figure fills most of the throne seat).
    scale = float(group.get("scale", 1.0))
    z_scale = float(group.get("z_scale", 1.0))
    px = float(group.get("cx", 0.0))
    py = float(group.get("cy", 0.0)) - 0.22 * scale
    pz = float(group.get("z_base", 0.0)) + 0.58 * z_scale
    kxy, kz = 1.52, 1.16
    for part in out:
        if part.meta.get("motif") != motif_man:
            continue
        part.verts = [
            (px + (x - px) * kxy, py + (y - py) * kxy,
             pz + (z - pz) * kz)
            for x, y, z in part.verts
        ]
    return out
