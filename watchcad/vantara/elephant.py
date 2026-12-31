"""Solid 3-D pale-gold elephant crest for the Vantara time medallion.

The reference watch carries a sculpted pale-gold elephant head as the crest
of its 12 o'clock time subdial rather than a printed emblem.  This builder
models the crest as genuinely volumetric geometry: wide flared fan ears with
layered carved inner bowls, a domed head and forehead, cheek masses, dark
eyes with catchlights and brows, a swept curling trunk with raised creases,
ivory tusks and flanking scroll flourishes.  The whole crest fills most of the
medallion and stays below the leaf hands.

Everything is visual-only.  No brand wordmark or logo lettering is modelled.
"""

from __future__ import annotations

import math

from .. import mesh as M
from .common import (
    COLORS, SCULPT_NOTE, ellipsoid, emit, merge, oriented_ellipsoid,
    seg, sweep_curve, tube_along,
)

GOLD = "#dcb357"
GOLD_LIGHT = "#f3d98f"
GOLD_HI = "#f9e9b4"
GOLD_DARK = "#c69a3e"
GOLD_DEEP = "#6a4d1c"
IVORY = "#fbf5e4"
IVORY_SHADE = "#d9caa4"
EYE_DARK = "#2c1f0a"
EYE_GLINT = "#fff8e2"


def build_elephant_crest(layout: dict, stack: dict, quality: str) -> list[M.Mesh]:
    """Build the 3-D elephant crest for the 12 o'clock time subdial."""
    cx, cy = layout["time_subdial"]
    radius = float(layout["time_subdial_radius"])
    z_top = float(stack.get("z_dial_top", 0.0))
    # The medallion disc is at z_top + 0.02 .. z_top + 0.10, so the crest is
    # mounted on its upper face and stays below the leaf hands (11.75 mm).
    z_base = z_top + 0.10
    u = radius / 5.5
    group = {"cx": cx, "cy": cy, "z_base": z_base, "scale": u,
             "z_scale": 1.0, "rot": 0.0}
    motif = "vantara_scene_elephant"
    subject = "gold_elephant_crest"
    note = (SCULPT_NOTE + "; 3-D elephant-head medallion crest, visual-only "
            "presentation sculpture")
    out: list[M.Mesh] = []
    su = seg(24, quality, 12)
    sr = seg(14, quality, 7)

    # --- wide flared fan ears with layered carved inner bowls -----------
    for side in (-1, 1):
        tag = "l" if side < 0 else "r"
        outer = ellipsoid(side * 2.44, 0.56, 0.27, 1.78, 2.02, 0.33,
                          seg_u=su, rings=sr, rot_deg=side * 17.0)
        emit(out, outer, group, f"vantara_elephant_ear_{tag}",
             GOLD, "gold", "polished", motif, subject, note)
        rim = ellipsoid(side * 2.32, 0.58, 0.36, 1.32, 1.56, 0.26,
                        seg_u=su, rings=sr, rot_deg=side * 15.0)
        emit(out, rim, group, f"vantara_elephant_ear_rim_{tag}",
             GOLD_LIGHT, "gold", "polished", motif, subject, note)
        bowl = ellipsoid(side * 2.22, 0.60, 0.43, 0.86, 1.06, 0.19,
                         seg_u=su, rings=sr, rot_deg=side * 14.0)
        emit(out, bowl, group, f"vantara_elephant_ear_bowl_{tag}",
             GOLD, "gold", "satin", motif, subject, note)
        # Raised inner fan ridge following the ear bowl edge.
        ridge = []
        for k in range(8):
            a = math.radians(-118.0 + 236.0 * k / 7.0)
            ridge.append((side * 2.26 + side * (0.42 + 0.16 * math.cos(a)),
                          0.58 + 1.24 * math.sin(a),
                          0.46))
        emit(out, tube_along([(p[0], p[1]) for p in ridge], 0.40,
                             [0.055] * len(ridge), [0.045] * len(ridge),
                             segs=seg(6, quality, 4)),
             group, f"vantara_elephant_ear_ridge_{tag}",
             GOLD_HI, "gold", "polished", motif, subject, note)

    # --- chest / neck mass behind the head ------------------------------
    chest = ellipsoid(0.0, -0.58, 0.18, 1.48, 1.12, 0.30,
                      seg_u=su, rings=sr)
    emit(out, chest, group, "vantara_elephant_chest", GOLD_DARK,
         "gold", "satin", motif, subject, note)

    # --- domed forehead and head ---------------------------------------
    head = ellipsoid(0.0, 0.30, 0.34, 1.72, 2.06, 0.36,
                     seg_u=su, rings=sr)
    emit(out, head, group, "vantara_elephant_head", GOLD,
         "gold", "polished", motif, subject, note)
    forehead = ellipsoid(0.0, 1.02, 0.42, 1.16, 1.18, 0.26,
                         seg_u=su, rings=sr)
    emit(out, forehead, group, "vantara_elephant_forehead",
         GOLD_LIGHT, "gold", "polished", motif, subject, note)
    for side in (-1, 1):
        cheek = ellipsoid(side * 0.86, -0.42, 0.34, 0.76, 0.86, 0.27,
                          seg_u=su, rings=sr)
        emit(out, cheek, group,
             f"vantara_elephant_cheek_{'l' if side < 0 else 'r'}",
             GOLD_LIGHT, "gold", "satin", motif, subject, note)

    # Raised brow ridge arch over the eyes.
    ridge_path = []
    for k in range(9):
        a = math.radians(34.0 + 112.0 * k / 8.0)
        ridge_path.append((1.10 * math.cos(a), 0.42 + 1.35 * math.sin(a)))
    emit(out, tube_along(ridge_path, 0.61, [0.105] * len(ridge_path),
                         [0.075] * len(ridge_path), segs=8),
         group, "vantara_elephant_brow_ridge", GOLD_HI,
         "gold", "polished", motif, subject, note)

    # Forehead drop ornament in bright gold.
    jewel = ellipsoid(0.0, 1.62, 0.56, 0.19, 0.30, 0.095,
                      seg_u=seg(14, quality, 8), rings=seg(8, quality, 5))
    emit(out, jewel, group, "vantara_elephant_forehead_ornament",
         GOLD_HI, "gold", "polished", motif, subject, note)

    # --- eyes, brows and catchlights ------------------------------------
    for side in (-1, 1):
        tag = "l" if side < 0 else "r"
        ex, ey, ez = side * 0.72, 0.46, 0.655
        eye = ellipsoid(ex, ey, ez, 0.235, 0.275, 0.095,
                        seg_u=seg(16, quality, 8), rings=seg(8, quality, 5),
                        rot_deg=side * 12.0)
        emit(out, eye, group, f"vantara_elephant_eye_{tag}",
             EYE_DARK, "dial", "lacquered", motif, subject, note)
        glint = ellipsoid(ex - side * 0.07, ey + 0.075, ez + 0.078,
                          0.070, 0.076, 0.032,
                          seg_u=seg(12, quality, 6), rings=seg(6, quality, 4))
        emit(out, glint, group, f"vantara_elephant_eye_glint_{tag}",
             EYE_GLINT, "dial", "lacquered", motif, subject, note)
        brow = sweep_curve(
            [(side * 0.34, 0.88, 0.64), (side * 0.72, 0.96, 0.66),
             (side * 1.10, 0.84, 0.55)],
            [0.11, 0.12, 0.07], [0.085, 0.095, 0.055], segs=8, steps=3)
        emit(out, brow, group, f"vantara_elephant_brow_{tag}",
             GOLD_DEEP, "gold", "polished", motif, subject, note)

    # --- curling trunk with raised crease bands --------------------------
    trunk_ctrl = [
        (0.00, -1.25, 0.38), (0.02, -1.90, 0.40),
        (0.10, -2.55, 0.40), (0.36, -3.16, 0.40),
        (0.92, -3.52, 0.38), (1.56, -3.50, 0.36),
        (2.06, -3.10, 0.34), (2.20, -2.58, 0.32),
        (2.00, -2.16, 0.31),
    ]
    trunk = sweep_curve(
        trunk_ctrl,
        [0.60, 0.54, 0.48, 0.42, 0.36, 0.31, 0.27, 0.23, 0.17],
        [0.32, 0.29, 0.27, 0.25, 0.235, 0.215, 0.195, 0.175, 0.15],
        segs=seg(14, quality, 8), steps=3)
    emit(out, trunk, group, "vantara_elephant_trunk", GOLD,
         "gold", "polished", motif, subject, note)
    # Pale highlight running down the outer face of the trunk.
    trunk_hi = sweep_curve(
        [(x - 0.08, y, z + 0.12) for x, y, z in trunk_ctrl],
        [0.26, 0.23, 0.20, 0.17, 0.14, 0.12, 0.10, 0.085, 0.060],
        [0.10, 0.09, 0.085, 0.078, 0.070, 0.062, 0.055, 0.048, 0.040],
        segs=seg(10, quality, 6), steps=3)
    emit(out, trunk_hi, group, "vantara_elephant_trunk_highlight",
         GOLD_LIGHT, "gold", "polished", motif, subject, note)
    # Raised crease arcs wrapping over the top of the trunk at four stations.
    crease_shells = []
    for (px, py), hw, hd in (
            ((0.02, -1.86), 0.48, 0.27),
            ((0.12, -2.54), 0.42, 0.25),
            ((0.44, -3.18), 0.37, 0.24),
            ((1.02, -3.50), 0.31, 0.225)):
        pts = []
        for k in range(7):
            t = -0.92 + 1.84 * k / 6.0
            arc = math.sqrt(max(0.05, 1.0 - t * t))
            pts.append((px + t * hw, py + 0.10 * arc, 0.40 + arc * (hd + 0.015)))
        crease_shells.append(sweep_curve(
            pts, [0.045] * len(pts), [0.035] * len(pts), segs=6, steps=2))
    emit(out, merge(crease_shells, "trunk_creases"), group,
         "vantara_elephant_trunk_creases", GOLD_DARK, "gold", "satin",
         motif, subject, note)
    tip = ellipsoid(1.96, -2.10, 0.31, 0.20, 0.23, 0.16,
                    seg_u=seg(14, quality, 8), rings=seg(8, quality, 5),
                    rot_deg=-24.0)
    emit(out, tip, group, "vantara_elephant_trunk_tip", GOLD_LIGHT,
         "gold", "polished", motif, subject, note)

    # --- ivory tusks sweeping out and down ------------------------------
    for side in (-1, 1):
        tag = "l" if side < 0 else "r"
        tusk = sweep_curve(
            [(side * 0.70, -1.18, 0.40), (side * 1.10, -1.88, 0.44),
             (side * 1.48, -2.62, 0.43), (side * 1.60, -3.26, 0.40),
             (side * 1.38, -3.72, 0.36)],
            [0.27, 0.25, 0.19, 0.12, 0.035],
            [0.22, 0.20, 0.16, 0.105, 0.032],
            segs=seg(10, quality, 6), steps=3)
        emit(out, tusk, group, f"vantara_elephant_tusk_{tag}",
             IVORY, "dial", "polished", motif, subject, note)
        shade = sweep_curve(
            [(side * 0.82, -1.30, 0.38), (side * 1.18, -1.92, 0.40),
             (side * 1.46, -2.52, 0.39)],
            [0.11, 0.10, 0.060], [0.055, 0.050, 0.036],
            segs=seg(8, quality, 6), steps=2)
        emit(out, shade, group, f"vantara_elephant_tusk_shade_{tag}",
             IVORY_SHADE, "dial", "matte", motif, subject, note)

    # --- flanking scroll flourishes near the lower rim ------------------
    scroll_shells: list[M.Mesh] = []
    for side in (-1, 1):
        pts2d = []
        cx0, cy0 = side * 3.18, -2.28
        for i in range(13):
            t = i / 12.0
            ang = math.radians(side * (20.0 + 430.0 * t))
            r = 0.62 * (1.0 - 0.72 * t)
            pts2d.append((cx0 + r * math.cos(ang) * side,
                          cy0 + r * math.sin(ang)))
        scroll_shells.append(tube_along(pts2d, 0.18, [0.115] * len(pts2d),
                                        [0.095] * len(pts2d), segs=8))
    emit(out, merge(scroll_shells, "scrolls"), group,
         "vantara_elephant_scrolls", GOLD_LIGHT, "gold", "polished",
         motif, subject, note)

    # --- small outer collar dots completing the crest -------------------
    dot_shells: list[M.Mesh] = []
    for index in range(10):
        ang = math.radians(-162.0 + index * 144.0 / 9.0)
        r = 4.46
        dot = ellipsoid(r * math.cos(ang), r * math.sin(ang), 0.14,
                        0.105, 0.105, 0.085, seg_u=8, rings=4)
        dot_shells.append(dot)
    emit(out, merge(dot_shells, "collar_dots"), group,
         "vantara_elephant_collar_dots", GOLD_DARK, "gold", "satin",
         motif, subject, note)

    return out
