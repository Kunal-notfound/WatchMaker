"""Reference-guided 3-D sculpt models for the Vantara dial scene.

The reference watch carries a miniature automaton tableau: a seated figure in
a blue tropical shirt on a carved gold throne, a white Bengal tiger stretched
over a rose-gold camo grand piano, a tawny lion with a dark mane on a green
baguette plaque and two diamond-set music-box barrels.  This module is the
public facade for the focused builders in :mod:`watchcad.vantara`.

The sculpts are built as real volumetric, multi-colour mesh geometry after
comparing a locally collected bank of public web product images and video
frames (Jacob & Co. official film, WatchAdvice press stills and press video
frames).  Reference media stay outside the repository and are never embedded
in, UV-mapped onto or exported with the model.  Every surface is triangulated
solid geometry with explicit material colours.

The models are visual-only reconstructions.  The solved Vantara splits its
20 mm thickness into a lowered dial stage and a tall domed sapphire, so the
figures, piano, throne, lion and barrels are built as full-volume rounded
sculptures rising several millimetres above the dial while staying under the
curved crystal underside.  No brand wordmark, logo, certified gem count/setting
or portrait likeness is claimed.
"""

from __future__ import annotations

from . import mesh as M
from .vantara import common as _common
from .vantara.common import (
    CAMO_PALETTE, COLORS, QUALITY, SCULPT_METHOD, SCULPT_NOTE,
    arc_points, camo_tone, clean_poly, ellipse_points, ellipsoid,
    extrude_poly, extrude_yz, gem_faceted, inset_poly, loft_z, loop_tube,
    merge, oriented_ellipsoid, point_in_poly, ring_xy, seg, smooth_path,
    sweep3d, sweep_curve, triangulate, tube_along,
)
from .vantara.drums import build_drum_parts as _build_drum_parts
from .vantara.elephant import build_elephant_crest as _build_elephant_crest
from .vantara.piano import build_piano_tiger as _build_piano_tiger
from .vantara.plaque import build_plaque_lion as _build_plaque_lion
from .vantara.throne import build_throne_figure as _build_throne_figure

# Backwards-compatible private aliases used by older imports/tests.
_seg = _common.seg
_ring_xy = _common.ring_xy
_clean_poly = _common.clean_poly
_triangulate = _common.triangulate
_merge = _common.merge
_style = _common.style
_place = _common.place
_emit = _common.emit
_camo_tone = _common.camo_tone
_point_in_poly = _common.point_in_poly
_inset_poly = _common.inset_poly


def build_scene_parts(layout: dict, stack: dict, quality: str,
                      display_r: float) -> list[M.Mesh]:
    """Build the seated figure, piano/tiger and lion/plaque as real 3-D parts."""
    z_base = float(stack.get("z_dial_top", 0.0)) + 0.06
    s = display_r / 18.9952
    out: list[M.Mesh] = []

    tx, ty = layout["throne"]
    out += _build_throne_figure(
        {"cx": tx, "cy": ty + 0.30, "rot": 0.0, "scale": s * 1.20,
         "z_base": z_base, "z_scale": 2.9}, quality)

    px, py = layout["piano"]
    out += _build_piano_tiger(
        {"cx": px * 0.815, "cy": py * 0.815, "rot": 10.0,
         "scale": s * 1.16, "z_base": z_base, "z_scale": 2.7}, quality)

    out += _build_plaque_lion(layout, stack, quality, display_r)
    return out


def build_drum_parts(layout: dict, stack: dict, quality: str,
                     display_r: float) -> list[M.Mesh]:
    """Build the two visible pavé drums as true 3-D cylinders/hardware."""
    z_base = float(stack.get("z_dial_top", 0.0)) + 0.05
    s = display_r / 18.9952
    out: list[M.Mesh] = []
    specs = (
        ("upper", 0.525, 0.158, 20.0),
        ("lower", -0.545, -0.090, 20.0),
    )
    for suffix, rx, ry, rot in specs:
        group = {"cx": rx * display_r, "cy": ry * display_r, "rot": rot,
                 "scale": s, "z_base": z_base}
        out += _build_drum_parts(group, quality, suffix)
    return out


def build_elephant_crest(layout: dict, stack: dict, quality: str) -> list[M.Mesh]:
    """Build the solid 3-D gold elephant crest on the 12 o'clock subdial."""
    return _build_elephant_crest(layout, stack, quality)
