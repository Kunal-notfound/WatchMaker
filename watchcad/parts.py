"""Parametric part builders.

Every mesh is a pure function of the solved spec.  Nothing here is random, so a
rebuild is deterministic and cacheable by spec checksum.

This is still a *presentation* model: it has correct envelopes, stacking,
material keys and deterministic surfaces, but no true boolean fillets, thread
forms, tolerances or solid-kernel validity.  The drawing/BOM layer carries the
manufacturing caveats.  ``quality`` (low/medium/high/ultra) trades triangle count
for viewport speed; it never changes a dimension.
"""

from __future__ import annotations

import math
import random

from . import automata, custom_geometry, gears, materials, mesh as M, shapes
from . import vantara_models
from .vantara.common import (
    ellipsoid as _vantara_ellipsoid, extrude_poly as _vantara_extrude_poly,
    smooth_path as _vantara_smooth_path, tube_along as _vantara_tube_along,
)
from .modules import MODULES
from .schema import Spec

STEEL = "#c9ced6"
DARK_STEEL = "#8d949c"
BRASS = "#c8a24a"
GOLD = "#e0c068"
JEWEL = "#b0304a"
BLACK = "#22262c"

CASE_COLORS = materials.CASE_COLOR
CASE_MATERIALS = materials.CASE_MATERIAL_KEY

DIAL_COLORS = {
    "black": "#14171c", "blue": "#1c3f6e", "green": "#204436", "white": "#e9e6dd",
    "silver": "#c6c8cb", "grey": "#6a7078", "gray": "#6a7078", "salmon": "#c98d72",
    "brown": "#5b4032", "red": "#7a2126", "champagne": "#d8c49a",
}

LUME_COLORS = {"green": "#c9f29b", "blue": "#8fd6ff", "cream": "#efe5bd"}

DENSITY = {key: value.density_g_cm3 for key, value in materials.MATERIALS.items()}
DENSITY.update({"dial": 2.7, "spring": 7.9, "pcb": 1.85})

_QUALITY = {"low": 0.45, "medium": 0.75, "high": 1.0, "ultra": 1.35}

# A deliberate, declared gap between any enclosed part and the sapphire's
# inner face.  It is a presentation clearance, not a tolerance specification.
CRYSTAL_CLEARANCE_MM = 0.35
MOVEMENT_CLEARANCE_MM = 0.20


def _quality_name(value: str | None) -> str:
    value = str(value or "high").lower()
    return value if value in _QUALITY else "high"


def _seg(base: int, quality: str) -> int:
    """Segment count for a circular primitive at a render preset.

    Counts are rounded up to a multiple of four so every circle keeps vertices
    at 0, 90, 180 and 270 degrees.  A low-preset watch therefore has fewer
    triangles but exactly the same measured envelope as the high preset.
    """
    raw = max(8, int(round(base * _QUALITY[_quality_name(quality)])))
    return int(math.ceil(raw / 4.0) * 4)


def _styled(mesh: M.Mesh, name: str, color: str, role: str, material_key: str,
            finish: str | None = None, texture: str | None = None) -> M.Mesh:
    mesh.name = name
    mesh.color = color
    mesh.role = role
    mesh.material = material_key
    mesh.meta = dict(mesh.meta or {})
    mesh.meta["material_key"] = material_key
    if finish:
        mesh.meta["finish"] = finish
    if texture:
        mesh.meta["texture"] = texture
    return mesh


def _fit_enclosed(part: M.Mesh, stack: dict, *, role: str = "complication",
                  floor: float | None = None, ceiling: float | None = None) -> M.Mesh:
    """Clamp a *finished* rotated mesh to the enclosed under-dial cavity."""
    if floor is None:
        floor = float(stack.get("z_movement_top", 5.8)) + 0.10
    if ceiling is None:
        # Visible through a real dial aperture, but entirely below the dial and
        # hand stack: that is the only place these volumes can live without a
        # purpose-built above-crystal enclosure.
        dial_bottom = float(stack.get("z_dial_bottom", 16.95))
        crystal_bottom = float(stack.get("z_crystal_bottom", 18.8))
        ceiling = min(dial_bottom - 0.15,
                      crystal_bottom - CRYSTAL_CLEARANCE_MM)
    part.constrain_z(min_z=floor, max_z=ceiling)
    part.meta["enclosure"] = "under_dial_aperture"
    part.meta["role_group"] = role
    return part


def _vantara_layout(spec: Spec) -> dict:
    """Derived placement for the Vantara presentation study.

    Public reporting places the time subdial at 12 o'clock, a triple-axis
    flying tourbillon at 6 o'clock, twin music-box cylinders tilted about
    20 degrees, and a central throne/figurine scene with flanking lion/tiger
    plus a piano/tiger scene beside the subdial.  Exact coordinates are not
    published; this is declared inferred presentation geometry.
    """
    r = _display_dial_radius(spec)
    return {
        # One large lower aperture frames the 6 o'clock tourbillon and both
        # tilted music-box cylinders. The time subdial and scene sit above.
        "window": (0.0, -r * 0.42, r * 0.44),
        "tourbillon": (0.0, -r * 0.52),
        "music_boxes": [(-r * 0.30, -r * 0.34), (r * 0.30, -r * 0.34)],
        "music_tilt_deg": 20.0,
        "time_subdial": (0.0, r * 0.54),
        "time_subdial_radius": r * 0.29,
        # Scene placement (all on-dial/custom, not under aperture).  The
        # top-down reference frame puts the seated blue-clad figurine just
        # below the 12 o'clock medallion, the rose-gold piano with a white
        # Bengal tiger at 10 o'clock, the lion on the curved baguette plaque
        # at 4-5 o'clock, and the two diamond-set music-box drums flanking
        # the lower aperture.  Ratios are measured from public reference
        # frames and kept as declared inferred presentation layout.
        "throne": (r * 0.0352, r * 0.0668),
        "lion": (r * 0.594, -r * 0.391),
        "tiger": (r * 0.594, -r * 0.391),
        "piano": (-r * 0.619, r * 0.492),
        "piano_tiger": (-r * 0.619, r * 0.492),
        "provenance": "inferred presentation layout measured from a public reference frame",
    }


def _dial_apertures(spec: Spec) -> list[tuple[float, float, float]]:
    """Real dial openings for mechanisms that must stay visible under sapphire."""
    comps = spec.get("movement.complications") or {}
    apertures: list[tuple[float, float, float]] = []
    if ("triple-axis-tourbillon" in comps or "tourbillon" in comps
            or "music-box" in comps):
        apertures.append(_vantara_layout(spec)["window"])
    if automata.W16_COMPLICATION in comps:
        apertures.append((0.0, 0.0, automata.aperture_radius(spec)))
    return apertures


def _bridge_arm(name: str, a: dict, b: dict, z0: float, z1: float,
                width: float) -> M.Mesh:
    """A narrow metal arm between two bearing hubs, above the wheel faces."""
    ax, ay = float(a.get("x", 0)), float(a.get("y", 0))
    bx, by = float(b.get("x", 0)), float(b.get("y", 0))
    length = math.hypot(bx - ax, by - ay)
    angle = math.degrees(math.atan2(by - ay, bx - ax))
    part = M.box(-length / 2, -width / 2, z0, length / 2, width / 2, z1)
    part.rotated_z(angle).translated((ax + bx) / 2, (ay + by) / 2, 0)
    part.name = name
    return part


def _set_motion(part: M.Mesh, *, axis: tuple[float, float, float],
                rate_deg_s: float = 0.0, kind: str = "rotate",
                phase_deg: float = 0.0, amplitude_deg: float = 0.0,
                frequency_hz: float = 0.0,
                center: tuple[float, float, float] | None = None,
                note: str = "presentation kinematics; not factory timing") -> M.Mesh:
    """Attach an inferred, presentation-only motion descriptor to a part.

    The descriptor is exported into glTF node extras and consumed by the real
    viewer.  It never changes the solved specification or the generator's
    crystal-clearance geometry.
    """
    if center is None:
        box = part.bounds()
        center = tuple((box["min"][axis_index] + box["max"][axis_index]) / 2
                       for axis_index in range(3))
    part.meta["motion"] = {
        "kind": kind,
        "axis": [round(float(value), 6) for value in axis],
        "rate_deg_s": round(float(rate_deg_s), 4),
        "phase_deg": round(float(phase_deg), 4),
        "amplitude_deg": round(float(amplitude_deg), 4),
        "frequency_hz": round(float(frequency_hz), 4),
        "center_mm": [round(float(value), 4) for value in center],
        "status": "inferred",
        "note": note,
    }
    return part


def _gear_mount(part: M.Mesh, node: str, position: dict,
                axis: tuple[float, float, float] = (0, 0, 1),
                motion_rate_deg_s: float | None = None) -> M.Mesh:
    """Record the mounting centre and axis on a generated wheel or pinion."""
    part.meta.update({
        "mount_node": node,
        "mount_xy_mm": [round(float(position.get("x", 0)), 4),
                        round(float(position.get("y", 0)), 4)],
        "mount_axis": list(axis),
        "support_part": f"bearing_seat_{node}",
        "support_frame": f"support_frame_{node}",
    })
    if motion_rate_deg_s is not None:
        _set_motion(part, axis=axis, rate_deg_s=motion_rate_deg_s)
    return part


def _visual_only(part: M.Mesh, motif: str, note: str) -> M.Mesh:
    """Mark a mesh as a presentation approximation with no material claim."""
    part.meta.update({
        "provenance_tag": "visual_only",
        "motif": motif,
        "material_claim": False,
        "note": note,
    })
    return part


def _vantara_time_subdial(spec: Spec, stack: dict, quality: str) -> list[M.Mesh]:
    """Off-centre 12 o'clock time dial with a green guilloché medallion.

    The reference carries a sculpted gold elephant-head crest and the time
    hands on this green subdial.  The medallion is modelled geometry: a green
    guilloché disc with real raised rings and a full 3-D solid gold elephant
    crest built by :mod:`watchcad.vantara.elephant`, with no painted canvas
    art.  Everything is visual-only; no brand wordmark or logo is reproduced.
    """
    layout = _vantara_layout(spec)
    cx, cy = layout["time_subdial"]
    radius = float(layout["time_subdial_radius"])
    z_top = float(stack.get("z_dial_top", 6.0))
    parts: list[M.Mesh] = []
    note = ("visual-only approximation of the documented off-centre time dial "
            "with solid 3-D gold elephant crest; no brand wordmark or logo")
    disc = M.disc(radius, z_top + 0.02, z_top + 0.10,
                  segments=_seg(72, quality))
    _styled(disc.translated(cx, cy, 0), "time_subdial", "#0e7d45",
            "dial", "dial", "guilloche")
    parts.append(_visual_only(disc, "off_centre_time_dial", note))
    ring = M.tube(radius - 0.20, radius + 0.14, z_top + 0.02, z_top + 0.145,
                  segments=_seg(72, quality))
    _styled(ring.translated(cx, cy, 0), "time_subdial_ring", "#e0c272",
            "dial", "gold", "polished")
    parts.append(_visual_only(ring, "off_centre_time_dial", note))
    inner = M.tube(radius * 0.585, radius * 0.635, z_top + 0.105,
                   z_top + 0.145, segments=_seg(64, quality))
    _styled(inner.translated(cx, cy, 0), "time_subdial_inner_bezel",
            "#d8b862", "dial", "gold", "polished")
    parts.append(_visual_only(inner, "off_centre_time_dial", note))
    for ring_index, fraction in enumerate((0.16, 0.30, 0.44, 0.55), 1):
        groove = M.torus(radius * fraction, 0.026, z=z_top + 0.108,
                         segments=_seg(56, quality),
                         wire_segments=_seg(5, quality))
        _styled(groove.translated(cx, cy, 0),
                f"time_subdial_guilloche_{ring_index}", "#1c9b5b",
                "dial", "dial", "guilloche")
        parts.append(_visual_only(groove, "off_centre_time_dial", note))
    # Inner camo baguette ring between the guilloche medallion and outer
    # gold bezel: two slim rows of real bevelled green/clear baguettes.
    sub_palette = [("#084526", "dark"), ("#12833f", "mid"),
                   ("#23a94a", "light"), ("#edf7ee", "bright")]
    sub_groups: dict[str, list[M.Mesh]] = {name: [] for _, name in sub_palette}
    sub_note = ("visual-only green/white baguette border around the off-centre "
                "time medallion; no gem or metal certification implied")
    z_sub = z_top + 0.102
    for row_i, (f0, f1) in enumerate(((0.648, 0.785), (0.790, 0.912)), 1):
        mid_r = radius * (f0 + f1) * 0.5
        radial = radius * (f1 - f0) * 1.0
        count = max(26, int(round(2 * math.pi * mid_r / 0.62)))
        for idx in range(count):
            ang = 2.0 * math.pi * (idx + 0.5 * (row_i % 2)) / count
            px = cx + mid_r * math.cos(ang)
            py = cy + mid_r * math.sin(ang)
            width = 2 * math.pi * mid_r / count * 1.02
            tile = _bevel_tile(radial, width, 0.24)
            tile.rotated_z(math.degrees(ang))
            tile.translated(px, py, z_sub)
            key = (idx * 41 + row_i * 29) % 100
            wave = (math.sin(3 * ang + row_i * 0.9)
                    + 0.5 * math.cos(5 * ang - row_i * 1.2))
            if key < 16 or wave > 1.15:
                col, name = sub_palette[3]
            elif key < 48 or wave > 0.22:
                col, name = sub_palette[2]
            elif key < 84 or wave > -0.55:
                col, name = sub_palette[1]
            else:
                col, name = sub_palette[0]
            _styled(tile, f"subdial_camo_tile_{row_i}_{idx + 1}", col,
                    "dial", "dial", "polished")
            sub_groups[name].append(tile)
    for _, name in sub_palette:
        if not sub_groups[name]:
            continue
        colour = next(c for c, n in sub_palette if n == name)
        merged = M.merge(sub_groups[name], f"vantara_subdial_camo_{name}")
        _styled(merged, merged.name, colour, "dial", "dial", "polished")
        parts.append(_visual_only(merged, "green_camouflage_gemstone_motif",
                                  sub_note))
    # Small applied gold pips around the rim keep the time readable without
    # competing with the embossed elephant crest.
    for index in range(12):
        angle = math.radians(index * 30)
        tick = M.box(-0.045, -0.15, 0, 0.045, 0.15, 0.045)
        rr = radius * 0.925
        tick.rotated_z(index * 30).translated(
            cx + rr * math.sin(angle), cy + rr * math.cos(angle), z_top + 0.105)
        _styled(tick, f"time_subdial_index_{index + 1}", "#f1dea4",
                "dial", "gold", "polished")
        parts.append(_visual_only(tick, "off_centre_time_dial", note))
    parts += vantara_models.build_elephant_crest(layout, stack, quality)
    return parts

def _vantara_camo(spec: Spec, stack: dict, quality: str,
                  apertures: list[tuple[float, float, float]]) -> list[M.Mesh]:
    """Slim channel-set baguette border at the outer edge of the black stage.

    The reference black dial remains visible almost to the rehaut; the
    prominent green/white baguette ring belongs to the bezel above.  A narrow
    two-row channel of real bevelled baguettes is still kept on the dial
    perimeter (the canonical geometry contract expects named camo meshes on
    the dial), while the wider gem-set ring is built on the bezel itself by
    :func:`_vantara_case_camo_parts`.  Every piece is visual-only; it is not a
    gem, stone or metal claim.
    """
    comps = spec.get("movement.complications") or {}
    if not ({"triple-axis-tourbillon", "music-box"} & set(comps)):
        return []
    r = _display_dial_radius(spec)
    z_top = float(stack.get("z_dial_top", 6.0))
    note = ("visual-only approximation of the published green/white baguette "
            "gemstone motif; not a gem, metal or stone certification")
    palette = [("#063a21", "dark"), ("#0f6b39", "mid"),
               ("#3f9e3e", "light"), ("#eef6ee", "bright")]
    groups: dict[str, list[M.Mesh]] = {name: [] for _, name in palette}
    colour_by_name = {name: colour for colour, name in palette}
    z0 = z_top + 0.004
    baguette_height = 0.26
    produced = 0
    rows = ((r * 0.934, r * 0.965), (r * 0.967, r * 0.9975))
    for row_index, (inner, outer) in enumerate(rows, 1):
        mid = (inner + outer) / 2.0
        radial = (outer - inner) * 1.02
        count = max(48, int(round(2 * math.pi * mid / 0.72)))
        for index in range(count):
            angle = 2 * math.pi * (
                index + 0.5 * (row_index % 2)) / count
            px, py = mid * math.cos(angle), mid * math.sin(angle)
            width = 2 * math.pi * mid / count * 1.03
            tile = _bevel_tile(radial, width, baguette_height)
            tile.rotated_z(math.degrees(angle))
            tile.translated(px, py, z0)
            wave = (math.sin(3 * angle + row_index * 1.1)
                    + 0.65 * math.sin(5 * angle - 0.8 * row_index)
                    + 0.40 * math.cos(2 * angle + 1.3 * row_index))
            key = (index * 37 + row_index * 53) % 100
            if key < 19 or wave > 1.15:
                colour, name = palette[3]
            elif key < 48 or wave > 0.26:
                colour, name = palette[2]
            elif key < 82 or wave > -0.62:
                colour, name = palette[1]
            else:
                colour, name = palette[0]
            _styled(tile, f"camo_tile_{row_index}_{index + 1}", colour,
                    "dial", "dial", "polished")
            groups[name].append(tile)
            produced += 1
    out: list[M.Mesh] = []
    for _, name in palette:
        if not groups[name]:
            continue
        merged = M.merge(groups[name], f"camo_{name}")
        _styled(merged, merged.name, colour_by_name[name], "dial",
                "dial", "polished")
        merged.meta["stones"] = len(groups[name])
        out.append(_visual_only(merged, "green_camouflage_gemstone_motif", note))
    if produced and out:
        out[0].meta["stone_count"] = produced
    return out

def _vantara_stage_details(spec: Spec, stack: dict,
                           quality: str) -> list[M.Mesh]:
    """Exposed skeleton gears, bridges and jewel bearings on the black stage.

    The Vantara's visible movement is openworked: underneath and between the
    sculpted automaton scenes the black lacquer plate exposes skeletonised
    wheels, gold/rose-gold bridges and purple jewel bearings.  These are real
    multi-shell 3-D parts seated on the stage, placed in free pockets measured
    from the scene footprint so they never intersect the figures or barrels.
    They are visual-only presentation geometry, not a movement claim.
    """
    if not ({"triple-axis-tourbillon", "music-box"}
            & set(spec.get("movement.complications") or {})):
        return []
    z_top = float(stack.get("z_dial_top", 6.0))
    display_r = _display_dial_radius(spec)
    layout = _vantara_layout(spec)
    wx, wy, wr = layout["window"]
    note = ("visual-only openworked stage detail: skeleton wheel, bridge and "
            "jewel bearing approximating the reference's exposed mechanism; "
            "no brand, gem or movement certification implied")
    out: list[M.Mesh] = []
    qseg = max(3, int(round(3 * _QUALITY[_quality_name(quality)])))

    def style(mesh: M.Mesh, name: str, color: str, material_key: str,
              finish: str) -> M.Mesh:
        _styled(mesh, name, color, "dial", material_key, finish)
        return _visual_only(mesh, "openworked_stage_motif", note)

    def skeleton_gear(cx: float, cy: float, radius: float, inner: float,
                      hub: float, teeth: int, thickness: float, z0: float,
                      name: str) -> M.Mesh:
        shells: list[M.Mesh] = [
            M.tube(inner, radius, z0, z0 + thickness,
                   segments=_seg(36, quality)),
            M.disc(hub, z0, z0 + thickness, segments=_seg(16, quality)),
        ]
        tooth_width = 2.0 * math.pi * radius / teeth * 0.48
        tooth_depth = max(0.10, radius * 0.11)
        for index in range(teeth):
            angle = 360.0 * index / teeth
            tooth = M.box(radius - 0.04, -tooth_width / 2.0, z0,
                          radius + tooth_depth, tooth_width / 2.0,
                          z0 + thickness)
            tooth.rotated_z(angle)
            shells.append(tooth)
        spoke_w = max(0.16, radius * 0.13)
        for index in range(4):
            angle = 45.0 + index * 90.0
            spoke = M.box(hub * 0.72, -spoke_w / 2.0, z0,
                          inner + 0.06, spoke_w / 2.0, z0 + thickness)
            spoke.rotated_z(angle)
            shells.append(spoke)
        gear = M.ensure_outward(M.merge(shells, name))
        gear.translated(cx, cy, 0)
        return style(gear, name, "#b08a3e", "gold", "brushed")

    def bridge_jewel(cx: float, cy: float, p0: tuple[float, float],
                     p3: tuple[float, float], width: float,
                     thickness: float, z_mid: float, jewel_r: float,
                     label: str) -> None:
        pts = [
            (p0[0], p0[1], z_mid),
            ((p0[0] * 0.66 + cx * 0.34) + 0.15,
             (p0[1] * 0.66 + cy * 0.34) - 0.10, z_mid),
            (cx, cy, z_mid),
            ((p3[0] * 0.66 + cx * 0.34) - 0.15,
             (p3[1] * 0.66 + cy * 0.34) + 0.10, z_mid),
            (p3[0], p3[1], z_mid),
        ]
        path = _vantara_smooth_path(pts, 3)
        section = (width, thickness, min(0.15, thickness * 0.34,
                                          width * 0.22))
        bridge = M.sweep_sections(
            path, [section] * len(path), f"vantara_stage_bridge_{label}",
            axis_hint=(1.0, 0.0, 0.0), corner_segments=qseg)
        bridge = M.ensure_outward(bridge)
        bridge = style(bridge, f"vantara_stage_bridge_{label}", "#cf9475",
                       "rose_gold", "polished")
        out.append(bridge)
        # Purple jewel in a raised gold chaton over the centre pivot.
        z_bridge_top = z_mid + thickness * 0.5
        chaton = M.tube(jewel_r * 0.90, jewel_r * 1.34,
                        z_bridge_top - 0.04, z_bridge_top + 0.075,
                        segments=_seg(20, quality))
        chaton.translated(cx, cy, 0)
        out.append(style(chaton, f"vantara_stage_chaton_{label}",
                         "#d9a48a", "rose_gold", "polished"))
        jewel = M.dome(jewel_r, z_bridge_top + 0.035,
                       jewel_r * 0.62, segments=_seg(20, quality), steps=6)
        jewel.translated(cx, cy, 0)
        out.append(style(jewel, f"vantara_stage_jewel_{label}",
                         "#8b3fa0", "jewel", "polished"))
        # Gold screws at both bridge feet with dark slots.
        screws: list[M.Mesh] = []
        slots: list[M.Mesh] = []
        for px, py in (p0, p3):
            head = M.chamfered_disc(max(0.16, width * 0.28),
                                    z_bridge_top - 0.02,
                                    z_bridge_top + 0.065, 0.04,
                                    segments=_seg(14, quality))
            head.translated(px, py, 0)
            screws.append(head)
            slot = M.box(-width * 0.17, -0.035, z_bridge_top + 0.055,
                         width * 0.17, 0.035, z_bridge_top + 0.078)
            slot.rotated_z(32.0 if label == "upper" else 58.0)
            slot.translated(px, py, 0)
            slots.append(slot)
        out.append(style(M.ensure_outward(M.merge(
            screws, f"vantara_stage_screws_{label}")),
            f"vantara_stage_screws_{label}", "#e0b178", "gold", "polished"))
        out.append(style(M.ensure_outward(M.merge(
            slots, f"vantara_stage_slots_{label}")),
            f"vantara_stage_slots_{label}", "#3a2c22", "gold", "matte"))

    # Upper-right pocket between the subdial, rim camo ring and upper barrel.
    cx1, cy1 = 8.15, 9.82
    if math.hypot(cx1 - wx, cy1 - wy) > wr + 1.0:
        out.append(skeleton_gear(cx1, cy1, 1.58, 1.15, 0.43, 22, 0.13,
                                 z_top + 0.055, "vantara_stage_gear_upper"))
        bridge_jewel(cx1, cy1, (cx1 - 1.72, cy1 - 0.62),
                     (cx1 + 1.95, cy1 + 0.85), 0.70, 0.27,
                     z_top + 0.315, 0.40, "upper")

    # Lower-left pocket outside the tourbillon aperture and lower barrel.
    cx2, cy2 = -10.78, -7.90
    if math.hypot(cx2 - wx, cy2 - wy) > wr + 1.0:
        out.append(skeleton_gear(cx2, cy2, 1.24, 0.90, 0.34, 18, 0.12,
                                 z_top + 0.050, "vantara_stage_gear_lower"))
        bridge_jewel(cx2, cy2, (cx2 - 1.72, cy2 - 0.60),
                     (cx2 + 1.70, cy2 + 0.64), 0.58, 0.23,
                     z_top + 0.265, 0.32, "lower")

    # Two compact rim pockets hold extra exposed wheels/bridges so the black
    # stage reads as an openworked movement around the automaton scenes.  They
    # scale with the display radius (identity at the canonical 49 mm study) so
    # every case diameter keeps the same part inventory and stays inside the
    # dial/camo perimeter.
    sr = display_r / 18.9952
    for label, (cx3, cy3), gr, sp, br, jr in (
        ("left", (-15.35, 4.60), 1.02, 13, 1.25, 0.30),
        ("rim", (8.35, 14.15), 1.05, 14, 1.30, 0.31),
    ):
        cx3, cy3 = cx3 * sr, cy3 * sr
        gr, br, jr = gr * sr, br * sr, jr * sr
        out.append(skeleton_gear(cx3, cy3, gr, gr * 0.70, gr * 0.28,
                                 sp, 0.11 * sr, z_top + 0.048,
                                 f"vantara_stage_gear_{label}"))
        bridge_jewel(cx3, cy3, (cx3 - br, cy3 - 0.35 * sr),
                     (cx3 + br, cy3 + 0.42 * sr), 0.46 * sr, 0.20 * sr,
                     z_top + 0.235, jr, label)

    # Small exposed jewel bearing beside the throne / piano / drum junction.
    jx, jy = -3.58 * sr, 2.88 * sr
    zj = z_top + 0.055
    ring = M.tube(0.58 * sr, 0.92 * sr, zj, zj + 0.13,
                  segments=_seg(20, quality))
    ring.translated(jx, jy, 0)
    out.append(style(ring, "vantara_stage_chaton_centre",
                     "#d9a48a", "rose_gold", "polished"))
    stone = M.dome(0.60 * sr, zj + 0.09, 0.22,
                   segments=_seg(20, quality), steps=6)
    stone.translated(jx, jy, 0)
    out.append(style(stone, "vantara_stage_jewel_centre",
                     "#8b3fa0", "jewel", "polished"))
    return out


# ---------------------------------------------------------------------------
def _vantara_scene_parts(spec: Spec, stack: dict, quality: str) -> list[M.Mesh]:
    """Procedural 3-D sculpted scene: figurine, piano with tiger, lion.

    The reference automaton carries miniature three-dimensional sculptures on
    the dial stage: a seated figure on a high-backed gold throne, a white tiger
    on a rose-gold camo grand piano and a golden lion on a curved green/white
    baguette plaque.  They are built here as genuine multi-colour, multi-shell
    volumetric meshes (ellipsoids, tapered swept tubes, extruded silhouettes,
    forwarded rails and faceted gem tiles) by
    :mod:`watchcad.vantara_models`; there are no pasted image sprites or
    embedded reference textures.  Every piece is visual-only: no brand
    wordmark, logo, gem certification or sculptor likeness is claimed.
    """
    layout = _vantara_layout(spec)
    display_r = _display_dial_radius(spec)
    return vantara_models.build_scene_parts(layout, stack, quality, display_r)


def _vantara_dial_drums(spec: Spec, stack: dict, quality: str) -> list[M.Mesh]:
    """Procedural 3-D models of the two visible white pavé music-box barrels.

    The reference stage shows two large diamond-set cylindrical barrels with
    rose-gold caps, bands and hubs lying across the upper-right and lower-left
    of the openworked dial.  The enclosed, moving drums remain under the real
    dial aperture; these presentation models are true circular cylinders with
    geometric faceted pavé studs and metal hardware.  They are
    visual-only and claim no gem, stone or material certificate.
    """
    comps = spec.get("movement.complications") or {}
    if "music-box" not in comps and "triple-axis-tourbillon" not in comps:
        return []
    layout = _vantara_layout(spec)
    display_r = _display_dial_radius(spec)
    return vantara_models.build_drum_parts(layout, stack, quality, display_r)


def _bevel_tile(depth: float, width: float, height: float) -> M.Mesh:
    """Closed bevelled baguette prism (local X radial depth, Y tangential width, Z height).

    The stone is a full-footprint block with a flat table and a crisp
    chamfered crown, so tightly packed stones read as flush channel-set
    baguettes rather than small raised pips on a baseplate.
    """
    base = M.box(-depth / 2, -width / 2, 0.0,
                 depth / 2, width / 2, height * 0.62)
    shoulder = M.box(-depth * 0.46, -width * 0.46, height * 0.62,
                     depth * 0.46, width * 0.46, height * 0.84)
    crown = M.box(-depth * 0.36, -width * 0.36, height * 0.84,
                  depth * 0.36, width * 0.36, height)
    return M.merge([base, shoulder, crown], "baguette")


def _vantara_case_camo_parts(spec: Spec, stack: dict, quality: str) -> list[M.Mesh]:
    """Channel-set green/white baguette bezel and full case-flank mosaic.

    Public photographs show the Vantara's signature treatment wrapping the
    entire case: a white-metal barrel with four tightly packed rows of mixed
    emerald/lime/clear baguettes around the flank, wide polished vertical
    separators, polished top and bottom rails, and a dense channel-set bezel
    ring under the tall domed crystal.  All stones are real bevelled volumes
    merged into tonal meshes; everything is a visual-only approximation, not
    a gem or metal certificate.
    """
    comps = set((spec.get("movement.complications") or {}).keys())
    if not ({"triple-axis-tourbillon", "music-box"} & comps):
        return []
    dial_r = _display_dial_radius(spec)
    case_r = float(spec.get("case.diameter_mm")) / 2
    rim = float(stack.get("z_bezel_top",
                          spec.get("case.thickness_mm") or 20.0))
    note = ("visual-only approximation of published green/white baguette case "
            "and bezel motif; not a gem, metal or stone certification")
    stone_note = ("visual-only pavé approximation around the bezel; not a "
                  "diamond, gem or stone certification")
    palette = [("#073d22", "dark"), ("#0f7338", "mid"),
               ("#63ba38", "light"), ("#edf6ee", "bright")]
    colour_by_name = {name: colour for colour, name in palette}
    out: list[M.Mesh] = []
    qf = {"low": 0.72, "medium": 0.86, "high": 1.0, "ultra": 1.08}.get(
        _quality_name(quality), 1.0)

    # ------------------------------------------------------------------
    # Top bezel channel at the rim elevation (the crystal rises above it)
    # ------------------------------------------------------------------
    inner_r = dial_r + 0.52
    outer_r = case_r - 1.72
    zbase0, zbase1 = rim - 0.30, rim + 0.001
    base = M.arc_ring(inner_r - 0.10, outer_r + 0.10, zbase0, zbase1,
                      segments=_seg(128, quality))
    _styled(base, "case_camo_base", "#03160d", "case", "dial", "matte")
    out.append(_visual_only(base, "green_camouflage_case_motif", note))
    for index, (r0, r1) in enumerate((
            (inner_r - 0.48, inner_r - 0.06),
            (outer_r + 0.04, outer_r + 0.30)), 1):
        rail = M.arc_ring(r0, r1, rim - 0.10, rim + 0.14,
                          segments=_seg(128, quality))
        _styled(rail, f"bezel_setting_rail_{index}", "#f5f8fc", "case",
                "steel", "polished")
        out.append(_visual_only(rail, "diamond_pave_bezel_motif", stone_note))

    groups: dict[str, list[M.Mesh]] = {name: [] for _, name in palette}
    produced = 0
    span = outer_r - inner_r
    ring_rows = 2
    for ring_index in range(ring_rows):
        mid = inner_r + span * (ring_index + 0.5) / ring_rows
        radial = span / ring_rows * 1.02
        count = max(48, int(round((2 * math.pi * mid / 0.90) * qf)))
        for index in range(count):
            angle = 2 * math.pi * (index + 0.5 * (ring_index % 2)) / count
            px, py = mid * math.cos(angle), mid * math.sin(angle)
            width = 2 * math.pi * mid / count * 1.03
            height = 0.24
            tile = _bevel_tile(radial, width, height)
            tile.rotated_z(math.degrees(angle))
            tile.translated(px, py, rim + 0.002)
            wave = (math.sin(3 * angle + ring_index * 1.35 + 0.4)
                    + 0.65 * math.sin(5 * angle - 0.9 * ring_index)
                    + 0.40 * math.cos(2 * angle + 1.1 * ring_index))
            key = (index * 41 + ring_index * 29) % 100
            if key < 20 or wave > 1.12:
                colour, name = palette[3]
            elif key < 49 or wave > 0.24:
                colour, name = palette[2]
            elif key < 83 or wave > -0.68:
                colour, name = palette[1]
            else:
                colour, name = palette[0]
            _styled(tile, f"case_camo_tile_{ring_index + 1}_{index + 1}",
                    colour, "case", "dial", "polished")
            groups[name].append(tile)
            produced += 1
    for _, name in palette:
        if not groups[name]:
            continue
        merged = M.merge(groups[name], f"case_camo_{name}")
        _styled(merged, merged.name, colour_by_name[name], "case", "dial",
                "polished")
        merged.meta["stones"] = len(groups[name])
        out.append(_visual_only(merged, "green_camouflage_case_motif", note))
    if produced:
        out[0].meta["stone_count"] = produced

    # Fine pavé ring on the polished white-metal outer bezel rim.
    count = 96 if _quality_name(quality) == "low" else (
        132 if _quality_name(quality) == "medium" else 168)
    pave_radius = (outer_r + 0.30 + case_r - 0.36) / 2.0
    discs = []
    for index in range(count):
        angle = 2 * math.pi * index / count
        stone = M.disc(0.17, rim + 0.02, rim + 0.095,
                       segments=_seg(8, quality))
        stone.translated(pave_radius * math.cos(angle),
                         pave_radius * math.sin(angle), 0)
        discs.append(stone)
    merged = M.merge(discs, "bezel_pave_ring")
    _styled(merged, merged.name, "#f7f9fc", "case", "steel", "polished",
            materials.finish("polished").get("texture"))
    merged.meta["stones"] = count
    out.append(_visual_only(merged, "diamond_pave_bezel_motif", stone_note))

    # ------------------------------------------------------------------
    # Full case-flank camo mosaic: 12 fluted panels, each carrying a flush
    # 4-row x 5-column field of mixed green/lime/clear baguettes, divided by
    # wide polished vertical bars and framed by polished top/bottom rails.
    # ------------------------------------------------------------------
    flank_z0, flank_z1 = 2.35, 12.98
    flank_r = case_r + 0.12
    flank_base = M.tube(case_r - 0.28, flank_r - 0.08,
                        flank_z0 + 0.04, flank_z1 - 0.04,
                        segments=_seg(96, quality))
    _styled(flank_base, "case_flank_camo_base", "#03160d", "case", "dial",
            "matte")
    out.append(_visual_only(flank_base, "green_camouflage_case_motif", note))
    for tag, z0, z1 in (
            ("case_flank_rail_bottom", flank_z0 - 0.30, flank_z0 + 0.18),
            ("case_flank_rail_top", flank_z1 - 0.18, flank_z1 + 0.34)):
        rail = M.tube(flank_r - 0.26, flank_r + 0.18, z0, z1,
                      segments=_seg(96, quality))
        _styled(rail, tag, "#eef2f7", "case", "steel", "polished")
        out.append(_visual_only(rail, "diamond_pave_bezel_motif", stone_note))

    flank_groups: dict[str, list[M.Mesh]] = {name: [] for _, name in palette}
    rows = 4
    sep_count = 12
    sep_deg = 360.0 / sep_count
    sep_w = 1.58
    sep_ang = math.degrees(sep_w / flank_r)
    cols_per_panel = 5
    usable_z0 = flank_z0 + 0.08
    row_h = (flank_z1 - flank_z0 - 0.16) / rows
    for panel in range(sep_count):
        a_start = panel * sep_deg + sep_ang * 0.5 + 0.32
        a_end = (panel + 1) * sep_deg - sep_ang * 0.5 - 0.32
        col_deg = (a_end - a_start) / cols_per_panel
        width = flank_r * math.radians(col_deg) * 0.93
        for row_index in range(rows):
            zc = usable_z0 + row_h * (row_index + 0.5)
            height = row_h * 0.95
            for col in range(cols_per_panel):
                deg = a_start + col_deg * (col + 0.5)
                ang = math.radians(deg)
                d_deg = ((deg + 180.0) % 360.0) - 180.0
                d_push = ((deg - 150.0 + 180.0) % 360.0) - 180.0
                if abs(d_deg) < 4.0 and abs(zc - 7.65) < 2.4:
                    continue
                if abs(d_push) < 2.0 and abs(zc - 7.65) < 1.6:
                    continue
                tile = _bevel_tile(0.36, width, height)
                px = (flank_r - 0.05) * math.cos(ang)
                py = (flank_r - 0.05) * math.sin(ang)
                tile.rotated_z(deg).translated(px, py, zc - height / 2.0)
                wave = (math.sin(4 * ang + row_index * 1.25 + 0.6)
                        + 0.7 * math.sin(7 * ang - 0.7 * row_index)
                        + 0.45 * math.cos(3 * ang + 0.9 * row_index))
                key = (panel * 53 + col * 29 + row_index * 71) % 100
                if key < 17 or wave > 1.02:
                    colour, name = palette[3]
                elif key < 47 or wave > 0.22:
                    colour, name = palette[2]
                elif key < 82 or wave > -0.68:
                    colour, name = palette[1]
                else:
                    colour, name = palette[0]
                _styled(tile, f"case_flank_tile_{row_index + 1}_"
                        f"{panel + 1}_{col + 1}", colour, "case", "dial",
                        "polished")
                flank_groups[name].append(tile)
                produced += 1
    for _, name in palette:
        if not flank_groups[name]:
            continue
        merged = M.merge(flank_groups[name], f"case_flank_camo_{name}")
        _styled(merged, merged.name, colour_by_name[name], "case", "dial",
                "polished")
        merged.meta["stones"] = len(flank_groups[name])
        out.append(_visual_only(merged, "green_camouflage_case_motif", note))
    if produced:
        out[0].meta["stone_count"] = produced

    # Wide polished white-metal separators dividing the flank into panels.
    for index in range(sep_count):
        deg = index * sep_deg + sep_deg * 0.5
        angle = math.radians(deg)
        sep = _bevel_tile(0.40, sep_w, flank_z1 - flank_z0)
        sep.rotated_z(deg).translated(
            (flank_r - 0.04) * math.cos(angle),
            (flank_r - 0.04) * math.sin(angle), flank_z0)
        _styled(sep, f"case_flank_separator_{index + 1}", "#eef2f7",
                "case", "steel", "polished")
        out.append(_visual_only(sep, "diamond_pave_bezel_motif", stone_note))
    return out


def _is_vantara(spec: Spec) -> bool:
    name = str(spec.get("meta.name") or "").lower()
    source = str(spec.get("meta.source_url") or "").lower()
    return "vantara" in name or "jacob_vantara" in source


def _is_speedmaster(spec: Spec) -> bool:
    text = (str(spec.get("meta.name") or "") + " "
            + str(spec.get("meta.source_url") or "")).lower()
    return "speedmaster" in text or "moonwatch" in text


def _is_nautilus(spec: Spec) -> bool:
    text = (str(spec.get("meta.name") or "") + " "
            + str(spec.get("meta.source_url") or "")).lower()
    return "nautilus" in text


def _is_royal_oak(spec: Spec) -> bool:
    text = (str(spec.get("meta.name") or "") + " "
            + str(spec.get("meta.source_url") or "")).lower()
    return "royal oak" in text or "royal_oak" in text


def _authored_features(spec: Spec, prefix: str) -> bool:
    """True when canonical B-rep features own a component with this prefix.

    Authored features render through :func:`brep_feature_parts`.  When a design
    authors, for example, ``lug_*`` solids, the mesh builder must not also emit
    its presentation lugs or the two sets would z-fight.  The prefix is an
    explicit, documented convention rather than a geometry heuristic.
    """
    document = spec.get("custom.features") or {}
    if not isinstance(document, dict):
        return False
    return any(str(key).lower().startswith(prefix)
               for key in document)


def _dial_art(spec: Spec) -> str:
    """Name of the procedural dial artwork the viewer should paint.

    The mesh kernel cannot emboss printed scales or tapisserie; the viewer
    paints those details into a square canvas that shares the dial's planar
    UV projection.  The key travels in the glTF material extras so the
    geometry stays portable and the texture remains a presentation layer.
    """
    if _is_vantara(spec):
        return "vantara"
    if _is_speedmaster(spec):
        return "speedmaster"
    if _is_nautilus(spec):
        return "nautilus"
    if _is_royal_oak(spec):
        return "royaloak"
    return ""


# The solver derives the dial at 90% of the case bore.  Published photographs
# of these references show a narrower crystal opening with a visibly wider
# bezel, so the visible dial is scaled down here without changing the canonical
# dial diameter that drawings, clearance checks and documents use.
_DISPLAY_DIAL_SCALE = {
    "speedmaster": 0.873,
    "nautilus": 0.883,
    "royaloak": 0.848,
    "vantara": 0.848,
}


def _display_dial_radius(spec: Spec) -> float:
    diameter = float(spec.get("dial.diameter_mm") or 32.0)
    return diameter / 2.0 * _DISPLAY_DIAL_SCALE.get(_dial_art(spec), 1.0)


def _tachymeter_parts(spec: Spec, stack: dict,
                      quality: str = "high") -> list[M.Mesh]:
    """Visual-only black tachymeter bezel for the Speedmaster family.

    The scale is painted into a planar texture on the bezel insert by the
    viewer; the geometry only carries the flat ceramic ring.  This is a
    presentation approximation, not a calibrated chronograph bezel.
    """
    if not _is_speedmaster(spec):
        return []
    d = float(spec.get("case.diameter_mm"))
    t = float(spec.get("case.thickness_mm"))
    ro = d / 2
    crystal_r = _display_dial_radius(spec) + 0.2
    lip = max(8.0, crystal_r - 0.10)
    seg = _seg(96, quality)
    note = ("visual-only tachymeter bezel approximation; the scale is painted "
            "by the viewer, with no chronograph-certification claim")
    art = "speedmaster_bezel"
    parts: list[M.Mesh] = []
    # Leave a visible polished-steel rim around the black insert: the Moonwatch
    # bezel is an insert seated in the case, and the metal edge is one of its
    # strongest front-view cues.
    insert = M.arc_ring(lip + 0.12, ro - 0.48, t + 0.005, t + 0.11,
                        start_deg=0, end_deg=360, segments=seg)
    # The viewer paints the printed tachymeter scale, the "TACHYMÈTRE" label and
    # the "dot over 90" into this ring's plan-projected texture.  Keeping it as
    # one thin annulus rather than sixty raised boxes preserves the flat
    # ceramic look of the reference bezel.
    insert.meta["dial_art"] = art
    insert.meta["uv_projection"] = "planar"
    _styled(insert, "tachymeter_insert", "#14171c", "case", "ceramic", "matte")
    parts.append(_visual_only(insert, "tachymeter_bezel", note))
    return parts


def build_parts(spec: Spec, quality: str = "high") -> list[M.Mesh]:
    quality = _quality_name(quality)
    stack = spec.get("derived.stack") or {}
    if not stack:
        raise ValueError("spec is not solved: run solver first")
    parts: list[M.Mesh] = []
    parts += case_parts(spec, stack, quality)
    parts += movement_parts(spec, stack, quality)
    parts += complication_parts(spec, stack, quality)
    parts += custom_geometry.build_parts(spec, quality)
    parts += brep_feature_parts(spec, quality)
    parts += dial_parts(spec, stack, quality)
    if _is_vantara(spec):
        parts += _vantara_scene_parts(spec, stack, quality)
        parts += _vantara_stage_details(spec, stack, quality)
        parts += _vantara_dial_drums(spec, stack, quality)
        parts += _vantara_case_camo_parts(spec, stack, quality)
    parts += _tachymeter_parts(spec, stack, quality)
    parts += hand_parts(spec, stack, quality)
    parts += strap_parts(spec, stack, quality)
    if _is_vantara(spec):
        for part in parts:
            part.meta = dict(part.meta or {})
            part.meta.setdefault("visual_series", "vantara")
    return parts


def brep_feature_parts(spec: Spec, quality: str = "high") -> list[M.Mesh]:
    """Render canonical B-rep feature solids as real viewer meshes.

    The same analytic solid is used for STEP export, so the viewport and the
    editable CAD file cannot drift apart.  The document is empty by default;
    nothing here runs unless a design actually authored B-rep features.
    """
    document = spec.get("custom.features") or {}
    if not document:
        return []
    from . import brep  # noqa: PLC0415 - optional OpenCascade path
    out: list[M.Mesh] = []
    try:
        feature_parts, _ = brep.build_feature_document(document)
    except Exception:  # noqa: BLE001 - optional kernel or invalid graph
        # Without OCP/CadQuery the viewport still renders the authored
        # analytic primitives through the pure-Python preview fallback; STEP
        # export and kernel validity remain conditional on the optional extra.
        try:
            fallback = brep.tessellate_feature_document_mesh(document)
        except Exception:  # noqa: BLE001 - invalid documents are vertex-checked
            return []
        for mesh in fallback:
            record = document.get(mesh.name) or {}
            _styled(mesh, mesh.name, mesh.color, mesh.role, mesh.material,
                    "brushed")
            mesh.meta.update({
                "brep_feature": True,
                "brep_feature_id": mesh.name,
                "brep_document": dict(document),
                "brep_method": "features_preview_fallback",
                "note": ("authored B-rep feature preview tessellated without "
                         "CadQuery/OCP; install the brep extra for STEP export"),
            })
            out.append(mesh)
        return out
    tolerance = {"low": 0.18, "medium": 0.12, "high": 0.06,
                 "ultra": 0.03}.get(_quality_name(quality), 0.08)
    for feature_part in feature_parts:
        record = document.get(feature_part.name) or {}
        kind = str(record.get("kind") or "")
        # A helical sweep is the one feature kind whose tessellation explodes:
        # four Chiron springs alone can out-triangulate the whole watch.  The
        # STEP solid is untouched; this only coarsens the real-time preview.
        part_tolerance = tolerance
        angular_tolerance = 0.10 if _quality_name(quality) == "ultra" else 0.20
        if kind == "spring":
            part_tolerance = max(tolerance * 3.0, 0.22)
            angular_tolerance = 0.50
        try:
            mesh = brep.tessellate_solid(
                feature_part.solid, feature_part.name,
                tolerance=part_tolerance, angular_tolerance=angular_tolerance)
        except Exception:  # noqa: BLE001 - report via verification, not a crash
            continue
        _styled(mesh, feature_part.name, feature_part.color, feature_part.role,
                feature_part.material, "brushed")
        mesh.meta.update({
            "brep_feature": True,
            "brep_feature_id": feature_part.name,
            "brep_document": dict(document),
            "brep_method": "features",
            "note": ("analytic B-rep feature solid triangulated for viewing; "
                     "STEP uses the same exact solid"),
        })
        out.append(mesh)
    return out


def dial_color(name: str) -> str:
    text = (name or "").strip()
    if text.startswith("#") and len(text) in (7, 4):
        body = text[1:]
        if all(c in "0123456789abcdefABCDEF" for c in body):
            if len(body) == 3:
                body = "".join(c * 2 for c in body)
            return f"#{body.lower()}"
    low = text.lower()
    for key, color in DIAL_COLORS.items():
        if key in low:
            return color
    return "#2b3037" if "dark" in low else "#3a4a5a"


def _lume_color(spec: Spec) -> str:
    return LUME_COLORS.get(str(spec.get("dial.lume_color") or "green"), LUME_COLORS["green"])


def _crystal_material(spec: Spec) -> str:
    return {"sapphire": "crystal", "mineral": "mineral", "acrylic": "acrylic"}.get(
        spec.get("case.crystal"), "crystal")


# ---------------------------------------------------------------------------
# Case
# ---------------------------------------------------------------------------
def _case_outline(spec: Spec) -> list[tuple[float, float]]:
    """Return a validated, normalised silhouette or an empty list.

    Stored points are normalised by their maximum radius.  Accepting either a
    list or a ``{"points": [...]}`` object keeps hand-authored starters and the
    image-reconstruction pipeline on the same field.
    """
    raw = spec.get("case.outline")
    points = raw.get("points") if isinstance(raw, dict) else raw
    if not isinstance(points, (list, tuple)) or len(points) < 8:
        return []
    out: list[tuple[float, float]] = []
    for point in points[:256]:
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError):
            return []
        if not (math.isfinite(x) and math.isfinite(y)):
            return []
        out.append((x, y))
    maximum = max(math.hypot(x, y) for x, y in out)
    if maximum <= 1e-9:
        return []
    # Prefer a normalisation where the 3-9 o'clock extent equals one: for a
    # cushion or octagon that makes ``case.diameter_mm`` the width across the
    # flanks, which is how watch cases are usually quoted.  Fall back to the
    # max-radius normalisation for a degenerate/tall outline.
    width = max(abs(x) for x, _ in out)
    divisor = width if width >= 0.2 else maximum
    return [(x / divisor, y / divisor) for x, y in out]


def _outline_scaled(points: list[tuple[float, float]], radius: float,
                    count: int | None = None) -> list[tuple[float, float]]:
    values = list(points)
    if count and len(values) != count:
        values = shapes.resample(values, count)
    factor = float(radius)
    return [(x * factor, y * factor) for x, y in values]


def _circle_points(radius: float, count: int) -> list[tuple[float, float]]:
    count = max(8, int(count))
    return [(float(radius) * math.cos(2.0 * math.pi * index / count),
             float(radius) * math.sin(2.0 * math.pi * index / count))
            for index in range(count)]


def _outline_radius(points: list[tuple[float, float]], angle_deg: float,
                    radius: float = 1.0) -> float:
    return shapes.radius_at(points, angle_deg) * float(radius)


def _outline_case_band(outline, ro: float, ri: float, t: float,
                       bezel_bottom: float, quality: str) -> M.Mesh:
    """Hollow case band whose exterior follows an arbitrary silhouette."""
    count = max(48, len(outline))
    outline = shapes.resample(outline, count)
    inner = _circle_points(ri, count)
    # A shallow lower chamfer and a narrower bezel seat, mirroring the revolved
    # case profile while keeping the outer silhouette exact at its widest point.
    sections = []
    for z, scale in ((0.80, 0.972), (1.02, 0.986), (1.65, 1.0),
                     (max(1.9, t - 2.35), 1.0),
                     (max(1.9, t - 1.72), 0.994),
                     (bezel_bottom + 0.12, 0.986),
                     (bezel_bottom, 0.966)):
        sections.append((_outline_scaled(outline, ro * scale, count), inner, z))
    return M.annular_loft(sections, "case_mid")


def _outline_ring(outline, outer_radius: float, inner_radius: float,
                  z0: float, z1: float, name: str,
                  top_scale: float = 1.0) -> M.Mesh:
    count = max(48, len(outline))
    outline = shapes.resample(outline, count)
    sections = [
        (_outline_scaled(outline, outer_radius, count),
         _outline_scaled(outline, inner_radius, count), z0),
        (_outline_scaled(outline, outer_radius * top_scale, count),
         _outline_scaled(outline, inner_radius, count), z1),
    ]
    return M.annular_loft(sections, name)


def _outline_crystal(outline, crystal_r: float, z0: float, height: float,
                     dome: float, quality: str) -> M.Mesh:
    """Curved/flat crystal following a non-circular bezel opening."""
    count = max(48, len(outline))
    outline = shapes.resample(outline, count)
    height = max(0.05, float(height))
    rise = max(0.05, min(float(dome), height))
    rings = []
    if rise >= height - 0.02:
        # A true domed lens: the edge sits at z0 and the crown reaches z0+rise.
        rings.append((_outline_scaled(outline, crystal_r, count), z0))
        rings.append((_outline_scaled(outline, crystal_r, count),
                      z0 + rise * 0.30))
        rings.append((_outline_scaled(outline, crystal_r * 0.965, count),
                      z0 + rise * 0.62))
        rings.append((_outline_scaled(outline, crystal_r * 0.86, count),
                      z0 + rise * 0.86))
        rings.append((_outline_scaled(outline, crystal_r * 0.62, count),
                      z0 + rise))
    else:
        land = max(0.02, height - rise)
        rings.append((_outline_scaled(outline, crystal_r, count), z0))
        rings.append((_outline_scaled(outline, crystal_r, count),
                      z0 + land))
        rings.append((_outline_scaled(outline, crystal_r * 0.97, count),
                      z0 + land + rise * 0.55))
        rings.append((_outline_scaled(outline, crystal_r * 0.80, count),
                      z0 + land + rise))
    return M.loft_rings(
        [[(x, y, z) for x, y in ring] for ring, z in rings], "crystal")


def _outline_rehaut(outline, dial_r: float, lip: float, z0: float, z1: float,
                    quality: str) -> M.Mesh:
    count = max(48, len(outline))
    outline = shapes.resample(outline, count)
    sections = [
        (_outline_scaled(outline, dial_r - 0.04, count),
         _outline_scaled(outline, max(1.0, dial_r - 0.14), count), z0),
        (_outline_scaled(outline, lip, count),
         _outline_scaled(outline, max(1.0, dial_r - 0.04), count), z1),
    ]
    return M.annular_loft(sections, "rehaut")


def case_parts(spec: Spec, stack: dict, quality: str = "high") -> list[M.Mesh]:
    d = float(spec.get("case.diameter_mm"))
    t = float(spec.get("case.thickness_mm"))
    l2l = float(spec.get("case.lug_to_lug_mm"))
    lug_w = float(spec.get("case.lug_width_mm"))
    case_material = CASE_MATERIALS.get(spec.get("case.material"), "steel")
    color = CASE_COLORS.get(spec.get("case.material"), STEEL)
    finish = str(spec.get("case.finish") or "brushed")
    if _is_vantara(spec):
        # Reference photographs show a white-metal case, bezel and lugs with a
        # rose-gold crown and pushers.  The canonical spec keeps the published
        # rose-gold/white-gold conflict pinned as `visual_only`; this is a
        # presentation override only, not a material claim.
        color = "#e3e7ec"
        case_material = "steel"
    ro = d / 2
    ri = max(8.0, ro - 1.6)
    bezel_h = 1.6
    bezel_top = t
    if _is_vantara(spec):
        # The 20 mm thickness includes the high domed sapphire; the metal
        # bezel/rim sits at the derived rim elevation with the crystal rising
        # above it to the case-top apex.
        bezel_top = float(stack.get("z_bezel_top") or t)
    bezel_bottom = bezel_top - bezel_h
    crystal_h = float(spec.get("case.crystal_thickness_mm") or 1.2)
    crystal_bottom = float(stack.get("z_crystal_bottom") or (t - crystal_h))
    crystal_r = _display_dial_radius(spec) + 0.2
    quality_segments = _seg(96, quality)
    profile = str(spec.get("case.profile") or "round")
    outline = _case_outline(spec)
    if outline:
        # A real silhouette needs enough points to keep its flats and corners;
        # the low/medium presets only reduce the tessellation of *circular*
        # primitives, not the authored plan.
        seg = max(48, len(outline))
    elif profile == "faceted":
        facet_count = max(6, min(16, int(spec.get("case.facet_count") or 8)))
        seg = min(quality_segments, facet_count)
    else:
        seg = quality_segments
    parts: list[M.Mesh] = []

    # Mid case: a revolved profile with a chamfered lower edge, a gently curved
    # flank and a step at the bezel seat.  A true variable-radius fillet needs a
    # solid kernel; this is a deterministic presentation approximation.  With a
    # faceted profile the radial segment count is lowered deliberately, so the
    # flat flanks are real mesh geometry rather than a drawn overlay.
    if outline:
        mid = _outline_case_band(outline, ro, ri, t, bezel_bottom, quality)
        # The custom band already includes a real lower chamfer and bezel seat.
        transition = _outline_ring(
            outline, ro - 0.08, ro - 0.72,
            bezel_bottom - 0.16, bezel_bottom + 0.06,
            "case_transition", top_scale=1.0)
    else:
        if _is_vantara(spec):
            # Thick round Opera-platform barrel: gentle convex flank between
            # a chamfered lower edge and the bezel shoulder.  The flank is
            # later dressed with the gem-set camo mosaic and metal rails.
            mid_profile = [
                (ri, 0.80), (ro - 1.15, 0.80), (ro - 0.42, 1.15),
                (ro - 0.08, 1.85), (ro, 2.65), (ro + 0.12, 6.0),
                (ro + 0.08, 9.8), (ro, 11.9), (ro - 0.28, bezel_bottom - 0.55),
                (ro - 0.68, bezel_bottom + 0.10), (ri + 0.25, bezel_bottom),
                (ri, bezel_bottom - 0.10),
            ]
        else:
            mid_profile = [
                (ri, 0.80), (ro - 0.9, 0.80), (ro - 0.35, 1.02), (ro, 1.65),
                (ro, t - 2.35), (ro - 0.22, t - 1.72), (ro - 0.70, bezel_bottom + 0.12),
                (ri + 0.25, bezel_bottom), (ri, bezel_bottom - 0.10),
            ]
        mid = M.revolve(mid_profile, segments=seg, closed=True)
        # A polished transition ring draws the eye along the bezel/case interface.
        transition = M.revolve([
            (ro - 0.72, bezel_bottom - 0.12), (ro - 0.08, bezel_bottom - 0.16),
            (ro - 0.08, bezel_bottom + 0.04), (ro - 0.72, bezel_bottom + 0.06),
        ], segments=seg, closed=True)
    _styled(mid, "case_mid", color, "case", case_material, finish,
            materials.finish(finish).get("texture"))
    _styled(transition, "case_transition", color, "case", case_material,
            "polished")
    parts += [mid, transition]

    # Spacer ring between movement and case wall: the movement sits on this
    # shoulder, not on the caseback, and cannot drift radially inside the case.
    movement_r = float(spec.get("movement.width_mm")) / 2
    z_back = float(stack.get("z_caseback_top", 1.2))
    z_plate_top = float(stack.get("z_plate_top", 2.4))
    spacer = M.tube(max(8.0, movement_r + 0.3), ro - 1.55,
                    z_back, z_plate_top, segments=seg)
    _styled(spacer, "movement_ring", "#3a3f46", "case", "steel", "bead-blasted")
    spacer.meta.update({"mount_interface": "movement_shoulder",
                        "movement_radius_mm": round(movement_r, 3)})
    parts.append(spacer)

    seat = M.tube(movement_r + 0.05, movement_r + 0.32,
                  z_back, z_plate_top + 0.12, segments=seg)
    _styled(seat, "movement_seat", "#8f959c", "case", "steel", "polished")
    seat.meta["mount_interface"] = "mainplate_perimeter"
    parts.append(seat)

    # Four screw posts tie the movement ring to the caseback.  They are real
    # metal columns with headed fasteners, not drawn mounting marks.
    mount_radius = min(ro - 3.6, movement_r + 2.1)
    for index, degrees in enumerate((45, 135, 225, 315)):
        angle = math.radians(degrees)
        x, y = mount_radius * math.cos(angle), mount_radius * math.sin(angle)
        post = M.disc(0.78, z_back, z_plate_top + 0.30, segments=_seg(20, quality))
        _styled(post.translated(x, y, 0), f"case_mount_post_{index + 1}",
                "#c2c9d0", "case", "steel", "brushed")
        parts.append(post)
        head = M.disc(1.12, z_plate_top + 0.30, z_plate_top + 0.52,
                      segments=_seg(20, quality))
        _styled(head.translated(x, y, 0), f"case_mount_screw_{index + 1}",
                "#d8dde2", "case", "steel", "polished")
        parts.append(head)
        slot = M.box(-0.72, -0.08, z_plate_top + 0.50,
                     0.72, 0.08, z_plate_top + 0.57)
        slot.rotated_z(degrees).translated(x, y, 0)
        _styled(slot, f"case_mount_slot_{index + 1}",
                "#5a6068", "case", "steel", "polished")
        parts.append(slot)

    # A thin liner closes the wall between the caseback seat and bezel seat.
    liner = M.tube(ro - 1.62, ro - 1.42, z_back, bezel_bottom,
                   segments=seg)
    _styled(liner, "case_inner_wall", "#8d949c", "case", case_material,
            finish)
    parts.append(liner)

    # Bezel: a closed profile with a chamfer and a crystal-retaining lip.  The
    # lip reaches in to the crystal edge; the earlier inner-radius clamp left a
    # wide open annulus between dial and bezel that read as a black moat.
    lip = max(8.0, crystal_r - 0.10)
    if outline:
        bezel = _outline_ring(outline, ro, lip, bezel_bottom, bezel_top,
                              "bezel", top_scale=0.984)
    else:
        bezel_profile = [
            (ri + 0.15, bezel_bottom), (ro, bezel_bottom),
            (ro, bezel_top - 0.30), (ro - 0.30, bezel_top),
            (lip, bezel_top), (lip, bezel_top - 0.55),
            (ri + 0.70, bezel_bottom + 0.10),
        ]
        bezel = M.revolve(bezel_profile, segments=seg, closed=True)
    if _is_speedmaster(spec):
        # The Moonwatch bezel is a black anodized/ceramic insert set inside the
        # steel case, not a wholly black bezel body.  Keep the bezel body in
        # case metal so a real polished rim frames the painted tachymeter
        # insert that _tachymeter_parts lays on its face.
        _styled(bezel, "bezel", color, "case", case_material, "polished")
    else:
        _styled(bezel, "bezel", color, "case", case_material, finish,
                materials.finish(finish).get("texture"))
    parts.append(bezel)

    bezel_style = str(spec.get("case.bezel") or "plain")
    if bezel_style in ("dive", "coin-edge", "fluted"):
        parts += _bezel_details(spec, t, ro, ri, lip, color, case_material,
                                bezel_style, quality, segments=seg)
    if _is_royal_oak(spec):
        parts += _royal_oak_bezel_screws(t, ro, lip, quality, outline=outline)
    if _is_nautilus(spec) and outline:
        # The Nautilus case hinges are the porthole's most distinctive feature.
        # The crown occupies the 3 o'clock side, so the 9 o'clock ear is the
        # one that reads in a front view.  It is a presentation solid merged
        # into the flank, not a boolean union.
        ear_x = -ro - 0.55
        ear = M.rounded_slab(2.2, 4.6, min(3.0, t - 1.0), 0.7,
                             segments=_seg(12, quality),
                             name="nautilus_hinge_ear")
        ear.translated(ear_x, 0.0, t - 3.5)
        _styled(ear, "nautilus_hinge_ear", color, "case", case_material, finish)
        parts.append(ear)
    # Authored B-rep lug/spring-bar features replace the mesh lugs exactly.
    # A non-circular steel bracelet reference has an integrated bracelet: the
    # bracelet meets the case flank directly, so no separate spring-bar lugs
    # should protrude from the measured silhouette.
    integrated = bool(outline) and str(
        spec.get("strap.material") or "") == "steel bracelet"
    if not _authored_features(spec, "lug") and not integrated:
        if _is_vantara(spec):
            parts += _vantara_lugs(spec, d, l2l, lug_w, color, case_material,
                                   finish, quality)
        else:
            parts += _lugs(spec, d, l2l, lug_w, color, case_material, finish,
                           quality)
    parts += _crown_parts(
        spec, d, t, color, case_material, finish, quality,
        radius_at=(lambda angle: _outline_radius(outline, angle, ro))
        if outline else None)
    parts += _caseback(spec, d, stack, color, case_material, finish, quality,
                       segments=seg)
    parts += _crystal_and_gasket(
        spec, crystal_r, crystal_bottom, crystal_h, t, quality,
        outline=outline, stack=stack)
    return parts


def _royal_oak_bezel_screws(t: float, ro: float, lip: float,
                            quality: str, outline=None) -> list[M.Mesh]:
    """Eight slotted screws in seats on the Royal Oak's octagonal bezel.

    The kernel cannot boolean-cut screw seats, so each screw is a shallow
    cylinder seated on the bezel top with a recessed slot.  It is the detail
    that most strongly identifies the reference from the front.  With an
    authored octagonal outline the screws sit over the eight vertices; the
    legacy faceted case keeps its flat-midpoint placement.  A thin dark seat
    ring gives the head an edge against the brushed bezel at normal viewing
    distance.
    """
    parts: list[M.Mesh] = []
    radius = (lip + ro) / 2.0
    head_r = min(1.05, max(0.72, (ro - lip) * 0.19))
    for index in range(8):
        degrees = (index * 45.0) if outline else (22.5 + index * 45.0)
        angle = math.radians(degrees)
        local = (_outline_radius(outline, degrees, 1.0)
                 if outline else 1.0)
        cx = radius * local * math.cos(angle)
        cy = radius * local * math.sin(angle)
        seat = M.tube(head_r * 1.02, head_r * 1.30, t + 0.002, t + 0.012,
                      segments=_seg(20, quality))
        _styled(seat.translated(cx, cy, 0), f"bezel_screw_seat_{index + 1}",
                "#3c424a", "case", "steel", "matte")
        seat.meta["detail"] = "royal_oak_bezel_screw"
        parts.append(seat)
        head = M.disc(head_r, t + 0.006, t + 0.075,
                      segments=_seg(20, quality))
        _styled(head.translated(cx, cy, 0), f"bezel_screw_{index + 1}",
                "#ccd3db", "case", "steel", "brushed")
        head.meta["detail"] = "royal_oak_bezel_screw"
        parts.append(head)
        slot = M.box(-head_r * 0.78, -0.065, t + 0.075,
                     head_r * 0.78, 0.065, t + 0.084)
        slot.rotated_z(math.degrees(angle) + 60.0).translated(cx, cy, 0)
        _styled(slot, f"bezel_screw_slot_{index + 1}", "#2e343b",
                "case", "steel", "polished")
        slot.meta["detail"] = "royal_oak_bezel_screw"
        parts.append(slot)
    return parts


def _bezel_details(spec, t, ro, ri, lip, color, case_material, style, quality,
                   segments=None):
    seg = int(segments or _seg(72, quality))
    parts: list[M.Mesh] = []
    if style == "dive":
        insert = M.arc_ring(lip + 0.15, ro - 0.12, t - 0.10, t + 0.02,
                            start_deg=0, end_deg=360, segments=seg)
        _styled(insert, "bezel_insert", "#1f242a", "case", "ceramic", "matte")
        parts.append(insert)
        # 5-minute graduations around the insert.
        step = 12 if _quality_name(quality) == "low" else 24
        for i in range(step):
            a = 360.0 * i / step
            tick = M.box(-0.06, ro - 1.55, t + 0.03, 0.06, ro - 0.35, t + 0.09)
            tick.rotated_z(a)
            _styled(tick, "bezel_tick", "#e8e4d8", "case", "ceramic", "polished")
            parts.append(tick)
        triangle = M.extrude([(0, ro - 1.55), (0.42, ro - 0.55), (-0.42, ro - 0.55)],
                             t + 0.03, t + 0.11, "bezel_triangle")
        _styled(triangle, "bezel_marker", "#d8bd6a", "case", "gold", "polished")
        parts.append(triangle)
    else:
        teeth = 36 if _quality_name(quality) == "low" else 54
        for i in range(teeth):
            a = 360.0 * i / teeth
            ridge = M.box(-0.16, ro - 0.30, t - 0.55, 0.16, ro + 0.12, t - 0.08)
            ridge.rotated_z(a)
            _styled(ridge, "bezel_ridge", color, "case", case_material,
                    "polished" if style == "fluted" else "brushed")
            parts.append(ridge)
        if style == "coin-edge":
            ring = M.tube(ro - 0.35, ro + 0.10, t - 0.70, t - 0.16, segments=seg)
            _styled(ring, "bezel_edge", color, "case", case_material, "polished")
            parts.append(ring)
    return parts


def _vantara_crown_parts(spec, side_radius, crown_z, crown_r, quality):
    """Flared rose-gold crown, violin-shaped winding crank and 10 o'clock pusher.

    Public descriptions of the Opera platform call the 3 o'clock control an
    oversized rose-gold violin-shaped winding crown: the violin body sits
    against the flank as the crank handle while a flared grip cylinder carries
    the winding interface; the music-box pusher sits at 10 o'clock.  Both the
    violin crank and the pusher are real multi-part geometry, visual-only and
    without any brand mark.
    """
    parts: list[M.Mesh] = []
    rose = "#d9a08a"
    rose_light = "#e8bfa8"
    rose_dark = "#b57961"
    seg32 = _seg(32, quality)
    seg40 = _seg(40, quality)

    # Crown stem through the tall flank into the case.
    tube = M.disc(crown_r * 0.50, 0, 1.25, segments=seg32)
    tube.verts = [(x + side_radius - 0.25, y, z + crown_z)
                  for x, y, z in rotate_y(tube.verts, 90)]
    _styled(tube, "crown_tube", rose_dark, "case", "rose_gold", "polished")
    parts.append(tube)

    # Flared crown body: a closed revolved profile, then laid on the +X axis.
    offset = side_radius + 1.02
    profile = [
        (0.0, 0.0), (crown_r * 0.76, 0.0),
        (crown_r * 0.82, 0.35), (crown_r * 0.92, 1.15),
        (crown_r * 1.03, 1.85), (crown_r * 1.00, 2.10),
        (crown_r * 0.80, 2.22), (0.0, 2.22),
    ]
    crown = M.revolve(profile, segments=seg40, closed=True)
    crown.verts = [(x + offset, y, z + crown_z)
                   for x, y, z in rotate_y(crown.verts, 90)]
    _styled(crown, "crown", rose, "case", "rose_gold", "polished")
    crown.meta["adjuster"] = "winding"
    crown.meta["provenance_tag"] = "visual_only"
    parts.append(crown)

    # Knurled grip band centred on the flared body; the teeth are real
    # radial geometry, not a texture.
    grip = M.knurled_disc(crown_r * 0.99, 0.58, 1.28,
                          teeth=_seg(36, quality), depth=0.22,
                          segments=seg40)
    grip.verts = [(x + offset, y, z + crown_z)
                  for x, y, z in rotate_y(grip.verts, 90)]
    _styled(grip, "crown_grip", rose_light, "case", "rose_gold", "polished")
    parts.append(grip)

    cap = M.chamfered_disc(crown_r * 0.67, 0.0, 0.30, 0.07,
                           segments=seg32)
    cap.verts = [(x + offset + 2.22, y, z + crown_z)
                 for x, y, z in rotate_y(cap.verts, 90)]
    _styled(cap, "crown_cap", rose_light, "case", "rose_gold", "polished")
    parts.append(cap)

    # Raised fluted petals radiating around the crown face so the flared
    # winding crown reads as a fluted rose-gold control, not a plain disc.
    flute_shells: list[M.Mesh] = []
    flute_count = 18
    face_x = offset + 2.185
    flute_r = crown_r * 0.82
    for k in range(flute_count):
        ang = 360.0 * k / flute_count
        petal = M.box(face_x - 0.055, flute_r - 0.17, -0.105,
                      face_x + 0.075, flute_r + 0.20, 0.105)
        petal.rotated("x", ang)
        petal.translated(0.0, 0.0, crown_z)
        flute_shells.append(petal)
    flute_ring = M.torus(crown_r * 0.56, 0.075,
                         segments=_seg(32, quality),
                         wire_segments=_seg(6, quality))
    flute_ring.verts = [(z + face_x, y, x + crown_z)
                        for x, y, z in flute_ring.verts]
    flute_shells.append(flute_ring)
    flutes = M.ensure_outward(M.merge(flute_shells, "crown_flutes"))
    _styled(flutes, "crown_flutes", rose_light, "case", "rose_gold",
            "polished")
    flutes.meta["provenance_tag"] = "visual_only"
    parts.append(flutes)

    # Small music-box activation pusher at 10 o'clock (150 degrees).
    def radial_place(verts, degrees, radial_offset):
        theta = math.radians(degrees)
        ca, sa = math.cos(theta), math.sin(theta)
        placed = []
        for x, y, z in rotate_y(verts, 90):
            x += radial_offset
            placed.append((x * ca - y * sa, x * sa + y * ca, z + crown_z))
        return placed

    flank_outer = side_radius + 0.38
    pusher = M.disc(0.42, 0.0, 0.72, segments=_seg(20, quality))
    pusher.verts = radial_place(pusher.verts, 150.0, flank_outer)
    _styled(pusher, "pusher", rose, "case", "rose_gold", "polished")
    pusher.meta["activates"] = "music_box"
    pusher.meta["provenance_tag"] = "visual_only"
    parts.append(pusher)
    collar = M.tube(0.46, 0.76, 0.0, 0.26, segments=_seg(24, quality))
    collar.verts = radial_place(collar.verts, 150.0, flank_outer - 0.04)
    _styled(collar, "pusher_collar", rose_dark, "case", "rose_gold",
            "polished")
    collar.meta["provenance_tag"] = "visual_only"
    parts.append(collar)

    parts += _vantara_violin_crank(side_radius, crown_z, quality)
    return parts


def _vantara_violin_crank(ro, crown_z, quality):
    """Rose-gold violin-shaped winding crank lying against the 3-4 o'clock flank.

    The Opera platform's signature control is an oversized rose-gold winding
    crank shaped like a violin, its neck/scroll meeting the flared crown near
    3 o'clock while the body sweeps down the flank toward 4-5 o'clock.  This
    builder models the complete instrument as solid, multi-part geometry:
    carved rib box, arched top with purfling, f-holes, fingerboard, strings,
    bridge, tailpiece, pegbox, pegs and scroll.  Visual-only presentation; no
    brand mark.
    """
    parts: list[M.Mesh] = []
    rose = "#c58a6b"
    rose_light = "#e3b79a"
    rose_dark = "#8f5a42"
    rose_deep = "#4f2c20"
    string_color = "#f4d8c4"

    theta = math.radians(-18.0)
    center_r = ro + 0.38
    cx, cy = center_r * math.cos(theta), center_r * math.sin(theta)
    tx, ty = -math.sin(theta), math.cos(theta)      # tangential, +u -> 3 o'clock
    nx, ny = math.cos(theta), math.sin(theta)       # radial outward, +w
    z_center = crown_z

    def to_world(mesh: M.Mesh) -> M.Mesh:
        mesh.verts = [
            (cx + tx * u + nx * w, cy + ty * u + ny * w, z_center + v)
            for u, v, w in mesh.verts
        ]
        return mesh

    def add(mesh: M.Mesh, name: str, color: str, finish: str = "polished",
            material_key: str = "rose_gold") -> None:
        to_world(mesh)
        _styled(mesh, name, color, "case", material_key, finish)
        mesh.meta["provenance_tag"] = "visual_only"
        mesh.meta["detail"] = "violin_winding_crank"
        parts.append(mesh)

    # Violin outline in local (u along the flank tangent, v vertical, w radial
    # outward).  Lower bout at -u (toward 4-5 o'clock), C-bout waist, upper
    # bout, narrow neck/pegbox and scroll at +u (toward 3 o'clock).
    upper = [
        (-5.25, 0.06), (-5.14, 0.78), (-4.74, 1.54), (-4.18, 1.96),
        (-3.48, 2.14), (-2.78, 2.06), (-2.20, 1.78), (-1.78, 1.42),
        (-1.34, 1.27), (-0.94, 1.42), (-0.54, 1.72), (0.02, 1.88),
        (0.58, 1.78), (1.06, 1.50), (1.54, 1.04), (1.94, 0.74),
        (2.24, 0.50), (2.42, 0.39), (3.12, 0.37), (3.92, 0.37),
        (4.54, 0.42), (4.76, 0.58), (5.02, 0.64), (5.28, 0.56),
        (5.42, 0.31), (5.42, 0.0),
    ]
    lower = [(u, -v) for u, v in reversed(upper[1:-1])]
    outline = upper + lower

    # Rib box body and slightly inset arched soundboard plate.
    add(_vantara_extrude_poly(outline, -0.52, 0.30),
        "crown_violin_body", rose)
    centroid_u = sum(u for u, _ in outline) / len(outline)
    plate_outline = [(centroid_u + (u - centroid_u) * 0.94, v * 0.94)
                     for u, v in outline]
    add(_vantara_extrude_poly(plate_outline, 0.26, 0.45),
        "crown_violin_top", rose_light)

    # Raised purfling channel following the soundboard outline.
    purfling_path = [(centroid_u + (u - centroid_u) * 0.895, v * 0.895)
                     for u, v in outline]
    purfling = _vantara_tube_along(
        purfling_path, 0.462, [0.055] * len(purfling_path),
        [0.034] * len(purfling_path), segs=6, closed=True)
    add(purfling, "crown_violin_purfling", rose_dark)

    # Dark C-bout f-holes raised slightly on the soundboard.
    f_shells: list[M.Mesh] = []
    for side in (-1, 1):
        f_path = [
            (-2.38, side * 0.80), (-2.20, side * 0.98),
            (-1.75, side * 1.04), (-1.35, side * 0.90),
            (-1.02, side * 0.82), (-0.72, side * 0.90),
            (-0.52, side * 1.04),
        ]
        f_shells.append(_vantara_tube_along(
            f_path, 0.466, [0.075] * len(f_path), [0.036] * len(f_path),
            segs=6))
        for u_end, v_end in ((-2.38, side * 0.80), (-0.52, side * 1.04)):
            dot = _vantara_ellipsoid(u_end, v_end, 0.466, 0.13, 0.13, 0.036,
                                     seg_u=_seg(10, quality),
                                     rings=max(4, _seg(10, quality) // 2))
            f_shells.append(dot)
    add(M.merge(f_shells, "violin_fholes"), "crown_violin_fholes",
        rose_deep, "satin")

    # Fingerboard from the pegbox over the upper bout.
    board = M.box(-0.55, -0.44, 0.44, 4.95, 0.44, 0.58)
    board.verts = [(u, v * (0.58 if u < 0.8 else 1.0), w)
                   for u, v, w in board.verts]
    add(board, "crown_violin_fingerboard", rose_deep)

    # Four strings stretched from tailpiece to scroll, lifted over the bridge.
    strings: list[M.Mesh] = []
    for v in (-0.29, -0.10, 0.10, 0.29):
        strings.append(M.box(-4.15, v - 0.032, 0.585,
                             5.00, v + 0.032, 0.625))
    add(M.merge(strings, "violin_strings"), "crown_violin_strings",
        string_color, material_key="rose_gold")

    # Bridge: a real upright carved slab with open cut-outs suggested by two
    # piers, standing proud of the strings.
    bridge_parts = [
        M.box(-1.82, -0.62, 0.44, -1.70, 0.62, 0.74),
        M.box(-1.78, -0.62, 0.70, -1.61, -0.34, 0.78),
        M.box(-1.78, 0.34, 0.70, -1.61, 0.62, 0.78),
        M.box(-1.78, -0.12, 0.72, -1.61, 0.12, 0.79),
    ]
    add(M.merge(bridge_parts, "violin_bridge"), "crown_violin_bridge",
        rose_light)

    # Tailpiece with a tapered ebony-like shape and fine frets.
    tail_poly = [(-4.92, 0.0), (-4.35, 0.70), (-2.25, 0.34),
                 (-2.10, 0.0), (-2.25, -0.34), (-4.35, -0.70)]
    tail = _vantara_extrude_poly(tail_poly, 0.44, 0.62)
    add(tail, "crown_violin_tailpiece", rose_dark, "satin")
    endpin = M.disc(0.24, 0.0, 0.42, segments=_seg(14, quality))
    endpin.verts = [(v, w, s) for s, v, w in endpin.verts]
    # map local disc axis onto -u end button
    endpin.verts = [(-5.42 + s, v, w) for s, v, w in endpin.verts]
    add(endpin, "crown_violin_endpin", rose_light)

    # Pegbox cheeks, scroll volute and four tuning pegs.
    scroll_shells: list[M.Mesh] = [
        _vantara_ellipsoid(4.76, 0.0, 0.20, 0.60, 0.40, 0.34,
                           seg_u=_seg(16, quality),
                           rings=_seg(8, quality)),
        _vantara_ellipsoid(5.32, 0.0, 0.24, 0.36, 0.48, 0.44,
                           seg_u=_seg(18, quality),
                           rings=_seg(9, quality)),
        _vantara_ellipsoid(5.34, 0.0, 0.42, 0.22, 0.26, 0.20,
                           seg_u=_seg(14, quality),
                           rings=_seg(7, quality)),
    ]
    for u_peg, v_peg in ((4.72, 0.66), (4.98, 0.74),
                         (4.72, -0.66), (4.98, -0.74)):
        scroll_shells.append(_vantara_ellipsoid(
            u_peg, v_peg, 0.20, 0.16, 0.34, 0.16,
            seg_u=_seg(12, quality), rings=_seg(6, quality)))
        scroll_shells.append(_vantara_ellipsoid(
            u_peg, v_peg * 1.22, 0.20, 0.11, 0.16, 0.13,
            seg_u=_seg(10, quality), rings=_seg(5, quality)))
    # Scroll spiral ridge wrapped around the volute cheek.
    spiral_path = []
    for i in range(13):
        t = i / 12.0
        ang = math.radians(30.0 + 420.0 * t)
        rr = 0.34 * (1.0 - 0.72 * t)
        spiral_path.append((5.34 + rr * math.cos(ang), rr * math.sin(ang)))
    scroll_shells.append(_vantara_tube_along(
        spiral_path, 0.54, [0.055] * len(spiral_path),
        [0.035] * len(spiral_path), segs=6))
    add(M.merge(scroll_shells, "violin_scroll"), "crown_violin_scroll",
        rose_light)
    return parts


def _vantara_lugs(spec, d, l2l, lug_w, color, case_material, finish, quality):
    """Short integrated lugs blending out of the tall Vantara flank.

    The reference lugs are short camo-set horns that emerge from the mid/upper
    flank and curve down to the spring bar, rather than low generic slabs.  Each
    lug is a swept solid; small bevelled baguette tiles are set on its upper
    face and grouped into the same four camo tones as the bezel/flank.
    """
    parts: list[M.Mesh] = []
    ro = d / 2.0
    corner_steps = max(2, int(round(3 * _QUALITY[_quality_name(quality)])))
    lug_style = str(spec.get("case.lug_style") or "curved")
    lx_values = (-1, 1) if int(spec.get("case.lug_count") or 4) >= 4 else (0,)
    palette = [("#063f25", "dark"), ("#0b6f3d", "mid"),
               ("#1aa257", "light"), ("#eef7f0", "bright")]
    colour_by_name = {name: colour for colour, name in palette}
    camo_groups: dict[str, list[M.Mesh]] = {name: [] for _, name in palette}
    note = ("visual-only approximation of the published camo-set integrated "
            "lug motif; not a gem or metal certificate")
    for side in (-1, 1):
        for lx in lx_values:
            x_center = lx * lug_w / 4.0
            y_root = side * (ro - 1.55)
            y_tip = side * (l2l / 2.0 - 0.30)
            arch = 0.0 if lug_style == "straight" else 0.20
            # (fraction, z, width, thickness)
            stations = (
                (0.0, 8.35, lug_w * 0.33, 2.95),
                (0.16, 8.02 + arch, lug_w * 0.325, 2.90),
                (0.32, 7.35 + arch, lug_w * 0.320, 2.82),
                (0.48, 6.45 + arch, lug_w * 0.310, 2.72),
                (0.64, 5.45 + arch, lug_w * 0.300, 2.60),
                (0.80, 4.35, lug_w * 0.290, 2.46),
                (0.92, 3.55, lug_w * 0.278, 2.34),
                (1.0, 3.02, lug_w * 0.268, 2.24),
            )
            path = []
            sections = []
            for fraction, z, width, thickness in stations:
                y = y_root + (y_tip - y_root) * fraction
                x = x_center * (1.0 - 0.06 * fraction)
                path.append((x, y, z))
                sections.append((width, thickness,
                                 min(1.25, width * 0.16, thickness * 0.34)))
            lug = M.sweep_sections(path, sections, "lug",
                                   corner_segments=corner_steps)
            _styled(lug, "lug", "#d7dde2", "case", "white_gold", "polished")
            lug.meta["provenance_tag"] = "visual_only"
            parts.append(lug)

            # Short shoulder root where the horn flows out of the flank.
            root_path = [
                (x_center, side * (ro - 2.30), 8.55),
                (x_center, side * (ro - 1.15), 8.42),
                (x_center * 0.995, side * (ro + 0.10), 8.02),
            ]
            root_sections = [
                (lug_w * 0.345, 3.35, 1.15),
                (lug_w * 0.34, 3.25, 1.12),
                (lug_w * 0.33, 3.15, 1.08),
            ]
            root = M.sweep_sections(root_path, root_sections, "lug_root",
                                    corner_segments=corner_steps)
            _styled(root, "lug_root", "#cfd6dc", "case", "white_gold", "polished")
            root.meta["provenance_tag"] = "visual_only"
            parts.append(root)

            # Camo baguette tiles on the upper lug face.  The upper face
            # normal of each swept segment is the section's secondary axis.
            for seg_index in range(len(path) - 1):
                p0, p1 = path[seg_index], path[seg_index + 1]
                s0, s1 = sections[seg_index], sections[seg_index + 1]
                mid = (seg_index + 0.5) / (len(path) - 1)
                if mid < 0.16 or mid > 0.93:
                    continue
                pc = tuple((p0[a] + p1[a]) / 2.0 for a in range(3))
                tangent = tuple(p1[a] - p0[a] for a in range(3))
                tlen = math.sqrt(sum(v * v for v in tangent)) or 1.0
                tangent = tuple(v / tlen for v in tangent)
                primary = (1.0, 0.0, 0.0)
                secondary = (
                    0.0,
                    -tangent[2],
                    tangent[1],
                ) if side > 0 else (
                    0.0,
                    tangent[2],
                    -tangent[1],
                )
                # mirror-safe normal pointing away from the case interior:
                if secondary[1] * side + secondary[2] * 0 < -0.2:
                    secondary = (0.0, -secondary[1], -secondary[2])
                # Use the exact perpendicular frame for the swept loop.
                sec = (primary[1] * tangent[2] - primary[2] * tangent[1],
                       primary[2] * tangent[0] - primary[0] * tangent[2],
                       primary[0] * tangent[1] - primary[1] * tangent[0])
                if sec[1] * side < 0:
                    sec = (-sec[0], -sec[1], -sec[2])
                height = (s0[1] + s1[1]) / 2.0
                centre = tuple(pc[a] + sec[a] * (height / 2.0 - 0.08)
                               for a in range(3))
                full_width = (s0[0] + s1[0]) / 2.0
                tile_w = full_width * 0.235
                seg_len = math.sqrt(sum((p1[a] - p0[a]) ** 2
                                         for a in range(3)))
                tile_l = min(1.75, seg_len * 0.86)
                for col in (-1.0, -0.34, 0.34, 1.0):
                    tile = _lug_camo_tile(tile_w, tile_l, 0.28)
                    span = max(0.0, full_width / 2.0 - tile_w / 2.0 - 0.10)
                    centre_col = tuple(centre[a] + primary[a] * col * span
                                       for a in range(3))
                    _place_on_frame(tile, centre_col, primary, tangent, sec)
                    M.ensure_outward(tile)
                    tone_v = (math.sin(1.7 * seg_index + 1.1 * col * 8.0
                                       + (0.8 if side > 0 else 0.0))
                              + 0.6 * math.cos(2.1 * mid * 4.0))
                    if (seg_index * 7 + int(col * 100)) % 13 == 0 or tone_v > 1.0:
                        choice = palette[3]
                    elif tone_v > 0.25:
                        choice = palette[2]
                    elif tone_v > -0.55:
                        choice = palette[1]
                    else:
                        choice = palette[0]
                    _styled(tile, f"lug_camo_{choice[1]}", choice[0], "case",
                            "dial", "polished")
                    camo_groups[choice[1]].append(tile)

        bar = M.disc(0.45, 0.0, lug_w + 0.4, segments=_seg(16, quality))
        bar.verts = rotate_y(bar.verts, 90)
        bar.verts = [(x - (lug_w + 0.4) / 2.0,
                      y + side * (l2l / 2.0 - 1.10), z + 3.02)
                     for x, y, z in bar.verts]
        _styled(bar, "spring_bar", DARK_STEEL, "case", "spring", "polished")
        parts.append(bar)
    for _, name in palette:
        if not camo_groups[name]:
            continue
        merged = M.ensure_outward(M.merge(camo_groups[name], f"lug_camo_{name}"))
        _styled(merged, merged.name, colour_by_name[name], "case", "dial",
                "polished")
        merged.meta["stones"] = len(camo_groups[name])
        parts.append(_visual_only(merged, "green_camouflage_case_motif", note))
    return parts


def _lug_camo_tile(width, length, height):
    base = M.box(-width / 2, -length / 2, 0.0,
                 width / 2, length / 2, height * 0.68)
    crown = M.box(-width * 0.32, -length * 0.32, height * 0.68,
                  width * 0.32, length * 0.32, height)
    return M.merge([base, crown], "lug_camo_tile")


def _lugs(spec, d, l2l, lug_w, color, case_material, finish, quality):
    """Build solid lugs whose centre-line follows the case-to-strap curve.

    The root starts inside the case flank and the tip ends at the spring-bar
    axis.  Width, thickness and centre height vary along that path, so the top
    surface reads as a continuous curved lug rather than a flat slab.
    """
    parts: list[M.Mesh] = []
    lug_count = int(spec.get("case.lug_count") or 4)
    lx_values = (-1, 1) if lug_count >= 4 else (0,)
    lug_style = str(spec.get("case.lug_style") or "curved")
    corner_steps = max(2, int(round(3 * _QUALITY[_quality_name(quality)])))
    for side in (-1, 1):
        y_root = side * (d / 2 - 1.0)
        y_tip = side * (l2l / 2 - 0.25)
        for lx in lx_values:
            path: list[tuple[float, float, float]] = []
            sections: list[tuple[float, float, float]] = []
            for fraction in (0.0, 0.30, 0.66, 1.0):
                y = y_root + (y_tip - y_root) * fraction
                arch = math.sin(math.pi * fraction) if lug_style != "straight" else 0.0
                centre_z = 2.72 + 0.34 * arch + 0.16 * fraction
                centre_x = lx * lug_w / 4.0 * (1.0 - 0.035 * fraction)
                width = max(6.0, lug_w / 2.05 - 0.85 * fraction)
                height = 3.0 - 0.72 * fraction
                radius = min(1.05, width * 0.16, height * 0.30)
                path.append((centre_x, y, centre_z))
                sections.append((width, height, radius))
            lug = M.sweep_sections(path, sections, "lug",
                                   corner_segments=corner_steps)
            if lug_style in ("curved", "drilled"):
                root_path = [
                    (lx * lug_w / 4.0, side * (d / 2 - 2.0), 2.68),
                    (lx * lug_w / 4.0, side * (d / 2 - 0.6), 2.82),
                    (lx * lug_w / 4.0 * 0.99, side * (d / 2 + 0.9), 2.88),
                ]
                root_sections = []
                for fade in (0.0, 0.5, 1.0):
                    width = max(6.0, lug_w / 2.25 - 0.35 * fade)
                    root_sections.append((width, 3.15 - 0.25 * fade,
                                          min(0.9, width * 0.16)))
                root = M.sweep_sections(root_path, root_sections, "lug_root",
                                        corner_segments=corner_steps)
                _styled(root, "lug_root", color, "case", case_material, finish)
                parts.append(root)
            _styled(lug, "lug", color, "case", case_material, finish,
                    materials.finish(finish).get("texture"))
            parts.append(lug)
            if lug_style == "drilled":
                pin = M.disc(0.28, 0.0, 0.32, segments=_seg(16, quality))
                pin.verts = [(x, y, z_) for x, y, z_ in rotate_y(pin.verts, 90)]
                pin.verts = [(x + lx * lug_w / 2.6, y + side * (l2l / 2 - 1.2),
                              z_ + 3.0) for x, y, z_ in pin.verts]
                _styled(pin, "lug_pin", DARK_STEEL, "case", "steel", "polished")
                parts.append(pin)
        bar = M.disc(0.45, 0.0, lug_w + 0.4, segments=_seg(16, quality))
        bar.verts = rotate_y(bar.verts, 90)
        bar.verts = [(x - (lug_w + 0.4) / 2, y + side * (l2l / 2 - 1.1),
                      z + 3.0) for x, y, z in bar.verts]
        _styled(bar, "spring_bar", DARK_STEEL, "case", "spring", "polished")
        parts.append(bar)
    return parts


def _crown_parts(spec, d, t, color, case_material, finish, quality,
                 radius_at=None):
    parts: list[M.Mesh] = []
    if _is_vantara(spec):
        # The Vantara study keeps a white-metal case but a rose-gold crown,
        # crown cap, guards and pushers in the reference photographs.
        color = "#d9a08a"
        case_material = "rose_gold"
        finish = "polished"
    crown_r = float(spec.get("case.crown_diameter_mm")) / 2
    crown_z = (spec.get("derived.stack") or {}).get("z_crown_axis")
    if crown_z is None:
        crown_z = float(spec.get("case.crown_height_mm") or t * 0.45)
    side_radius = float(radius_at(0.0)) if radius_at else d / 2
    if _is_vantara(spec):
        return _vantara_crown_parts(spec, side_radius, crown_z, crown_r,
                                    quality)
    tube = M.disc(crown_r * 0.52, 0, 1.15, segments=_seg(32, quality))
    tube.verts = [(x + side_radius + 0.15, y, z + crown_z)
                  for x, y, z in rotate_y(tube.verts, 90)]
    _styled(tube, "crown_tube", DARK_STEEL, "case", "steel", "polished")
    parts.append(tube)

    # Knurled crown body.  The ridges are real radial geometry, not a texture.
    crown = M.knurled_disc(crown_r, 0.0, 2.2, teeth=_seg(36, quality),
                           depth=min(0.35, crown_r * 0.28),
                           segments=_seg(40, quality))
    crown.verts = [(x, y, z) for x, y, z in rotate_y(crown.verts, 90)]
    crown.verts = [(x + side_radius + 1.05, y, z + crown_z)
                   for x, y, z in crown.verts]
    # The Moonwatch crown is polished, unlike the brushed case band, so it
    # reads as a separate control instead of blending into the flank.
    crown_finish = "polished" if _is_speedmaster(spec) else finish
    _styled(crown, "crown", color, "case", case_material, crown_finish)
    if "date" in (spec.get("movement.complications") or {}):
        # On a date watch the crown is also the quick-set/time-setting control.
        crown.meta["adjuster"] = "date-time"
    parts.append(crown)
    cap = M.disc(crown_r * 0.78, 0.0, 0.22, segments=_seg(32, quality))
    cap.verts = [(x, y, z) for x, y, z in rotate_y(cap.verts, 90)]
    cap.verts = [(x + side_radius + 3.28, y, z + crown_z)
                 for x, y, z in cap.verts]
    _styled(cap, "crown_cap", color, "case", case_material, "polished")
    parts.append(cap)

    guards = bool(spec.get("case.crown_guards")) or (
        spec.get("case.bezel") == "dive" and int(spec.get("case.water_resistance_m") or 0) >= 200)
    if guards:
        for side in (-1, 1):
            guard = M.rounded_slab(1.2, 2.8, 2.5, 0.4,
                                   segments=_seg(6, quality), name="crown_guard")
            guard.rotated_z(90).translated(
                side_radius + 0.55, side * (crown_r + 0.75), crown_z - 0.7)
            _styled(guard, "crown_guard", color, "case", case_material, finish)
            parts.append(guard)

    complications = spec.get("movement.complications") or {}

    def radial_place(verts, degrees, offset):
        theta = math.radians(degrees)
        ca, sa = math.cos(theta), math.sin(theta)
        placed = []
        for x, y, z in rotate_y(verts, 90):
            x += offset
            placed.append((x * ca - y * sa, x * sa + y * ca, z + crown_z))
        return placed

    # A date-correcting push piece sits at 10 o'clock on watches that expose a
    # quick-set date.  It is deliberately small and nearly flush, unlike the
    # two chronograph pushers at 2 and 4 o'clock.
    if "date" in complications or "day-date" in complications:
        offset = (float(radius_at(150.0)) if radius_at else d / 2) - 0.18
        corrector = M.tube(0.20, 0.44, 0.0, 0.42, segments=_seg(20, quality))
        corrector.verts = radial_place(corrector.verts, 150.0, offset)
        _styled(corrector, "date_corrector", DARK_STEEL, "case", "steel",
                "polished")
        corrector.meta["adjuster"] = "date"
        parts.append(corrector)
        rim = M.tube(0.45, 0.62, -0.05, 0.10, segments=_seg(20, quality))
        rim.verts = radial_place(rim.verts, 150.0, offset)
        _styled(rim, "date_corrector_rim", color, "case", case_material,
                "polished")
        rim.meta["adjuster"] = "date"
        parts.append(rim)

    if "chronograph" in complications:
        # 2 and 4 o'clock sit +/-30 degrees from the 3 o'clock crown.  Rotate
        # the whole pusher around Z so its axis stays radial to the case;
        # simply offsetting the copy in Y clusters all three controls around
        # 3 o'clock and they read as one knob in the render.
        for degrees in (-30.0, 30.0):
            offset = (float(radius_at(degrees)) if radius_at else d / 2)
            pusher = M.tube(0.55, 1.05, 0, 2.2, segments=_seg(24, quality))
            pusher.verts = radial_place(pusher.verts, degrees, offset + 0.4)
            _styled(pusher, "pusher", color, "case", case_material, "polished")
            parts.append(pusher)
            collar = M.tube(1.08, 1.38, 0, 0.45, segments=_seg(20, quality))
            collar.verts = radial_place(collar.verts, degrees, offset + 0.25)
            _styled(collar, "pusher_collar", DARK_STEEL, "case", "steel",
                    "polished")
            parts.append(collar)
    return parts


def _caseback(spec, d, stack, color, case_material, finish, quality,
              segments=None):
    parts: list[M.Mesh] = []
    back_r = d / 2 - 0.35
    seg = int(segments or _seg(96, quality))
    kind = str(spec.get("case.caseback") or "screw-down")
    if kind == "screw-down exhibition":
        ring = M.revolve([
            (back_r - 2.1, 0.0), (back_r, 0.0), (back_r, 0.95),
            (back_r - 0.20, 1.25), (back_r - 2.1, 1.25),
        ], segments=seg, closed=True)
        _styled(ring, "caseback", color, "case", case_material, finish)
        # Keep the exhibition glass below the movement shoulder (z_caseback_top=1.2).
        glass = M.chamfered_disc(back_r - 2.25, 0.45, 1.05, 0.10,
                                 segments=seg)
        _styled(glass, "caseback_glass", "#9fc4d8", "crystal",
                _crystal_material(spec), "polished")
        parts += [ring, glass]
        # A visible movement ring under the exhibition glass.
        inner = M.tube(back_r - 4.1, back_r - 2.4, 1.25, 1.55, segments=seg)
        _styled(inner, "caseback_ring", "#7d858d", "case", "steel", "brushed")
        parts.append(inner)
    else:
        if kind == "snap":
            profile = [(0.0, 0.0), (back_r - 1.0, 0.0), (back_r, 0.35),
                       (back_r, 1.0), (back_r - 0.55, 1.3), (0.0, 1.3)]
        else:
            profile = [(0.0, 0.0), (back_r - 0.8, 0.0), (back_r, 0.45),
                       (back_r, 1.0), (back_r - 0.3, 1.2), (0.0, 1.2)]
        back = M.revolve(profile, segments=seg, closed=True)
        _styled(back, "caseback", color, "case", case_material, finish,
                materials.finish(finish).get("texture"))
        parts.append(back)
        engrave = M.arc_ring(back_r - 3.2, back_r - 2.6, 0.03, 0.10,
                             segments=_seg(64, quality))
        _styled(engrave, "caseback_engraving", "#7d858d", "case", "steel",
                "polished")
        parts.append(engrave)
        if kind == "screw-down":
            for i in range(8):
                a = 360.0 * i / 8
                notch = M.box(-0.22, back_r - 0.55, 0.95, 0.22, back_r + 0.02, 1.26)
                notch.rotated_z(a)
                _styled(notch, "caseback_notch", "#7d858d", "case", "steel",
                        "polished")
                parts.append(notch)
    return parts


def _spherical_cap_profile(radius: float, rim_z: float, apex_z: float,
                           steps: int) -> list[tuple[float, float]]:
    """(r, z) points along a spherical cap from the apex to the rim."""
    height = float(apex_z) - float(rim_z)
    if height <= 1e-6 or radius <= 1e-6:
        return [(0.0, apex_z), (radius, rim_z)]
    sphere_r = (radius * radius + height * height) / (2.0 * height)
    center_z = float(apex_z) - sphere_r
    max_angle = math.asin(min(1.0, radius / sphere_r))
    pts: list[tuple[float, float]] = []
    for index in range(steps + 1):
        angle = max_angle * index / max(1, steps)
        pts.append((sphere_r * math.sin(angle),
                    center_z + sphere_r * math.cos(angle)))
    return pts


def _crystal_and_gasket(spec, crystal_r, crystal_bottom, crystal_h, t, quality,
                        outline=None, stack=None):
    seg = _seg(96, quality)
    material = _crystal_material(spec)
    domed = spec.get("case.crystal_type") == "domed"
    rise = (float(spec.get("case.crystal_dome_height_mm") or crystal_h)
            if domed else 0.0)
    stack = stack or {}
    tall_dome = (domed and not outline
                 and stack.get("z_crystal_outer_rim") is not None
                 and stack.get("z_crystal_inner_rim") is not None
                 and stack.get("z_crystal_bottom") is not None
                 and float(stack["z_crystal_bottom"]) > float(stack["z_crystal_inner_rim"]) + 0.5)
    if tall_dome:
        # A real meniscus dome shell: spherical outer cap rising from the
        # bezel rim to the case-top apex and a steeper inner cap whose apex is
        # the underside clearance surface.  The two caps meet at a thin
        # polished edge, so the crystal is a closed solid with visible depth.
        outer_rim = float(stack["z_crystal_outer_rim"])
        inner_rim = float(stack["z_crystal_inner_rim"])
        inner_apex = float(stack["z_crystal_bottom"])
        outer_apex = float(stack.get("z_crystal_top", t))
        steps = max(8, _seg(20, quality))
        outer = _spherical_cap_profile(crystal_r, outer_rim, outer_apex, steps)
        inner = _spherical_cap_profile(crystal_r, inner_rim, inner_apex, steps)
        # Closed profile: outer surface apex->rim, short edge, inner rim->apex.
        profile = outer + list(reversed(inner))
        profile = [(0.0 if abs(r) < 1e-9 else r, z) for r, z in profile]
        crystal = M.revolve(profile, segments=seg, closed=True)
        crystal.meta.update({
            "dome_shell": "meniscus_spherical_caps",
            "outer_apex_z_mm": round(outer_apex, 3),
            "outer_rim_z_mm": round(outer_rim, 3),
            "inner_rim_z_mm": round(inner_rim, 3),
            "inner_apex_z_mm": round(inner_apex, 3),
            "dome_height_mm": round(outer_apex - outer_rim, 3),
            "inferred_presentation": True,
        })
        gasket = M.tube(crystal_r - 0.05, crystal_r + 0.18,
                        inner_rim - 0.40, inner_rim - 0.03,
                        segments=_seg(64, quality))
    elif outline:
        crystal = _outline_crystal(outline, crystal_r, crystal_bottom,
                                   crystal_h, rise, quality)
        count = max(48, len(outline))
        shell = shapes.resample(outline, count)
        sections = [
            (_outline_scaled(shell, crystal_r + 0.18, count),
             _outline_scaled(shell, max(1.0, crystal_r - 0.05), count),
             crystal_bottom - 0.05),
            (_outline_scaled(shell, crystal_r + 0.18, count),
             _outline_scaled(shell, max(1.0, crystal_r - 0.05), count),
             crystal_bottom + 0.18),
        ]
        gasket = M.annular_loft(sections, "crystal_gasket")
    else:
        if domed:
            total = max(0.2, crystal_h)
            # The dome rise is the curved cap; a short cylindrical land keeps
            # the total thickness equal to the spec value even when shallow.
            edge = max(0.05, min(total * 0.9, total - rise))
            crystal = M.lens(crystal_r, crystal_bottom, total, edge=edge,
                             segments=seg, steps=_seg(8, quality))
        else:
            crystal = M.chamfered_disc(crystal_r, crystal_bottom,
                                       crystal_bottom + crystal_h, 0.10,
                                       segments=seg)
        gasket = M.tube(crystal_r - 0.05, crystal_r + 0.18,
                        crystal_bottom - 0.05, crystal_bottom + 0.18,
                        segments=_seg(64, quality))
    _styled(crystal, "crystal", "#b9dcea" if material == "crystal" else "#c7e2ea",
            "crystal", material, "polished", "none")
    _styled(gasket, "crystal_gasket", "#1c1f22", "gasket", "rubber", "matte")
    return [crystal, gasket]


def rotate_y(verts, degrees=90):
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return [(x * c + z * s, y, -x * s + z * c) for x, y, z in verts]


# ---------------------------------------------------------------------------
# Movement
# ---------------------------------------------------------------------------
def movement_parts(spec: Spec, stack: dict, quality: str = "high") -> list[M.Mesh]:
    if spec.get("movement.kind") != "mechanical":
        return _quartz_parts(spec, stack, quality)
    train = spec.get("derived.train") or {}
    barrel = spec.get("derived.barrel") or {}
    layout = {n["name"]: n for n in train.get("layout", [])}
    stages = train.get("stages", [])

    # Relative speeds follow the solved tooth-count ratios and mesh direction,
    # but the displayed rate is compressed logarithmically so the fast escape
    # wheel stays legible.  It is explicitly presentation-only, not timekeeping.
    node_speeds = {"barrel": 1.0}
    for stage in stages:
        node_speeds[stage["driven"]] = (
            -node_speeds.get(stage["driver"], 1.0) * float(stage["ratio"]))

    def presentation_rate(node: str) -> float:
        speed = float(node_speeds.get(node, 1.0))
        magnitude = min(48.0, 2.2 * math.sqrt(abs(speed)))
        return math.copysign(magnitude, speed) if speed else 0.0

    # A real movement is read from the display back, not the dial side: the
    # mainplate is the dial-side foundation, the wheel train and the bridges
    # sit below it on the caseback side, and the balance cock/rotor are the
    # outermost layers.  Building it the other way round leaves the exhibition
    # caseback showing a blank plate with no visible gear train.
    z_caseback_top = float(stack.get("z_caseback_top", 1.2))
    z_movement_top = float(stack.get("z_movement_top", z_caseback_top + 4.6))
    plate_top = z_movement_top
    plate_thickness = min(1.2, max(0.70,
                                   (z_movement_top - z_caseback_top) * 0.34))
    plate_bottom = plate_top - plate_thickness
    wheel_clearance = 0.06
    wheel_h = 0.22
    z_wheel = plate_bottom - wheel_clearance - wheel_h
    wheel_top = z_wheel + wheel_h
    bridge_thickness = min(0.32, max(0.22, (z_wheel - z_caseback_top) * 0.16))
    bridge_top = z_wheel - 0.08
    bridge_z = bridge_top - bridge_thickness
    balance_wire = 0.42
    balance_z = bridge_z - 0.10 - balance_wire
    balance_bottom = balance_z - balance_wire
    cock_thickness = 0.34
    cock_top = balance_bottom - 0.06
    cock_z = max(z_caseback_top + 0.05, cock_top - cock_thickness)
    rotor_z = max(z_caseback_top + 0.05, cock_z - 0.32)
    width = float(spec.get("movement.width_mm"))
    radius = width / 2 - 0.3
    seg72 = _seg(72, quality)
    parts: list[M.Mesh] = []

    # The plate is real steel stock with drilled jewel/arbor openings.  Each
    # opening is a mesh hole, not a painted dot, and each wheel gets a bearing
    # seat plus an arbor passing through that opening.
    support_nodes = {
        name: {"x": float(node.get("x", 0)), "y": float(node.get("y", 0))}
        for name, node in layout.items()
    }
    b = support_nodes.get("barrel", {"x": 0, "y": 0})
    bd = float(barrel.get("inner_diameter_mm", 9.0))
    support_nodes.setdefault("balance", {
        "x": b["x"] - 3.4, "y": b["y"] + 3.2,
    })
    if "balance" not in layout:
        esc = layout.get("escape", {"x": 0, "y": 0})
        support_nodes["balance"] = {
            "x": float(esc.get("x", 0)) - 3.4,
            "y": float(esc.get("y", 0)) + 3.2,
        }
    support_nodes["crown_wheel"] = {
        "x": b["x"] + bd / 2 + 1.6, "y": b["y"] + 0.6,
    }
    support_nodes["click"] = {
        "x": b["x"] - bd / 2 - 1.1, "y": b["y"] - 0.9,
    }
    bore_radius = 0.70
    holes = [(pos["x"], pos["y"], bore_radius) for pos in support_nodes.values()]
    plate = M.perforated_disc(radius, holes, plate_bottom, plate_top,
                              segments=seg72, hole_segments=_seg(20, quality),
                              name="mainplate")
    plate_color = "#171b21" if _is_vantara(spec) else "#8f959c"
    _styled(plate, "mainplate", plate_color, "movement", "steel",
            "bead-blasted")
    plate.meta.update({
        "structure": "perforated_mainplate",
        "mount_interface": "movement_seat",
        "support_nodes": sorted(support_nodes),
        "bore_radius_mm": bore_radius,
    })
    parts.append(plate)

    rim = M.tube(radius - 0.55, radius, plate_bottom, plate_top + 0.12,
                 segments=seg72)
    # A polished steel rim frames the darker bead-blasted plate, so the
    # caseback view reads as a movement with depth rather than one flat disc.
    _styled(rim, "mainplate_rim", "#b9c0c7", "movement", "steel", "satin")
    rim.meta["mount_interface"] = "movement_seat"
    parts.append(rim)

    # Recesses locate the barrel and the train on the caseback-facing side of
    # the plate, which is the side the exhibition back exposes.
    for name, pos, recess_r in (
        ("barrel", b, max(1.6, bd / 2 + 0.25)),
        ("centre", support_nodes.get("centre", {"x": 0, "y": 0}), 2.3),
        ("escape", support_nodes.get("escape", {"x": 0, "y": 0}), 1.7),
    ):
        recess = M.tube(recess_r - 0.25, recess_r, plate_bottom - 0.10,
                        plate_bottom, segments=_seg(36, quality))
        _styled(recess.translated(pos["x"], pos["y"], 0),
                f"{name}_recess", "#8f7747", "movement", "brass", "bead-blasted")
        parts.append(recess)

    # Every support node has a bearing seat through the plate, a steel arbor
    # that reaches down to its bridge, a jewel on the exposed plate face and a
    # pivot at the bridge.  Frames tie those seats back to the mainplate.
    for name, pos in sorted(support_nodes.items()):
        seat = M.tube(bore_radius, bore_radius + 0.42, plate_bottom - 0.06,
                      plate_top + 0.10, segments=_seg(24, quality))
        _styled(seat.translated(pos["x"], pos["y"], 0), f"bearing_seat_{name}",
                "#a8aeb5", "movement", "steel", "polished")
        seat.meta["supports"] = name
        parts.append(seat)
        arbor = M.disc(0.32, bridge_z - 0.05, plate_top + 0.04,
                       segments=_seg(16, quality))
        _styled(arbor.translated(pos["x"], pos["y"], 0), f"arbor_{name}",
                DARK_STEEL, "movement", "steel", "polished")
        arbor.meta["supports"] = name
        parts.append(arbor)
        jewel = M.disc(0.62, plate_bottom - 0.12, plate_bottom + 0.02,
                       segments=_seg(20, quality))
        _styled(jewel.translated(pos["x"], pos["y"], 0), f"jewel_{name}",
                JEWEL, "movement", "jewel", "polished")
        jewel.meta["supports"] = name
        parts.append(jewel)
        pivot = M.disc(0.20, bridge_z - 0.06, bridge_top + 0.08,
                       segments=_seg(12, quality))
        _styled(pivot.translated(pos["x"], pos["y"], 0), f"pivot_{name}",
                "#e4e8ec", "movement", "steel", "polished")
        pivot.meta["supports"] = name
        parts.append(pivot)
        post = M.disc(0.48, bridge_top, plate_bottom,
                      segments=_seg(16, quality))
        _styled(post.translated(pos["x"], pos["y"], 0), f"support_frame_{name}",
                "#b7bec6", "movement", "steel", "brushed")
        post.meta["supports"] = name
        parts.append(post)

    drum = M.tube(bd / 2 - 0.15, bd / 2, bridge_top, plate_bottom,
                  segments=_seg(48, quality))
    _styled(drum.translated(b["x"], b["y"], 0), "barrel",
            "#cdb47a", "movement", "brass", "bead-blasted")
    parts.append(drum)
    barrel_teeth = (stages or [{"wheel_teeth": 84}])[0]["wheel_teeth"]
    barrel_pos = support_nodes.get("barrel", {})
    centre_pos = support_nodes.get("centre", {"x": 0.0, "y": 0.0})
    if stages:
        st0 = stages[0]
        theta = math.atan2(centre_pos.get("y", 0.0) - barrel_pos.get("y", 0.0),
                           centre_pos.get("x", 0.0) - barrel_pos.get("x", 0.0))
        wheel_rot, pinion_rot = gears.mesh_rotation(
            st0["wheel_teeth"], st0["pinion_teeth"], theta)
        parts.append(_gear_mount(
            _gear_mesh("barrel_wheel", st0["module_mm"], st0["wheel_teeth"],
                       z_wheel, barrel_pos, BRASS, 5,
                       phase_deg=math.degrees(wheel_rot)),
            "barrel", barrel_pos, motion_rate_deg_s=presentation_rate("barrel")))
        parts.append(_gear_mount(
            _gear_mesh("centre_pinion", st0["module_mm"], st0["pinion_teeth"],
                       z_wheel, centre_pos, DARK_STEEL, 5,
                       phase_deg=math.degrees(pinion_rot)),
            "centre", centre_pos, motion_rate_deg_s=presentation_rate("centre")))
    else:
        parts.append(_gear_mount(
            _gear_mesh("barrel_wheel", 0.12, barrel_teeth,
                       z_wheel, barrel_pos, BRASS, 5),
            "barrel", barrel_pos, motion_rate_deg_s=presentation_rate("barrel")))
    lid = M.disc(bd / 2 - 0.2, wheel_top, plate_bottom,
                 segments=_seg(40, quality))
    _styled(lid.translated(b["x"], b["y"], 0), "barrel_lid",
            "#e0c98d", "movement", "brass", "polished")
    parts.append(lid)

    gear_nodes: dict[str, dict] = {
        "barrel_wheel": barrel_pos,
        "centre_pinion": centre_pos,
    }
    if stages:
        for idx, st in enumerate(stages):
            if st["driver"] == "barrel":
                continue
            pos = support_nodes.get(st["driver"]) or support_nodes.get(st["driven"]) or {"x": 0, "y": 0}
            pinion_pos = support_nodes.get(st["driven"], pos)
            theta = math.atan2(pinion_pos.get("y", 0.0) - pos.get("y", 0.0),
                               pinion_pos.get("x", 0.0) - pos.get("x", 0.0))
            wheel_rot, pinion_rot = gears.mesh_rotation(
                st["wheel_teeth"], st["pinion_teeth"], theta)
            wheel = _gear_mesh(f"{st['driver']}_wheel", st["module_mm"],
                               st["wheel_teeth"],
                               z_wheel, pos, BRASS, idx,
                               phase_deg=math.degrees(wheel_rot))
            parts.append(_gear_mount(
                wheel, st["driver"], pos,
                motion_rate_deg_s=presentation_rate(st["driver"])))
            gear_nodes[f"{st['driver']}_wheel"] = pos
            pinion = _gear_mesh(f"{st['driven']}_pinion", st["module_mm"],
                                st["pinion_teeth"],
                                z_wheel,
                                pinion_pos, DARK_STEEL, idx,
                                phase_deg=math.degrees(pinion_rot))
            parts.append(_gear_mount(
                pinion, st["driven"], pinion_pos,
                motion_rate_deg_s=presentation_rate(st["driven"])))
            gear_nodes[f"{st['driven']}_pinion"] = pinion_pos

    esc = support_nodes.get("escape", {"x": 0, "y": 0})
    esc_teeth = int(train.get("escape_wheel_teeth", 15))
    escape_wheel = _gear_mesh(
        "escape_wheel", stages[-1]["module_mm"] if stages else 0.12,
        esc_teeth, z_wheel, esc, "#d9c68c")
    parts.append(_gear_mount(escape_wheel, "escape", esc,
                             motion_rate_deg_s=presentation_rate("escape")))
    gear_nodes["escape_wheel"] = esc

    fork = M.rounded_slab(1.4, 4.2, 0.20, 0.7, segments=_seg(6, quality),
                          name="pallet_fork")
    fork.rotated_z(35).translated(esc["x"] + 1.6, esc["y"] + 1.2, z_wheel + 0.01)
    _styled(fork, "pallet_fork", DARK_STEEL, "movement", "steel", "polished")
    _set_motion(fork, axis=(0, 0, 1), kind="oscillate", amplitude_deg=8,
                frequency_hz=2.5)
    parts.append(fork)
    pallet = M.rounded_slab(1.0, 1.8, 0.18, 0.3, segments=_seg(4, quality),
                            name="pallet_stones")
    pallet.rotated_z(-15).translated(esc["x"] + 2.6, esc["y"] + 2.1,
                                     z_wheel + 0.02)
    _styled(pallet, "pallet_stones", JEWEL, "movement", "jewel", "polished")
    parts.append(pallet)

    bal_x, bal_y = support_nodes["balance"]["x"], support_nodes["balance"]["y"]
    bal = M.torus(3.0, 0.42, z=balance_z, segments=_seg(64, quality),
                  wire_segments=_seg(8, quality))
    _styled(bal.translated(bal_x, bal_y, 0), "balance_wheel", GOLD,
            "movement", "brass", "polished")
    balance_center = (bal_x, bal_y, balance_z)
    _set_motion(bal, axis=(0, 0, 1), kind="oscillate", amplitude_deg=150,
                frequency_hz=2.5, center=balance_center)
    parts.append(bal)
    for spoke in range(3):
        spoke_mesh = M.box(-3.0, -0.18, -0.18, 3.0, 0.18, 0.18)
        spoke_mesh.rotated_z(spoke * 60).translated(bal_x, bal_y, balance_z)
        _styled(spoke_mesh, "balance_spoke", GOLD, "movement", "brass", "polished")
        _set_motion(spoke_mesh, axis=(0, 0, 1), kind="oscillate",
                    amplitude_deg=150, frequency_hz=2.5, center=balance_center)
        parts.append(spoke_mesh)
    spring = _hairspring(bal_x, bal_y, balance_z + 0.18, quality)
    _set_motion(spring, axis=(0, 0, 1), kind="oscillate", amplitude_deg=150,
                frequency_hz=2.5, center=balance_center)
    parts.append(spring)
    cock = M.rounded_slab(2.4, 6.4, cock_thickness, 1.0, segments=_seg(6, quality),
                          name="balance_cock")
    cock.rotated_z(-30).translated(bal_x - 0.7, bal_y + 1.9, cock_z)
    _styled(cock, "balance_cock", "#cfd5dc", "movement", "steel", "brushed")
    cock.meta["supported_node"] = "balance"
    parts.append(cock)

    for name, r, dx, dy, node in (
            ("ratchet_wheel", bd / 2 - 0.4, 0.0, 0.0, "barrel"),
            ("crown_wheel", 2.1, bd / 2 + 1.6, 0.6, "crown_wheel"),
            ("click", 0.9, -bd / 2 - 1.1, -0.9, "click")):
        pos = {"x": b["x"] + dx, "y": b["y"] + dy}
        part = _gear_mesh(name, 0.14, max(12, int(r * 12)), bridge_z - 0.26,
                          pos, DARK_STEEL)
        rate = presentation_rate(node)
        if name == "crown_wheel":
            rate *= 0.5
        parts.append(_gear_mount(part, node, pos, motion_rate_deg_s=rate))
        gear_nodes[name] = pos

    # Bridges are narrow arms between real bearing hubs.  They leave the gear
    # faces visible while tying each pivot to the plate through support posts.
    bridge_segments = (
        ("train_bridge", "centre", "escape"),
        ("barrel_bridge", "barrel", "centre"),
        ("balance_bridge", "escape", "balance"),
    )
    for name, start, end in bridge_segments:
        arm = _bridge_arm(name, support_nodes[start], support_nodes[end],
                          bridge_z, bridge_top, 1.65)
        _styled(arm, name, "#c2c9d0", "movement", "steel", "brushed")
        arm.meta["spans"] = [start, end]
        parts.append(arm)
        for node in (start, end):
            hub = M.disc(0.82, bridge_z, bridge_top + 0.04,
                         segments=_seg(20, quality))
            pos = support_nodes[node]
            _styled(hub.translated(pos["x"], pos["y"], 0),
                    f"{name}_hub_{node}", "#cfd5dc", "movement", "steel",
                    "polished")
            parts.append(hub)

    # Automatic winding rotor: a real annular sector on the caseback side,
    # below the cock so the whole train stays visible through the display back.
    if spec.get("movement.winding") == "automatic":
        rotor = M.arc_ring(max(2.6, radius * 0.22), radius * 0.92,
                           rotor_z, rotor_z + 0.20,
                           start_deg=-35, end_deg=215,
                           segments=_seg(48, quality))
        _styled(rotor, "rotor", "#b7a05e", "movement", "brass", "satin")
        parts.append(rotor)
        hub = M.tube(0.9, 2.4, rotor_z - 0.02, rotor_z + 0.26,
                     segments=_seg(28, quality))
        _styled(hub, "rotor_hub", "#cfd5dc", "movement", "steel", "polished")
        parts.append(hub)

    # Caseback-facing plate hardware: real screw heads and ruby jewels set
    # around the exposed perimeter.  Without them a large perforated plate
    # reads as a blank disc; these give the movement visual scale and make the
    # plate legible as a machined component rather than a flat lid.
    screw_radius = radius * 0.80
    for index in range(6):
        angle = math.radians(30 + index * 60)
        sx = screw_radius * math.cos(angle)
        sy = screw_radius * math.sin(angle)
        head = M.disc(0.62, plate_bottom - 0.14, plate_bottom - 0.02,
                      segments=_seg(20, quality))
        _styled(head.translated(sx, sy, 0), f"movement_screw_{index + 1}",
                "#d8dde2", "movement", "steel", "polished")
        head.meta["detail"] = "caseback_plate_screw"
        parts.append(head)
        slot = M.box(-0.46, -0.06, plate_bottom - 0.02,
                     0.46, 0.06, plate_bottom + 0.005)
        slot.rotated_z(index * 27.0).translated(sx, sy, 0)
        _styled(slot, f"movement_screw_slot_{index + 1}", "#5a6068",
                "movement", "steel", "polished")
        slot.meta["detail"] = "caseback_plate_screw"
        parts.append(slot)
    for index, angle_deg in enumerate((150, 210, 330)):
        angle = math.radians(angle_deg)
        jr = radius * 0.55
        jewel = M.disc(0.48, plate_bottom - 0.10, plate_bottom - 0.01,
                       segments=_seg(18, quality))
        _styled(jewel.translated(jr * math.cos(angle), jr * math.sin(angle), 0),
                f"plate_jewel_{index + 1}", JEWEL, "movement", "jewel",
                "polished")
        jewel.meta["detail"] = "caseback_plate_jewel"
        parts.append(jewel)
    return parts


def _gear_mesh(name: str, module: float, teeth: int, z: float, pos: dict,
               color: str, seed: int = 0,
               phase_deg: float | None = None) -> M.Mesh:
    teeth = max(6, min(200, int(round(teeth))))
    prof = gears.gear_profile(teeth, max(0.05, module), points=3 if teeth > 40 else 4)
    m = M.extrude(prof["points"], z, z + 0.22, name)
    m.rotated_z(seed * 13.7 if phase_deg is None else phase_deg)
    m.translated(pos.get("x", 0.0), pos.get("y", 0.0), 0)
    _styled(m, name, color, "movement", "brass", "satin")
    m.meta.update({"teeth": teeth, "module_mm": module,
                   "pitch_diameter_mm": round(prof["r_pitch"] * 2, 3),
                   "phase_deg": round(seed * 13.7 if phase_deg is None else phase_deg, 4),
                   "profile": prof["profile"]})
    return m


def _hairspring(cx: float, cy: float, z: float, quality: str = "high") -> M.Mesh:
    """Flat Archimedean spiral extruded into a thin ribbon."""
    turns = 9
    pts = []
    steps = _seg(220, quality)
    for i in range(steps + 1):
        t = i / steps
        a = t * turns * 2 * math.pi
        r = 0.55 + t * 2.15
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    m = M.sweep_ribbon(pts, 0.05, z, z + 0.06, "hairspring")
    _styled(m, "hairspring", "#9fb4c8", "movement", "spring", "polished")
    return m


def _quartz_parts(spec: Spec, stack: dict, quality: str = "high") -> list[M.Mesh]:
    width = float(spec.get("movement.width_mm"))
    height = float(spec.get("movement.height_mm"))
    parts = []
    module = M.extrude(_circle_poly(width / 2 - 0.4, _seg(40, quality)),
                       1.2, 1.2 + height * 0.75, "quartz_module")
    _styled(module, "quartz_module", "#2f7a52", "movement", "pcb", "matte")
    parts.append(module)
    battery = M.disc(width * 0.22, 1.2 + height * 0.75, 1.2 + height,
                     segments=_seg(40, quality))
    _styled(battery, "battery", "#d8dde2", "movement", "steel", "brushed")
    battery.translated(-width * 0.18, 0, 0)
    parts.append(battery)
    coil = M.torus(1.1, 0.35, z=1.2 + height * 0.8, segments=_seg(24, quality),
                   wire_segments=_seg(6, quality))
    _styled(coil, "stepper_coil", "#b7793f", "movement", "copper", "polished")
    coil.translated(width * 0.2, -width * 0.18, 0)
    parts.append(coil)
    return parts


def _circle_poly(r: float, segments: int) -> list[tuple[float, float]]:
    return [(r * math.cos(2 * math.pi * i / segments),
             r * math.sin(2 * math.pi * i / segments)) for i in range(segments)]


def rotate_3d(verts, axis: str, degrees: float):
    """Rotate vertices about a principal axis without a CAD dependency."""
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    if axis == "x":
        return [(x, y * c - z * s, y * s + z * c) for x, y, z in verts]
    if axis == "y":
        return [(x * c + z * s, y, -x * s + z * c) for x, y, z in verts]
    if axis == "z":
        return [(x * c - y * s, x * s + y * c, z) for x, y, z in verts]
    raise ValueError(f"unsupported rotation axis {axis!r}")


# ---------------------------------------------------------------------------
# Complications
# ---------------------------------------------------------------------------
def _vantara_complications(spec: Spec, stack: dict, quality: str,
                           ids: list[str]) -> list[M.Mesh]:
    """Enclosed, mounted tourbillon and music-box volumes under the dial aperture.

    The Vantara's dial stage sits on a lowered deck with a deep domed crystal,
    leaving a compact 4.5 mm enclosed cavity between the movement top and the
    dial plane.  The kinematic modules are sized to that real cavity instead of
    being projected into the crystal.  The 6 o'clock aperture is dominated by
    the spherical rose-gold triple-axis tourbillon: a toothed base ring, a
    basket of curved cage arches and crown ring, a tilted second-axis hoop, an
    inclined inner hoop, a proper spoked balance wheel with hairspring, silver
    going wheels, a pallet fork and purple jewel chatons.  The enclosed
    music-box drums are kept compact near the aperture edge so they read as
    background mechanisms rather than competing with the cage.
    """
    layout = _vantara_layout(spec)
    wx, wy, wr = layout["window"]
    tx, ty = layout["tourbillon"]
    drums = [tuple(map(float, item)) for item in layout["music_boxes"]]
    tilt = float(layout["music_tilt_deg"])
    actual_floor = float(stack.get("z_movement_top", 5.8)) + 0.10
    actual_ceiling = min(
        float(stack.get("z_dial_bottom", 10.35)) - 0.15,
        float(stack.get("z_crystal_bottom", 18.8)) - CRYSTAL_CLEARANCE_MM)
    # The hardcoded cage/drum elevations below are authored for the published
    # 20 mm Vantara tall-dome stack (movement top 5.8, dial bottom 10.35,
    # giving a 4.30 mm enclosed cavity).  Build them there, then affinely fit
    # the whole stack into the actual solved cavity at the end so a thinner
    # case or a reviewed reconstruction plan never overflows the enclosure.
    floor = 5.90
    ceiling = 10.20
    cavity_h = max(1.0, ceiling - floor)
    parts: list[M.Mesh] = []
    qlow = _quality_name(quality) == "low"
    from watchcad.vantara import common as _vc

    enclosure = M.tube(wr - 0.45, wr, floor, floor + 0.26,
                       segments=_seg(80, quality))
    _styled(enclosure.translated(wx, wy, 0), "complication_enclosure_frame",
            "#232830" if _is_vantara(spec) else "#aeb6bf",
            "complication", "steel", "brushed")
    enclosure.meta.update({"enclosure": "under_dial_aperture",
                           "mounts": ["tourbillon", "music_box_1", "music_box_2"],
                           "aperture_mm": [round(wx, 3), round(wy, 3), round(wr, 3)]})
    parts.append(enclosure)
    if _is_vantara(spec):
        # Dark cavity floor behind the tourbillon and drums so the aperture
        # reads as a deep black openworked movement instead of the grey plate.
        well = M.disc(max(1.0, wr - 0.42), floor + 0.28, floor + 0.42,
                      segments=_seg(64, quality))
        _styled(well.translated(wx, wy, 0), "aperture_well", "#05070a",
                "complication", "dial", "matte")
        well.meta["enclosure"] = "under_dial_aperture"
        well.meta["role_group"] = "complication"
        parts.append(well)

    if "triple-axis-tourbillon" in ids:
        rose = "#c58a6b"
        rose_light = "#e0b198"
        rose_dark = "#8f5a42"
        rose_deep = "#5b3524"
        outer_z0, outer_z1 = floor + 0.46, floor + 0.86

        # ---- Toothed outer base ring (symmetric: bounds centre stays on
        # the declared 6 o'clock tourbillon anchor).
        outer_shells: list[M.Mesh] = [
            M.tube(4.12, 4.92, outer_z0, outer_z1,
                   segments=_seg(64, quality)),
            M.tube(3.74, 4.12, outer_z0 + 0.04, outer_z1 - 0.08,
                   segments=_seg(64, quality)),
        ]
        teeth = 40 if qlow else 52
        for index in range(teeth):
            angle = 360.0 * index / teeth
            tooth = M.box(4.86, -0.13, outer_z0 + 0.05,
                          5.16, 0.13, outer_z1 - 0.05)
            tooth.rotated_z(angle)
            outer_shells.append(tooth)
        outer = M.ensure_outward(M.merge(outer_shells, "tourbillon_outer_carrier"))
        outer.translated(tx, ty, 0)
        _styled(outer, "tourbillon_outer_carrier", rose, "complication",
                "rose_gold", "polished")
        outer.meta.update({
            "rotation_axis": [0, 0, 1], "support_part": "tourbillon_carrier_post",
            "enclosure": "under_dial_aperture",
            "centre_xy_mm": [round(tx, 3), round(ty, 3)],
        })
        _set_motion(outer, axis=(0, 0, 1), rate_deg_s=4.0,
                    note="inferred tourbillon presentation motion")
        parts.append(outer)

        # Small pavé stones set into the top of the outer base ring.
        stone_count = 32 if qlow else 48
        stones = []
        for index in range(stone_count):
            angle = 2 * math.pi * index / stone_count
            stone = M.disc(0.105, outer_z1 - 0.01, outer_z1 + 0.055,
                           segments=_seg(8, quality))
            stone.translated(tx + 4.50 * math.cos(angle),
                             ty + 4.50 * math.sin(angle), 0)
            stones.append(stone)
        pave = M.merge(stones, "tourbillon_pave_stones")
        _styled(pave, "tourbillon_pave_stones", "#f4f8fc", "complication",
                "steel", "polished")
        pave.meta.update({
            "enclosure": "under_dial_aperture",
            "support_part": "tourbillon_outer_carrier",
            "centre_xy_mm": [round(tx, 3), round(ty, 3)],
        })
        _set_motion(pave, axis=(0, 0, 1), rate_deg_s=4.0,
                    note="inferred tourbillon presentation motion")
        parts.append(pave)

        # ---- Spherical rose-gold cage: six curved ribs rising from the
        # base ring over the globe to a crown ring around the balance,
        # plus an equator hoop and a slim intermediate hoop.
        cage_shells: list[M.Mesh] = []
        phimax = 1.13
        rib_count = 6
        rib_segs = 8 if qlow else 12
        rib_steps = 10 if qlow else 14
        for k_rib in range(rib_count):
            a_deg = 30.0 + k_rib * (360.0 / rib_count)
            a = math.radians(a_deg)
            pts = []
            for step in range(rib_steps + 1):
                t = step / rib_steps
                if t < 0.45:
                    rad = 3.55 + (4.45 - 3.55) * math.sin(
                        (math.pi / 2.0) * t / 0.45)
                else:
                    rad = 1.94 + (4.45 - 1.94) * math.cos(
                        (math.pi / 2.0) * (t - 0.45) / 0.55)
                z = outer_z1 + 0.06 + (9.84 - outer_z1 - 0.06) * t
                pts.append((rad * math.cos(a), rad * math.sin(a), z))
            hw = [0.16 - 0.045 * (i / rib_steps) for i in range(rib_steps + 1)]
            hd = [0.125 - 0.030 * (i / rib_steps) for i in range(rib_steps + 1)]
            cage_shells.append(_vc.sweep3d(pts, hw, hd, segs=rib_segs,
                                         up_hint=(0.0, 0.0, 1.0)))
        # A second set of slender mid-span arches offset by 30 degrees gives
        # the interlocked spheroid look of the reference cage.
        for k_rib in range(rib_count):
            a_deg = 60.0 + k_rib * (360.0 / rib_count)
            a = math.radians(a_deg)
            pts = []
            for step in range(7):
                t = 0.14 + 0.70 * step / 6.0
                if t < 0.45:
                    rad = 3.50 + (4.32 - 3.50) * math.sin(
                        (math.pi / 2.0) * t / 0.45)
                else:
                    rad = 2.10 + (4.32 - 2.10) * math.cos(
                        (math.pi / 2.0) * (t - 0.45) / 0.55)
                z = outer_z1 + 0.14 + (9.30 - outer_z1 - 0.14) * (
                    (t - 0.12) / 0.82)
                pts.append((rad * math.cos(a), rad * math.sin(a), z))
            cage_shells.append(_vc.sweep3d(
                pts, [0.085] * len(pts), [0.075] * len(pts),
                segs=6 if qlow else 8, up_hint=(0.0, 0.0, 1.0)))
        cage_shells.append(M.torus(
            4.45, 0.155, z=0.0, segments=_seg(48, quality),
            wire_segments=_seg(8, quality)).translated(0.0, 0.0, 8.36))
        cage_shells.append(M.torus(
            3.72, 0.110, z=0.0, segments=_seg(40, quality),
            wire_segments=_seg(8, quality)).translated(0.0, 0.0, 9.34))
        cage_shells.append(M.torus(
            1.94, 0.150, z=0.0, segments=_seg(40, quality),
            wire_segments=_seg(10, quality)).translated(0.0, 0.0, 9.82))
        cage = M.ensure_outward(M.merge(cage_shells, "tourbillon_cage_arches"))
        cage.translated(tx, ty, 0)
        _styled(cage, "tourbillon_cage_arches", rose, "complication",
                "rose_gold", "polished")
        cage.meta.update({
            "enclosure": "under_dial_aperture",
            "support_part": "tourbillon_outer_carrier",
            "centre_xy_mm": [round(tx, 3), round(ty, 3)],
        })
        _set_motion(cage, axis=(0, 0, 1), rate_deg_s=4.0,
                    note="inferred tourbillon cage presentation motion")
        parts.append(cage)

        # ---- Second-axis inclined hoop (62 degrees).
        middle_r = 2.05
        middle = M.torus(middle_r, 0.155, z=0,
                         segments=_seg(44, quality),
                         wire_segments=_seg(8, quality))
        middle.rotated("x", 62)
        _fit_enclosed(middle, stack, floor=floor + 0.22,
                      ceiling=ceiling - 0.12)
        middle.translated(tx, ty, 0)
        _styled(middle, "tourbillon_middle_carrier", "#d9a48a",
                "complication", "rose_gold", "polished")
        middle.meta.update({
            "rotation_axis": [0, round(-math.sin(math.radians(62)), 4),
                              round(math.cos(math.radians(62)), 4)],
            "rotation_deg": 62, "support_part": "tourbillon_carrier_post",
            "centre_xy_mm": [round(tx, 3), round(ty, 3)],
            "enclosure": "under_dial_aperture",
        })
        _set_motion(middle, axis=tuple(middle.meta["rotation_axis"]),
                    rate_deg_s=-7.0,
                    note="inferred second-axis tourbillon presentation motion")
        parts.append(middle)

        # ---- Third-axis inclined inner hoop (38 degrees) with a pair of
        # small axial counterweights so it reads as a complete cage.
        inner = M.torus(1.50, 0.130, z=0, segments=_seg(36, quality),
                        wire_segments=_seg(8, quality))
        inner.rotated("y", 38)
        _fit_enclosed(inner, stack, floor=floor + 1.10,
                      ceiling=ceiling - 0.22)
        inner.translated(tx, ty, 0)
        _styled(inner, "tourbillon_inner_carrier", "#e0c07a",
                "complication", "gold", "polished")
        inner.meta.update({
            "rotation_axis": [round(math.sin(math.radians(38)), 4), 0,
                              round(math.cos(math.radians(38)), 4)],
            "rotation_deg": 38, "support_part": "tourbillon_carrier_post",
            "centre_xy_mm": [round(tx, 3), round(ty, 3)],
            "enclosure": "under_dial_aperture",
        })
        _set_motion(inner, axis=tuple(inner.meta["rotation_axis"]),
                    rate_deg_s=11.0,
                    note="inferred third-axis tourbillon presentation motion")
        parts.append(inner)

        # ---- Spoked balance wheel, hairspring and jewel.
        balance_z = ceiling - 1.08
        balance_shells: list[M.Mesh] = [
            M.tube(1.16, 1.48, balance_z, balance_z + 0.20,
                   segments=_seg(36, quality)),
            M.disc(0.32, balance_z, balance_z + 0.22,
                   segments=_seg(20, quality)),
        ]
        for index in range(4):
            angle = 45.0 + index * 90.0
            spoke = M.box(0.22, -0.105, balance_z + 0.03,
                          1.22, 0.105, balance_z + 0.17)
            spoke.rotated_z(angle)
            balance_shells.append(spoke)
        for index in range(8):
            angle = 22.5 + index * 45.0
            screw = M.box(1.43, -0.075, balance_z - 0.02,
                          1.60, 0.075, balance_z + 0.22)
            screw.rotated_z(angle)
            balance_shells.append(screw)
        balance = M.ensure_outward(M.merge(balance_shells, "tourbillon_balance"))
        balance.translated(tx, ty, 0)
        _styled(balance, "tourbillon_balance", GOLD, "complication",
                "brass", "polished")
        balance.meta.update({"rotation_axis": [0, 0, 1],
                             "support_part": "tourbillon_carrier_post",
                             "enclosure": "under_dial_aperture"})
        _set_motion(balance, axis=(0, 0, 1), kind="oscillate",
                    amplitude_deg=120, frequency_hz=2.0,
                    note="inferred tourbillon balance presentation motion")
        parts.append(balance)

        balance_jewel = M.dome(0.25, balance_z + 0.19, 0.14,
                               segments=_seg(18, quality), steps=5)
        _styled(balance_jewel.translated(tx, ty, 0),
                "tourbillon_balance_jewel", "#b04ab8", "complication",
                "jewel", "polished")
        balance_jewel.meta.update({
            "enclosure": "under_dial_aperture",
            "support_part": "tourbillon_balance",
        })
        _set_motion(balance_jewel, axis=(0, 0, 1), kind="oscillate",
                    amplitude_deg=120, frequency_hz=2.0,
                    note="inferred tourbillon balance presentation motion")
        parts.append(balance_jewel)

        # Flat blued hairspring spiral over the balance wheel.
        spiral_pts: list[tuple[float, float, float]] = []
        turns = 4.5
        n_sp = 40 if qlow else 56
        for i in range(n_sp + 1):
            t = i / n_sp
            ang = t * turns * 2.0 * math.pi
            rad = 0.42 + 0.62 * t
            spiral_pts.append((tx + rad * math.cos(ang),
                               ty + rad * math.sin(ang),
                               balance_z + 0.34))
        hairspring = _vc.tube_along(
            [(px, py) for px, py, _ in spiral_pts],
            balance_z + 0.34, [0.030] * len(spiral_pts),
            [0.024] * len(spiral_pts), segs=5)
        _styled(hairspring, "tourbillon_hairspring", "#41628f",
                "complication", "steel", "polished")
        hairspring.meta.update({
            "enclosure": "under_dial_aperture",
            "support_part": "tourbillon_balance",
        })
        parts.append(hairspring)

        # ---- Silver escape / going wheels, pallet fork and an inner
        # rose-gold bridge spanning the mechanism inside the globe.
        def small_wheel(cx: float, cy: float, radius: float, inner_r: float,
                        hub_r: float, teeth_n: int, thickness: float,
                        z0: float, name: str, color: str,
                        material_key: str) -> M.Mesh:
            shells = [
                M.tube(inner_r, radius, z0, z0 + thickness,
                       segments=_seg(26, quality)),
                M.disc(hub_r, z0, z0 + thickness,
                       segments=_seg(14, quality)),
            ]
            tw = 2.0 * math.pi * radius / teeth_n * 0.50
            td = max(0.07, radius * 0.16)
            for idx in range(teeth_n):
                tooth = M.box(radius - 0.02, -tw / 2.0, z0,
                              radius + td, tw / 2.0, z0 + thickness)
                tooth.rotated_z(360.0 * idx / teeth_n)
                shells.append(tooth)
            sw = max(0.08, radius * 0.10)
            for idx in range(4):
                spoke = M.box(hub_r * 0.7, -sw / 2.0, z0 + thickness * 0.2,
                              inner_r + 0.04, sw / 2.0,
                              z0 + thickness * 0.8)
                spoke.rotated_z(45.0 + idx * 90.0)
                shells.append(spoke)
            wheel = M.ensure_outward(M.merge(shells, name))
            wheel.translated(cx, cy, 0)
            _styled(wheel, name, color, "complication", material_key,
                    "polished")
            wheel.meta.update({"enclosure": "under_dial_aperture",
                               "support_part": "tourbillon_carrier_post"})
            _set_motion(wheel, axis=(0, 0, 1), rate_deg_s=27.0,
                        note="inferred tourbillon wheel presentation motion")
            return wheel

        parts.append(small_wheel(tx + 0.98, ty - 0.62, 0.78, 0.82 - 0.16,
                                 0.24, 20, 0.13, outer_z1 + 1.52,
                                 "tourbillon_escape_wheel", "#d9dee4",
                                 "steel"))
        parts.append(small_wheel(tx - 0.86, ty + 0.74, 0.60, 0.60 - 0.14,
                                 0.18, 16, 0.12, outer_z1 + 1.82,
                                 "tourbillon_third_wheel", "#c8b06a", "gold"))
        pallet = _vc.sweep_curve(
            [(tx + 0.10, ty - 1.32, outer_z1 + 2.02),
             (tx + 0.42, ty - 1.02, outer_z1 + 2.16),
             (tx + 0.80, ty - 0.82, outer_z1 + 2.22),
             (tx + 1.02, ty - 0.58, outer_z1 + 2.12)],
            [0.085, 0.075, 0.060, 0.045],
            [0.070, 0.062, 0.050, 0.040], segs=6, steps=3)
        _styled(pallet, "tourbillon_pallet_fork", "#e3bd72",
                "complication", "gold", "polished")
        pallet.meta.update({"enclosure": "under_dial_aperture",
                            "support_part": "tourbillon_carrier_post"})
        parts.append(pallet)
        bridge = _vc.sweep_curve(
            [(tx - 1.70, ty + 0.42, outer_z1 + 1.64),
             (tx - 0.82, ty + 0.92, outer_z1 + 1.78),
             (tx + 0.04, ty + 0.62, outer_z1 + 1.86),
             (tx + 0.84, ty + 0.14, outer_z1 + 1.80),
             (tx + 1.58, ty - 0.22, outer_z1 + 1.68)],
            [0.14, 0.17, 0.18, 0.16, 0.13],
            [0.085, 0.095, 0.10, 0.09, 0.075], segs=8, steps=3)
        _styled(bridge, "tourbillon_inner_bridge", rose_light,
                "complication", "rose_gold", "polished")
        bridge.meta.update({"enclosure": "under_dial_aperture",
                            "support_part": "tourbillon_carrier_post"})
        parts.append(bridge)

        # ---- Purple jewels in raised rose-gold chatons clamped to the
        # cage ribs (four symmetric stations around the globe).
        jewel_shells: list[M.Mesh] = []
        chaton_shells: list[M.Mesh] = []
        for index in range(4):
            ang = math.radians(45.0 + index * 90.0)
            phi = 0.78
            rad = 4.40 * math.cos(phi)
            zj = outer_z1 + 0.06 + (9.72 - outer_z1 - 0.06) * (
                math.sin(phi) / math.sin(phimax))
            jx = tx + rad * math.cos(ang)
            jy = ty + rad * math.sin(ang)
            chaton = M.tube(0.20, 0.33, zj - 0.02, zj + 0.075,
                            segments=_seg(18, quality))
            chaton.translated(jx, jy, 0)
            chaton_shells.append(chaton)
            jewel = M.dome(0.205, zj + 0.055, 0.17,
                           segments=_seg(16, quality), steps=5)
            jewel.translated(jx, jy, 0)
            jewel_shells.append(jewel)
        chatons = M.ensure_outward(M.merge(chaton_shells, "tourbillon_jewel_chatons"))
        _styled(chatons, "tourbillon_jewel_chatons", rose_light,
                "complication", "rose_gold", "polished")
        chatons.meta.update({"enclosure": "under_dial_aperture",
                             "support_part": "tourbillon_cage_arches"})
        parts.append(chatons)
        jewel_mesh = M.ensure_outward(M.merge(jewel_shells, "tourbillon_jewels"))
        _styled(jewel_mesh, "tourbillon_jewels", "#b04ab8", "complication",
                "jewel", "polished")
        jewel_mesh.meta.update({
            "enclosure": "under_dial_aperture",
            "support_part": "complication_enclosure_frame",
            "centre_xy_mm": [round(tx, 3), round(ty, 3)],
        })
        parts.append(jewel_mesh)

        # ---- Central post and upright shaft.
        post = M.disc(0.48, floor + 0.36, outer_z0 + 0.05,
                      segments=_seg(20, quality))
        _styled(post.translated(tx, ty, 0), "tourbillon_carrier_post",
                "#c2c9d0", "complication", "steel", "brushed")
        post.meta["supports"] = "tourbillon_outer_carrier"
        parts.append(post)
        upright = M.disc(0.215, outer_z1 + 0.02, ceiling - 0.78,
                         segments=_seg(16, quality))
        _styled(upright.translated(tx, ty, 0), "tourbillon_upright_shaft",
                DARK_STEEL, "complication", "steel", "polished")
        upright.meta["supports"] = "tourbillon_balance"
        upright.meta["enclosure"] = "under_dial_aperture"
        _set_motion(upright, axis=(0, 0, 1), rate_deg_s=12.0,
                    note="inferred tourbillon shaft presentation motion")
        parts.append(upright)

    if "music-box" in ids:
        # A compact dark base carries both background cylinders.  Their axes
        # are mirrored about the dial centre and tilted by the published
        # ~20 degrees.  The presentation barrels on the dial stage are the
        # large pavé drums; these enclosed drums are smaller mechanisms
        # visible around the tourbillon at the aperture edge.
        base_y = drums[0][1] + 1.30
        base = M.rounded_slab(12.4, 4.9, 0.24, 0.50,
                              segments=_seg(6, quality), name="music_box_base")
        _styled(base.translated(0, base_y, floor + 0.40), "music_box_base",
                "#0e1116" if _is_vantara(spec) else "#343a42",
                "complication", "steel", "matte")
        base.meta["enclosure"] = "under_dial_aperture"
        parts.append(base)
        drum_radius = 0.82
        drum_length = 3.10
        drum_z_centre = floor + min(1.62, max(1.35, cavity_h * 0.37))
        stone_rows = 4 if qlow else 6
        stone_around = 8 if qlow else 12

        for drum_index, (mx, my) in enumerate(drums, 1):
            suffix = "" if drum_index == 1 else f"_{drum_index}"
            angle = tilt if drum_index == 1 else -tilt
            radians = math.radians(angle)
            axis = (round(math.cos(radians), 6),
                    round(math.sin(radians), 6), 0.0)
            drum = M.disc(drum_radius, 0, drum_length,
                          segments=_seg(28, quality))
            drum.rotated("y", 90)
            drum.translated(-drum_length / 2.0, 0, drum_z_centre)
            drum.rotated("z", angle)
            _fit_enclosed(drum, stack, floor=floor + 0.30,
                          ceiling=ceiling - 0.04)
            drum.translated(mx, my, 0)
            _styled(drum, f"music_box_drum{suffix}", "#6e4d2f", "complication",
                    "brass", "polished")
            drum.meta.update({
                "rotation_axis": list(axis),
                "support_part": f"music_box_bearing_left{suffix}",
                "centre_xy_mm": [round(mx, 3), round(my, 3)],
                "tilt_deg": round(angle, 3),
                "enclosure": "under_dial_aperture",
            })
            _set_motion(drum, axis=axis, rate_deg_s=18.0 * drum_index,
                        note="inferred tilted music-box drum presentation motion")
            parts.append(drum)
            drum_box = drum.bounds()
            drum_center = tuple((drum_box["min"][axis_index]
                                 + drum_box["max"][axis_index]) / 2
                                for axis_index in range(3))
            zc = drum_center[2]
            # Diamond-pavé barrel surface and contrasting end caps.
            pave_stones = []
            for row in range(stone_rows):
                lx = (-drum_length * 0.36
                      + (drum_length * 0.72) * row / max(1, stone_rows - 1))
                for step in range(stone_around):
                    deg = 360.0 * (step + 0.5 * (row % 2)) / stone_around
                    stone = M.box(lx - 0.16, -0.14, drum_radius - 0.04,
                                  lx + 0.16, 0.14, drum_radius + 0.085)
                    stone.rotated("x", deg)
                    pave_stones.append(stone)
            pave = M.merge(pave_stones, "music_box_drum_pave")
            pave.rotated_z(angle).translated(mx, my, zc)
            _styled(pave, f"music_box_drum_pave{suffix}", "#b9ab8f",
                    "complication", "steel", "polished")
            pave.meta.update({
                "mounted_on": f"music_box_drum{suffix}",
                "rotation_axis": list(axis),
                "centre_xy_mm": [round(mx, 3), round(my, 3)],
                "enclosure": "under_dial_aperture",
            })
            _set_motion(pave, axis=axis, rate_deg_s=18.0 * drum_index,
                        center=drum_center,
                        note="pavé drum rotates with the inferred music-box drum")
            parts.append(pave)
            cap_r = drum_radius + 0.07
            for cap_tag, cap_x, cap_color in (
                    ("a", -drum_length / 2.0 - 0.08, "#d9b356"),
                    ("b", drum_length / 2.0 - 0.03, "#1b1d21")):
                cap = M.disc(cap_r, 0.0, 0.12, segments=_seg(28, quality))
                cap.rotated("y", 90).translated(cap_x, 0, 0)
                cap.rotated_z(angle).translated(mx, my, zc)
                _styled(cap, f"music_box_drum_cap_{cap_tag}{suffix}",
                        cap_color, "complication",
                        "gold" if cap_tag == "a" else "steel", "polished")
                cap.meta.update({
                    "mounted_on": f"music_box_drum{suffix}",
                    "rotation_axis": list(axis),
                    "centre_xy_mm": [round(mx, 3), round(my, 3)],
                    "enclosure": "under_dial_aperture",
                })
                _set_motion(cap, axis=axis, rate_deg_s=18.0 * drum_index,
                            center=drum_center,
                            note="drum end cap rotates with the inferred drum")
                parts.append(cap)

            for pin_index in range(7):
                local_x = (-drum_length * 0.32
                           + pin_index * drum_length * 0.64 / 6.0)
                local_y = 0.88 if pin_index % 2 else -0.88
                px = mx + local_x * axis[0] - local_y * axis[1]
                py = my + local_x * axis[1] + local_y * axis[0]
                pz = zc + (0.52 if pin_index % 2 else -0.52)
                pin = M.box(-0.07, -0.07, -0.14, 0.07, 0.07, 0.14)
                pin.rotated_z(angle).translated(px, py, pz)
                _styled(pin, f"music_box_pin_{drum_index}_{pin_index + 1}",
                        DARK_STEEL, "complication", "steel", "polished")
                pin.meta.update({
                    "mounted_on": f"music_box_drum{suffix}",
                    "centre_xy_mm": [round(px, 3), round(py, 3)],
                    "enclosure": "under_dial_aperture",
                })
                _set_motion(pin, axis=axis, rate_deg_s=18.0 * drum_index,
                            center=drum_center,
                            note="pin rotates with the inferred music-box drum")
                parts.append(pin)

            comb = M.rounded_slab(0.34, 3.6, 0.22, 0.14,
                                  segments=_seg(4, quality),
                                  name=f"music_box_comb{suffix}")
            comb_z = min(ceiling - 0.36, max(floor + 0.48, zc - 0.10))
            _styled(comb.translated(mx - 0.35, my + 2.85, comb_z),
                    comb.name, "#cfd5dc", "complication", "steel", "polished")
            comb.meta.update({
                "support_part": "music_box_base",
                "centre_xy_mm": [round(mx - 0.35, 3), round(my + 2.85, 3)],
                "enclosure": "under_dial_aperture",
            })
            parts.append(comb)

            governor_z0 = max(floor + 0.50, zc - 0.86)
            governor = M.tube(0.34, 0.58, governor_z0,
                              min(ceiling - 0.10, governor_z0 + 0.62),
                              segments=_seg(20, quality))
            # Mirror the governors across the dial instead of stacking them at
            # the centre: each one sits at the outer end of its own cylinder.
            local_x = -2.35 if drum_index == 1 else 2.35
            local_y = 1.55
            gx = mx + local_x * axis[0] - local_y * axis[1]
            gy = my + local_x * axis[1] + local_y * axis[0]
            _styled(governor.translated(gx, gy, 0),
                    f"music_box_governor{suffix}", "#b9a06a", "complication",
                    "brass", "bead-blasted")
            governor.meta["support_part"] = "music_box_base"
            governor.meta["enclosure"] = "under_dial_aperture"
            governor.meta["centre_xy_mm"] = [round(gx, 3), round(gy, 3)]
            _set_motion(governor, axis=(0, 0, 1), kind="oscillate",
                        amplitude_deg=24, frequency_hz=3.0 * drum_index,
                        note="inferred music-box governor presentation motion")
            parts.append(governor)

            for side, local_x in (("left", -1.85), ("right", 1.85)):
                bx = mx + local_x * axis[0]
                by = my + local_x * axis[1]
                bearing = M.disc(0.30, floor + 0.20,
                                 max(floor + 0.50, zc + 0.10),
                                 segments=_seg(16, quality))
                _styled(bearing.translated(bx, by, 0),
                        f"music_box_bearing_{side}{suffix}", "#c2c9d0",
                        "complication", "steel", "polished")
                bearing.meta["supports"] = f"music_box_drum{suffix}"
                bearing.meta["enclosure"] = "under_dial_aperture"
                parts.append(bearing)
    # Fit the authored under-dial stack into the real solved cavity.  For the
    # default 20 mm Vantara the interval is the full 4.30 mm so this is an
    # exact identity; a thinner case (or a reviewed reconstruction plan that
    # lowers `case.thickness_mm`) compresses the cage, drums and bridges
    # proportionally instead of crossing the dial, crystal or movement floor.
    reference_interval = ceiling - floor
    available_interval = actual_ceiling - actual_floor
    margin = 0.0
    if available_interval < reference_interval - 1e-6:
        margin = min(0.04, max(0.0, available_interval * 0.1))
    z_k = max(1e-4, (available_interval - margin) / reference_interval)
    if abs(z_k - 1.0) > 1e-6 or abs(actual_floor - floor) > 1e-6:
        for part in parts:
            if part.verts:
                part.verts = [
                    (x, y, actual_floor + (z - floor) * z_k)
                    for x, y, z in part.verts
                ]
    return parts


def w16_automaton_parts(spec: Spec, stack: dict,
                        quality: str = "high") -> list[M.Mesh]:
    """Build the parametric W16-inspired automaton as real named meshes.

    The crank axis is parallel to X.  Every crankpin, connecting rod, piston
    and cylinder guide is positioned from the closed-form crank-slider helper
    in :mod:`watchcad.automata`, so the static assembly closes exactly.  Motion
    descriptors are inferred presentation metadata; they never alter the
    geometry used for clearance checks.
    """
    quality = _quality_name(quality)
    data = automata.layout(spec, stack)
    states = automata.cylinders(spec, stack)
    floor = float(data["floor_z"])
    base_z = float(data["base_z"])
    crank_z = float(data["crank_z"])
    crank_center = (0.0, 0.0, crank_z)
    crank_rate = float(data["crank_speed_rpm"]) * 6.0
    turbo_rate = float(data["turbo_speed_rpm"]) * 6.0
    note = automata.PRESENTATION_NOTE
    parts: list[M.Mesh] = []
    seg = lambda base: _seg(base, quality)

    # --- base, enclosure and supports -------------------------------------
    base_radius = max(8.0, min(float(data["envelope_radius_mm"]),
                               float(data["aperture_radius_mm"]) - 0.10))
    thickness = float(data["base_thickness_mm"])
    base = M.chamfered_disc(base_radius, base_z, base_z + thickness,
                            min(0.10, thickness * 0.22), segments=seg(96))
    _styled(base, "w16_mainplate", "#b9a06a", "complication", "brass",
            "bead-blasted")
    base.meta.update({
        "structure": "w16_half_space_base",
        "mount_interface": "under_dial_aperture",
        "enclosure": "under_dial_aperture",
        "envelope_radius_mm": round(base_radius, 3),
        "presentation_note": note,
    })
    parts.append(base)

    frame = M.tube(max(1.0, base_radius - 0.34), base_radius, base_z,
                   base_z + thickness + 0.14, segments=seg(96))
    _styled(frame, "w16_enclosure_frame", "#aeb6bf", "complication", "steel",
            "brushed")
    frame.meta.update({
        "enclosure": "under_dial_aperture",
        "mounts": ["w16_crankshaft", "w16_turbos", "w16_tourbillon"],
        "aperture_mm": [0.0, 0.0, round(float(data["aperture_radius_mm"]), 3)],
    })
    parts.append(frame)

    support_xs = [float(value) for value in data["crank_support_x_mm"]]
    for index, x in enumerate(support_xs, 1):
        post = M.disc(0.26, floor, crank_z + 0.60, segments=seg(16))
        _styled(post.translated(x, 0, 0), f"w16_crank_support_{index}",
                "#c2c9d0", "complication", "steel", "brushed")
        post.meta.update({"supports": "w16_crankshaft",
                          "enclosure": "under_dial_aperture",
                          "support_height_mm": round(crank_z + 0.60 - floor, 3)})
        parts.append(post)

        bearing = M.tube(0.56, 0.86, -0.30, 0.30, segments=seg(24))
        bearing.rotated("y", 90).translated(x, 0, crank_z)
        _styled(bearing, f"w16_crank_bearing_{index}", "#a8aeb5",
                "complication", "steel", "polished")
        bearing.meta.update({"supports": "w16_crankshaft",
                             "bearing_type": "main_journal"})
        parts.append(bearing)

        jewel = M.tube(0.18, 0.34, -0.11, 0.11, segments=seg(20))
        jewel.rotated("y", 90).translated(x, 0, crank_z)
        _styled(jewel, f"w16_jewel_{index}", JEWEL, "complication", "jewel",
                "polished")
        jewel.meta["supports"] = "w16_crankshaft"
        parts.append(jewel)

    # --- crankshaft, journals and sixteen crankpins -----------------------
    shaft_half = min(float(data["crank_half_mm"]), base_radius - 1.0)
    shaft = M.disc(0.55, -shaft_half, shaft_half, segments=seg(32))
    shaft.rotated("y", 90).translated(0, 0, crank_z)
    _styled(shaft, "w16_crankshaft", "#c9ced6", "complication", "steel",
            "polished")
    shaft.meta.update({
        "crankpin_count": len(states),
        "journal_count": len(support_xs),
        "rotation_axis": [1, 0, 0],
        "centre_mm": [0.0, 0.0, round(crank_z, 3)],
        "crank_speed_rpm": round(float(data["crank_speed_rpm"]), 3),
    })
    _set_motion(shaft, axis=(1, 0, 0), rate_deg_s=crank_rate,
                center=crank_center, note=note)
    parts.append(shaft)

    for index, x in enumerate(support_xs, 1):
        journal = M.disc(0.74, -0.18, 0.18, segments=seg(24))
        journal.rotated("y", 90).translated(x, 0, crank_z)
        _styled(journal, f"w16_crank_journal_{index}", "#d4d9df",
                "complication", "steel", "polished")
        journal.meta.update({"mounted_on": "w16_crankshaft",
                             "journal_index": index})
        _set_motion(journal, axis=(1, 0, 0), rate_deg_s=crank_rate,
                    center=crank_center, note=note)
        parts.append(journal)

    for state in states:
        px, py, pz = (float(value) for value in state["crankpin_mm"])
        pin = M.disc(0.30, -0.36, 0.36, segments=seg(20))
        pin.rotated("y", 90).translated(px, py, pz)
        _styled(pin, f"w16_crankpin_{int(state['index']):02d}", "#e0c068",
                "complication", "gold", "polished")
        pin.meta.update({
            "mounted_on": "w16_crankshaft",
            "bank": int(state["bank"]),
            "row": int(state["row"]),
            "crank_phase_deg": round(float(state["crank_phase_deg"]), 4),
            "crankpin_centre_mm": [round(px, 4), round(py, 4), round(pz, 4)],
        })
        _set_motion(pin, axis=(1, 0, 0), rate_deg_s=crank_rate,
                    center=crank_center, note=note)
        parts.append(pin)

    # --- cylinders, pistons and connecting rods ---------------------------
    radius = float(data["crank_radius_mm"])
    rod_length = float(data["rod_length_mm"])
    for state in states:
        index = int(state["index"])
        bank = int(state["bank"])
        row = int(state["row"])
        angle = float(state["bank_angle_deg"])
        ux, uy, uz = (float(value) for value in state["axis"])
        guide_c = tuple(float(value) for value in state["guide_center_mm"])
        piston_c = tuple(float(value) for value in state["piston_center_mm"])
        pin_c = tuple(float(value) for value in state["piston_pin_mm"])
        crank_c = tuple(float(value) for value in state["crankpin_mm"])
        guide_length = float(state["guide_length_mm"])
        inner = float(state["bore_mm"]) / 2.0 + float(state["cylinder_wall_mm"])
        outer = inner + 0.22
        guide = M.tube(inner, outer, -guide_length / 2.0, guide_length / 2.0,
                       segments=seg(28))
        guide.rotated("x", -angle).translated(*guide_c)
        _styled(guide, f"w16_cylinder_b{bank}_c{row}", "#9ea6ae",
                "complication", "steel", "brushed")
        guide.meta.update({
            "bank": bank, "row": row, "index": index,
            "bank_angle_deg": round(angle, 4),
            "axis": [round(ux, 6), round(uy, 6), round(uz, 6)],
            "guide_centre_mm": [round(value, 4) for value in guide_c],
            "bore_mm": round(float(state["bore_mm"]), 4),
            "guide_length_mm": round(guide_length, 4),
        })
        parts.append(guide)

        piston = M.disc(float(state["bore_mm"]) / 2.0, -0.5 * float(
            state["piston_length_mm"]), 0.5 * float(state["piston_length_mm"]),
            segments=seg(24))
        piston.rotated("x", -angle).translated(*piston_c)
        _styled(piston, f"w16_piston_{index:02d}", "#d8bd6a",
                "complication", "brass", "polished")
        phase = float(state["crank_phase_deg"])
        motion_phase = (phase - angle + 90.0) % 360.0
        piston.meta.update({
            "bank": bank, "row": row, "index": index,
            "bank_angle_deg": round(angle, 4),
            "crank_phase_deg": round(phase, 4),
            "motion_crank_phase_deg": round(phase, 4),
            "crank_radius_mm": round(radius, 4),
            "rod_length_mm": round(rod_length, 4),
            "s_mm": round(float(state["s_mm"]), 6),
            "piston_pin_mm": [round(value, 6) for value in pin_c],
            "piston_centre_mm": [round(value, 6) for value in piston_c],
            "crankpin_centre_mm": [round(value, 6) for value in crank_c],
            "axis_origin_mm": [round(float(value), 6)
                               for value in state["axis_origin_mm"]],
            "axis": [round(ux, 6), round(uy, 6), round(uz, 6)],
        })
        _set_motion(piston, kind="translate", axis=(ux, uy, uz),
                    phase_deg=motion_phase, amplitude_deg=radius,
                    frequency_hz=crank_rate / 360.0, center=piston_c,
                    note=(note + "; translate amplitude is millimetres"))
        piston.meta["motion_units"] = "mm"
        parts.append(piston)

        dy = pin_c[1] - crank_c[1]
        dz = pin_c[2] - crank_c[2]
        length = math.hypot(dy, dz)
        rod_angle = math.degrees(math.atan2(-dy, dz))
        rod = M.box(-0.19, -0.30, -length / 2.0, 0.19, 0.30, length / 2.0)
        rod.rotated("x", rod_angle).translated(
            (crank_c[0] + pin_c[0]) / 2.0,
            (crank_c[1] + pin_c[1]) / 2.0,
            (crank_c[2] + pin_c[2]) / 2.0)
        _styled(rod, f"w16_connecting_rod_{index:02d}", "#cfd5dc",
                "complication", "steel", "polished")
        rod.meta.update({
            "bank": bank, "row": row, "index": index,
            "crankpin_centre_mm": [round(value, 6) for value in crank_c],
            "piston_pin_mm": [round(value, 6) for value in pin_c],
            "centre_mm": [round((crank_c[i] + pin_c[i]) / 2.0, 6)
                          for i in range(3)],
            "length_mm": round(length, 4),
            "rod_to_crank_angle_deg": round(rod_angle, 4),
        })
        rod_center = tuple((crank_c[i] + pin_c[i]) / 2.0 for i in range(3))
        _set_motion(rod, kind="translate", axis=(ux, uy, uz),
                    phase_deg=motion_phase, amplitude_deg=radius,
                    frequency_hz=crank_rate / 360.0, center=rod_center,
                    note=(note + "; translate amplitude is millimetres"))
        rod.meta["motion_units"] = "mm"
        parts.append(rod)

    # --- two synchronised turbo rotor assemblies --------------------------
    turbo_radius = float(data["turbo_radius_mm"])
    turbo_x = float(data["turbo_x_mm"])
    turbo_z = float(data["turbo_z"])
    for index, sign in ((1, -1.0), (2, 1.0)):
        cx = sign * turbo_x
        center = (cx, 0.0, turbo_z)
        suffix = f"w16_turbo_{index}"
        rotor = M.disc(turbo_radius * 0.72, -0.36, 0.36, segments=seg(32))
        rotor.rotated("y", 90).translated(cx, 0, turbo_z)
        _styled(rotor, f"{suffix}_rotor", "#d8bd6a", "complication", "brass",
                "polished")
        rotor.meta.update({
            "rotation_axis": [1, 0, 0],
            "centre_mm": [round(cx, 4), 0.0, round(turbo_z, 4)],
            "turbo_speed_rpm": round(float(data["turbo_speed_rpm"]), 3),
            "synchronous_group": "w16_turbos",
            "support_part": f"{suffix}_housing",
        })
        _set_motion(rotor, axis=(1, 0, 0), rate_deg_s=turbo_rate,
                    center=center, note=note)
        parts.append(rotor)

        wheel = M.knurled_disc(turbo_radius, -0.16, 0.16, teeth=26,
                               depth=0.20, segments=seg(40))
        wheel.rotated("y", 90).translated(cx, 0, turbo_z)
        _styled(wheel, f"{suffix}_wheel", "#c2c9d0", "complication", "steel",
                "polished")
        wheel.meta.update({"mounted_on": f"{suffix}_rotor",
                           "synchronous_group": "w16_turbos"})
        _set_motion(wheel, axis=(1, 0, 0), rate_deg_s=turbo_rate,
                    center=center, note=note)
        parts.append(wheel)

        housing = M.tube(turbo_radius * 0.86, turbo_radius, -0.52, 0.52,
                         segments=seg(48))
        housing.rotated("y", 90).translated(cx, 0, turbo_z)
        _styled(housing, f"{suffix}_housing", "#9ea6ae", "complication",
                "steel", "brushed")
        housing.meta.update({
            "supports": f"{suffix}_rotor",
            "synchronous_group": "w16_turbos",
            "enclosure": "under_dial_aperture",
        })
        parts.append(housing)

        shaft = M.disc(0.20, -0.92, 0.92, segments=seg(16))
        shaft.rotated("y", 90).translated(cx, 0, turbo_z)
        _styled(shaft, f"{suffix}_shaft", "#e4e8ec", "complication", "steel",
                "polished")
        shaft.meta["mounted_on"] = f"{suffix}_rotor"
        _set_motion(shaft, axis=(1, 0, 0), rate_deg_s=turbo_rate,
                    center=center, note=note)
        parts.append(shaft)

    # --- inclined tourbillon cage, carrier and balance --------------------
    tx, ty = (float(value) for value in data["tourbillon_xy_mm"])
    tz = float(data["tourbillon_z"])
    incline = float(data["tourbillon_incline_deg"])
    incline_rad = math.radians(incline)
    tourbillon_axis = (0.0, round(math.sin(incline_rad), 6),
                       round(math.cos(incline_rad), 6))
    tourbillon_center = (tx, ty, tz)
    cage_radius = min(2.55, max(1.45, float(data["envelope_radius_mm"]) * 0.145))
    cage = M.torus(cage_radius, 0.22, z=0, segments=seg(48),
                   wire_segments=seg(8))
    cage.rotated("x", -incline).translated(tx, ty, tz)
    _styled(cage, "w16_tourbillon_cage", "#d8bd6a", "complication", "gold",
            "polished")
    cage.meta.update({
        "rotation_axis": list(tourbillon_axis),
        "incline_deg": round(incline, 4),
        "centre_xy_mm": [round(tx, 4), round(ty, 4)],
        "support_part": "w16_tourbillon_support_1",
    })
    _set_motion(cage, axis=tourbillon_axis, rate_deg_s=6.0,
                center=tourbillon_center, note=note)
    parts.append(cage)

    carrier = M.torus(cage_radius * 0.70, 0.16, z=0, segments=seg(40),
                      wire_segments=seg(6))
    carrier.rotated("x", -incline).translated(tx, ty, tz)
    _styled(carrier, "w16_tourbillon_carrier", "#c7d1dc", "complication",
            "steel", "polished")
    carrier.meta.update({
        "rotation_axis": list(tourbillon_axis),
        "incline_deg": round(incline, 4),
        "centre_xy_mm": [round(tx, 4), round(ty, 4)],
        "support_part": "w16_tourbillon_support_2",
    })
    _set_motion(carrier, axis=tourbillon_axis, rate_deg_s=-10.0,
                center=tourbillon_center, note=note)
    parts.append(carrier)

    balance = M.disc(cage_radius * 0.34, -0.08, 0.08, segments=seg(28))
    balance.rotated("x", -incline).translated(tx, ty, tz)
    _styled(balance, "w16_tourbillon_balance", GOLD, "complication", "brass",
            "polished")
    balance.meta.update({
        "rotation_axis": list(tourbillon_axis),
        "incline_deg": round(incline, 4),
        "centre_xy_mm": [round(tx, 4), round(ty, 4)],
        "support_part": "w16_tourbillon_support_1",
    })
    _set_motion(balance, axis=tourbillon_axis, kind="oscillate",
                amplitude_deg=120.0, frequency_hz=2.5,
                center=tourbillon_center, note=note)
    parts.append(balance)

    for index, dx in ((1, -1.0), (2, 1.0)):
        sx = tx + dx * (cage_radius + 0.42)
        support = M.disc(0.18, floor, tz + 0.35, segments=seg(16))
        _styled(support.translated(sx, ty, 0),
                f"w16_tourbillon_support_{index}", "#c2c9d0",
                "complication", "steel", "brushed")
        support.meta.update({
            "supports": "w16_tourbillon_cage" if index == 1
            else "w16_tourbillon_carrier",
            "enclosure": "under_dial_aperture",
        })
        parts.append(support)

    jewel = M.tube(0.16, 0.30, -0.09, 0.09, segments=seg(18))
    jewel.rotated("x", -incline).translated(tx, ty, tz)
    _styled(jewel, "w16_tourbillon_jewel", JEWEL, "complication", "jewel",
            "polished")
    jewel.meta.update({"supports": "w16_tourbillon_balance",
                       "incline_deg": round(incline, 4)})
    parts.append(jewel)

    return parts


def complication_parts(spec: Spec, stack: dict, quality: str = "high") -> list[M.Mesh]:
    ids = list((spec.get("movement.complications") or {}).keys())
    if not ids:
        return []
    enclosed = {"triple-axis-tourbillon", "music-box"}
    parts = _vantara_complications(
        spec, stack, quality, [i for i in ids if i in enclosed])
    if automata.W16_COMPLICATION in ids:
        parts += w16_automaton_parts(spec, stack, quality)
    z = stack.get("z_dial_top", 6.0) + 0.02
    for module_id in ids:
        if module_id in enclosed or module_id == automata.W16_COMPLICATION:
            continue
        info = MODULES.get(module_id)
        if not info:
            continue
        if module_id in ("date", "day-date"):
            if _dial_art(spec):
                # These references carry a real date aperture built by the
                # dial; a concentric ring would cut across the printed dial.
                continue
            r = _display_dial_radius(spec) * 0.68
            ring = M.torus(r, 0.55, z=z, segments=_seg(96, quality),
                           wire_segments=_seg(6, quality))
            _styled(ring, f"{module_id}_ring", "#e8e4d8", "complication",
                    "brass", "polished")
            parts.append(ring)
        elif module_id == "moonphase":
            disc = M.disc(3.4, z, z + 0.15, segments=_seg(48, quality))
            _styled(disc, "moon_disc", "#20304c", "complication", "dial", "lacquered")
            disc.translated(0, -_display_dial_radius(spec) * 0.36, 0)
            parts.append(disc)
            for side in (-1, 1):
                moon = M.disc(0.9, z + 0.16, z + 0.2, segments=_seg(24, quality))
                _styled(moon, "moon", "#e6dfc4", "complication", "gold", "polished")
                moon.translated(side * 1.3, -_display_dial_radius(spec) * 0.36, 0)
                parts.append(moon)
        elif module_id == "gmt":
            hand = M.rounded_slab(1.2, 16.0, 0.3, 0.6, segments=_seg(6, quality),
                                  name="gmt_hand")
            hand.rotated_z(25).translated(0, 0, z + 0.35)
            _styled(hand, "gmt_hand", "#b03a3a", "complication", "steel", "polished")
            parts.append(hand)
        elif module_id == "power-reserve":
            for i in range(14):
                a = math.radians(-55 + i * 110 / 13)
                rr = _display_dial_radius(spec) * 0.60
                tick = M.box(-0.12, -0.5, 0, 0.12, 0.5, 0.08)
                tick.rotated_z(math.degrees(a) + 90).translated(
                    rr * math.cos(a), rr * math.sin(a), z + 0.1)
                _styled(tick, "power_reserve_indicator", "#e8e4d8",
                        "complication", "brass", "polished")
                parts.append(tick)
        elif module_id == "tourbillon":
            cage = M.tube(4.2, 5.0, z, z + 0.4, segments=_seg(48, quality))
            _styled(cage, "tourbillon_cage", "#d8bd6a", "complication",
                    "gold", "polished")
            cage.translated(0, -_display_dial_radius(spec) * 0.24, 0)
            parts.append(cage)
        elif module_id == "chronograph":
            if _dial_art(spec):
                # The chronograph registers are built as physical subdials in
                # dial_parts; coaxial decorative rings would duplicate them.
                continue
            for cx, cy in ((-9.5, 4.0), (9.5, 4.0)):
                counter = M.tube(1.7, 2.0, z, z + 0.25, segments=_seg(32, quality))
                _styled(counter, "chrono_counter", "#e8e4d8", "complication",
                        "brass", "polished")
                counter.translated(cx, cy, 0)
                parts.append(counter)
        else:
            marker = M.tube(2.0, 2.6, z, z + 0.2, segments=_seg(32, quality))
            _styled(marker, f"{module_id}_indicator", "#d8bd6a", "complication",
                    "gold", "polished")
            parts.append(marker)
    return parts


# ---------------------------------------------------------------------------
# Dial and hands
# ---------------------------------------------------------------------------
def dial_parts(spec: Spec, stack: dict, quality: str = "high") -> list[M.Mesh]:
    r = _display_dial_radius(spec)
    thickness = float(spec.get("dial.thickness_mm") or 0.4)
    z1 = float(stack.get("z_dial_top", 6.0))
    z0 = z1 - thickness
    color = dial_color(spec.get("dial.color"))
    finish = str(spec.get("dial.finish") or "sunburst")
    surface = materials.dial_material(finish)
    parts: list[M.Mesh] = []
    seg = _seg(96, quality)
    apertures = _dial_apertures(spec)
    art = _dial_art(spec)
    outline = _case_outline(spec)

    if outline and not apertures:
        count = max(48, len(outline))
        dial = M.extrude(
            _outline_scaled(shapes.resample(outline, count), r, count),
            z0, z1, "dial")
        dial.meta["outline"] = "case_silhouette"
    elif apertures:
        dial = M.perforated_disc(r, apertures, z0, z1, segments=seg,
                                 hole_segments=_seg(48, quality), name="dial")
        dial.meta["apertures_mm"] = [list(ap) for ap in apertures]
    else:
        dial = M.chamfered_disc(r, z0, z1, min(0.10, thickness * 0.25),
                                segments=seg)
    if _is_vantara(spec):
        # The Vantara's visible stage is a glossy black openworked plate,
        # dressed with real 3-D camo, mechanisms and figures rather than a
        # painted dial image.  The starter's published "green sunburst"
        # placeholder stands for that black lacquer stage; any other colour
        # the owner edits in is respected like every other design field.
        raw_dial = str(spec.get("dial.color") or "").strip().lower()
        if raw_dial in ("green sunburst", "green", "#06090b"):
            color = "#06090b"
            finish = "lacquered"
            surface = materials.dial_material(finish)
    _styled(dial, "dial", color, "dial", "dial", finish, surface.texture)
    if _is_vantara(spec):
        # Materials/lighting marker for the viewer; carries no painted art.
        dial.meta["visual_series"] = "vantara"
    elif art:
        dial.meta["dial_art"] = art
    parts.append(dial)

    comps = set(spec.get("movement.complications") or {})
    if {"triple-axis-tourbillon", "music-box"} & comps:
        parts += _vantara_time_subdial(spec, stack, quality)
        parts += _vantara_camo(spec, stack, quality, apertures)

    for index, (cx, cy, ar) in enumerate(apertures, 1):
        bezel = M.tube(ar - 0.22, ar + 0.12, z0 - 0.02, z1 + 0.06,
                       segments=_seg(64, quality))
        _styled(bezel.translated(cx, cy, 0), f"aperture_bezel_{index}",
                "#d8bd6a", "dial", "gold", "polished")
        bezel.meta["aperture_mm"] = [round(cx, 3), round(cy, 3), round(ar, 3)]
        parts.append(bezel)
        inner_lip = M.tube(ar - 0.42, ar - 0.22, z0 - 0.05, z0 + 0.08,
                           segments=_seg(64, quality))
        lip_color = "#1c2128" if _is_vantara(spec) else "#9ea6ae"
        _styled(inner_lip.translated(cx, cy, 0), f"aperture_lip_{index}",
                lip_color, "dial", "steel", "brushed")
        parts.append(inner_lip)

    if _is_vantara(spec):
        rehaut_top = float(stack.get("z_crystal_inner_rim",
                                      stack.get("z_bezel_top", z1 + 3.0)))
    else:
        rehaut_top = float(stack.get("z_crystal_bottom", z1 + 1.0))
    lip = max(8.0, r + 0.10)
    if outline:
        rehaut = _outline_rehaut(outline, r, lip, z1 - 0.08, rehaut_top,
                                 quality)
    else:
        rehaut = M.revolve([
            (r - 0.04, z1 + 0.02), (r + 0.34, rehaut_top),
            (r + 0.34, rehaut_top - 0.10), (r - 0.04, z1 - 0.08),
        ], segments=seg, closed=True)
    if _is_vantara(spec):
        # The reference rehaut is a slim dark lacquered flange, not a tall
        # bright-grey steel cone.
        _styled(rehaut, "rehaut", "#05080a", "dial", "dial", "lacquered")
    else:
        _styled(rehaut, "rehaut", "#8f959c", "dial", "steel", "polished")
    parts.append(rehaut)

    style = str(spec.get("dial.index_style") or "applied batons")
    lume_on = bool(spec.get("dial.lume"))
    lume_color = _lume_color(spec)
    index_material = _index_material(spec)
    # The Vantara's photographed dial has no conventional batons: time is
    # read on the 12 o'clock medallion and the rest of the surface is the
    # automaton scene.  Suppressing them also keeps the large 2-4 and 9-10
    # scene elements clear of marker geometry.
    decorless_dial = _is_vantara(spec)
    if style != "no indices" and not decorless_dial:
        parts += _indices(spec, r, z1, style, lume_on, lume_color,
                          index_material, quality, apertures)
    if spec.get("dial.minute_track", True) and not decorless_dial:
        parts += _minute_track(spec, r, z1, quality)
    if spec.get("dial.date_window"):
        parts += _date_window(spec, r, z1, quality)
    if spec.get("dial.small_seconds"):
        parts += _subdial(spec, r * 0.46, -r * 0.42, r * 0.16, z1,
                          "small_seconds", quality)
    if "chronograph" in (spec.get("movement.complications") or {}):
        if art == "speedmaster":
            # Moonwatch layout: running seconds at 9, 12-hour counter at 6 and
            # 30-minute counter at 3.  The reference's three registers sit on a
            # horizontal axis plus a lower station, not the mirrored pair the
            # generic chronograph builder uses.
            radius = r * 0.245
            parts += _subdial(spec, -r * 0.44, 0.0, radius, z1,
                              "chrono_minutes", quality, inset=False)
            parts += _subdial(spec, r * 0.44, 0.0, radius, z1,
                              "chrono_seconds", quality, inset=False)
            parts += _subdial(spec, 0.0, -r * 0.44, radius, z1,
                              "chrono_hours", quality, inset=False)
        else:
            parts += _subdial(spec, -r * 0.30, r * 0.18, r * 0.15, z1,
                              "chrono_minutes", quality)
            parts += _subdial(spec, r * 0.30, r * 0.18, r * 0.15, z1,
                              "chrono_seconds", quality)

    logo = spec.get("dial.logo_text")
    if logo:
        mark = M.rounded_slab(5.0, 0.28, 0.04, 0.10, segments=_seg(6, quality),
                              name="dial_logo")
        mark.translated(0, r * 0.42, z1 + 0.02)
        _styled(mark, "dial_logo", "#e8e4d8", "dial", "gold", "polished")
        mark.meta["text"] = logo
        parts.append(mark)
    return parts


def _index_material(spec: Spec) -> tuple[str, str]:
    if _dial_art(spec) == "speedmaster":
        # The Moonwatch's batons are white lacquer over a black dial; polished
        # steel read as grey against the black step dial in the viewer.
        return "lume", "#f2f3ef"
    name = str(spec.get("dial.index_material") or "polished steel")
    if name in ("gold", "white gold"):
        return "gold", "#e0c068" if name == "gold" else "#d8d8d8"
    return "steel", "#e9edf2"


def _index_finish(spec: Spec, material_key: str, applied: bool) -> str:
    if material_key == "lume":
        return "lacquered"
    if _dial_art(spec) in ("nautilus", "royaloak") and material_key == "steel":
        # Satin white gold catches the studio light; a mirror-polished marker
        # reflects the black backdrop and reads as a dark smudge.
        return "satin"
    return "polished" if applied else "lacquered"


def _dial_limit(spec: Spec, r: float, angle_deg: float) -> float:
    """Radial distance to the dial edge at one geometry angle.

    Circular dials return ``r``.  On a cushion or octagon the flat sides are
    closer to the centre than the corners, so markers, the minute track and a
    date aperture are pulled in to stay on the real dial surface.  The angle is
    measured from +X in the normal mathematical sense.
    """
    outline = _case_outline(spec)
    if not outline:
        return float(r)
    return max(1.0, _outline_radius(outline, angle_deg, r))


def _clock_limit(spec: Spec, r: float, clock_deg: float) -> float:
    """Dial edge distance at a clock angle (0 = 12, 90 = 3)."""
    return _dial_limit(spec, r, 90.0 - float(clock_deg))


def _indices(spec, r, z, style, lume_on, lume_color, index_material, quality,
             apertures: list[tuple[float, float, float]] | None = None):
    parts: list[M.Mesh] = []
    material_key, color = index_material
    applied = style in ("applied batons", "applied numerals", "arabic numerals",
                        "roman numerals")
    height = 0.16 if applied else 0.035
    apertures = apertures or []
    # The Moonwatch's applied batons are broad white-lacquer blocks, not thin
    # printed strokes: at presentation scale the 0.3-0.4 mm bars read as
    # hairline ticks and the dial loses its distinctive 1960s layout.  Widen
    # only this reference; every other starter keeps its measured marker.
    speedmaster = _is_speedmaster(spec)
    for i in range(12):
        angle = i * 30
        hour = 12 if i == 0 else i
        limit = _clock_limit(spec, r, angle)
        radius = limit * (0.77 + (0.17 if i % 3 == 0 else 0.11) / 2) if style in (
            "printed", "applied batons") else limit * 0.72
        theta = math.radians(angle)
        ix, iy = -radius * math.sin(theta), radius * math.cos(theta)
        if any(math.hypot(ix - cx, iy - cy) < ar + 0.65
               for cx, cy, ar in apertures):
            continue
        if style in ("printed", "applied batons"):
            length = limit * 0.17 if i % 3 == 0 else limit * 0.11
            if speedmaster:
                width = 0.92 if i % 3 == 0 else 0.64
                # Apply the wider white-lacquer insert to every hour, not just
                # the quarter positions: the reference dial's eleven markers
                # are all luminous.
                lume_here = lume_on
            else:
                width = 0.44 if i % 3 == 0 else 0.32
                lume_here = lume_on and i % 3 == 0
            inner = limit * 0.77
            bar = M.box(-width / 2, inner, z + 0.015,
                        width / 2, inner + length, z + 0.015 + height)
            bar.rotated_z(angle)
            index_finish = _index_finish(spec, material_key, applied)
            _styled(bar, "index", color, "dial", material_key, index_finish)
            bar.meta["index_kind"] = "baton"
            bar.meta["applied"] = applied
            parts.append(bar)
            # The Moonwatch marker is a flat lacquer block; the extra raised
            # bevel ridge belongs to the faceted white-gold markers on the
            # Nautilus and Royal Oak.
            if applied and not speedmaster:
                bevel = M.box(-width * 0.34, inner + 0.05, z + 0.015 + height,
                              width * 0.34, inner + length - 0.05,
                              z + 0.015 + height + 0.04)
                bevel.rotated_z(angle)
                _styled(bevel, "index_bevel", color, "dial", material_key,
                        index_finish)
                parts.append(bevel)
            if lume_here:
                lume = M.box(-width * 0.22, inner + 0.15, z + 0.015 + height,
                             width * 0.22, inner + length - 0.15,
                             z + 0.015 + height + 0.025)
                lume.rotated_z(angle)
                _styled(lume, "lume_marker", lume_color, "dial", "lume", "matte")
                parts.append(lume)
        else:
            strokes = (_roman_strokes(hour) if style == "roman numerals"
                       else _arabic_strokes(hour))
            parts += _numeral_parts(strokes, limit * 0.72, angle, z, height,
                                    material_key, color, quality,
                                    style == "roman numerals")
            if lume_on and i % 3 == 0:
                pip = M.disc(max(0.18, r * 0.016), z + 0.02,
                             z + 0.02 + height * 0.6, segments=_seg(16, quality))
                pip.translated(limit * 0.90 * math.sin(math.radians(angle)),
                               limit * 0.90 * math.cos(math.radians(angle)), 0)
                _styled(pip, "lume_marker", lume_color, "dial", "lume", "matte")
                parts.append(pip)
    return parts


def _arabic_strokes(number: int) -> list[list[tuple[float, float]]]:
    """A small, dependency-free stroke font for Arabic hour numerals.

    The glyphs are deliberately simple line strokes.  They are a visual index,
    not a typographic reproduction of any brand's dial printing.
    """
    digits = {
        "0": ["a", "b", "c", "d", "e", "f"],
        "1": ["b", "c"], "2": ["a", "b", "g", "e", "d"],
        "3": ["a", "b", "g", "c", "d"], "4": ["f", "g", "b", "c"],
        "5": ["a", "f", "g", "c", "d"], "6": ["a", "f", "g", "e", "c", "d"],
        "7": ["a", "b", "c"], "8": ["a", "b", "c", "d", "e", "f", "g"],
        "9": ["a", "b", "c", "d", "f", "g"],
    }
    segs = {
        "a": [(0.0, 0.55), (0.42, 0.55)],
        "b": [(0.42, 0.55), (0.42, 0.0)],
        "c": [(0.42, 0.0), (0.42, -0.55)],
        "d": [(0.0, -0.55), (0.42, -0.55)],
        "e": [(0.0, 0.0), (0.0, -0.55)],
        "f": [(0.0, 0.55), (0.0, 0.0)],
        "g": [(0.0, 0.0), (0.42, 0.0)],
    }
    text = str(int(number))
    out: list[list[tuple[float, float]]] = []
    width = 0.42
    gap = 0.12
    total = len(text) * width + (len(text) - 1) * gap
    left = -total / 2
    for char in text:
        keys = digits.get(char, [])
        # Centre each glyph inside its own cell.  Without this, the narrow "1"
        # glyph rides the right edge of its cell and visually merges with the
        # following digit ("15" read as "6").
        xs = [x for key in keys for x, _ in segs[key]]
        mid = (min(xs) + max(xs)) / 2 if xs else width / 2
        cell = left + width / 2
        for key in keys:
            out.append([(x - mid + cell, y) for x, y in segs[key]])
        left += width + gap
    return out


def _roman_strokes(number: int) -> list[list[tuple[float, float]]]:
    values = [(10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
    n = max(1, min(12, int(number)))
    text = ""
    for value, glyph in values:
        while n >= value:
            text += glyph
            n -= value
    glyphs = {
        "I": [[(0.0, 0.5), (0.0, -0.5)]],
        "V": [[(-0.22, 0.5), (0.0, -0.5)], [(0.0, -0.5), (0.22, 0.5)]],
        "X": [[(-0.24, 0.5), (0.24, -0.5)], [(0.24, 0.5), (-0.24, -0.5)]],
    }
    out: list[list[tuple[float, float]]] = []
    width = 0.32
    gap = 0.10
    total = len(text) * width + max(0, len(text) - 1) * gap
    x0 = -total / 2
    for char in text:
        for stroke in glyphs.get(char, []):
            out.append([(x + x0, y) for x, y in stroke])
        x0 += width + gap
    return out


def _numeral_parts(strokes, radius, angle_deg, z, height, material_key, color,
                   quality, roman, scale: float = 2.0,
                   centre: tuple[float, float] = (0.0, 0.0)):
    parts: list[M.Mesh] = []
    # Small numerals sit at a fixed radius, oriented radially (top outward).
    for stroke in strokes:
        if len(stroke) < 2:
            continue
        mesh = M.sweep_ribbon(stroke, 0.10 if roman else 0.075, z + 0.02,
                              z + 0.02 + height, "numeral")
        # Scale the stroke font, move it to the dial edge and rotate it into place.
        mesh.verts = [(x * scale + centre[0], y * scale + centre[1] + radius, z_)
                      for x, y, z_ in mesh.verts]
        if angle_deg:
            mesh.rotated_z(angle_deg)
        _styled(mesh, "numeral", color, "dial", material_key,
                "polished" if height > 0.08 else "lacquered")
        mesh.meta["index_kind"] = "roman" if roman else "arabic"
        mesh.meta["applied"] = height > 0.08
        parts.append(mesh)
    return parts


def _minute_track(spec, r, z, quality):
    parts: list[M.Mesh] = []
    low = _quality_name(quality) == "low"
    for i in range(60):
        if low and i % 5:
            continue
        limit = _clock_limit(spec, r, i * 6)
        if i % 5 == 0:
            length, width = 0.34, 0.055
        else:
            length, width = 0.18, 0.032
        tick = M.box(-width, limit * 0.925, z + 0.008,
                     width, limit * 0.925 + length, z + 0.028)
        tick.rotated_z(i * 6)
        _styled(tick, "minute_tick", "#b9b3a4", "dial", "steel", "lacquered")
        parts.append(tick)
    return parts


def _date_window(spec, r, z, quality):
    position = str(spec.get("dial.date_window_position") or "3")
    angle = {"3": 0.0, "6": -90.0, "4.5": -45.0}.get(position, 0.0)
    radius = _dial_limit(spec, r, angle) * 0.66
    cx = radius * math.cos(math.radians(angle))
    cy = radius * math.sin(math.radians(angle))
    w, h = 2.0, 1.45
    parts: list[M.Mesh] = []
    # The date frame follows the applied-marker metal: steel references get a
    # white-gold frame rather than the gold frame used by the Vantara study.
    frame_key, frame_color = _index_material(spec)
    for dx, dy, sx, sy in ((-1, 0, 0, 0), (1, 0, 0, 0), (0, -1, 0, 0), (0, 1, 0, 0)):
        if dx:
            bar = M.box(cx + dx * w - 0.14, cy - h, z + 0.05,
                        cx + dx * w + 0.14, cy + h, z + 0.13)
        else:
            bar = M.box(cx - w, cy + dy * h - 0.14, z + 0.05,
                        cx + w, cy + dy * h + 0.14, z + 0.13)
        _styled(bar, "date_frame", frame_color, "dial", frame_key, "polished")
        parts.append(bar)
    disc = M.chamfered_disc(max(w, h) * 0.72, z + 0.03, z + 0.06, 0.02,
                            segments=_seg(32, quality))
    _styled(disc, "date_disc", "#e9e6dd", "dial", "dial", "matte")
    disc.translated(cx, cy, 0)
    parts.append(disc)
    digits = _arabic_strokes(15)
    parts += _numeral_parts(digits, 0, 0, z + 0.065, 0.035, "dial", "#171a1e",
                            quality, False, scale=1.35, centre=(cx, cy))
    patch = M.box(cx - w + 0.2, cy - h + 0.2, z + 0.02,
                  cx + w - 0.2, cy + h - 0.2, z + 0.03)
    _styled(patch, "date_patch", "#12151a", "dial", "dial", "matte")
    parts.append(patch)
    return parts


def _subdial(spec, cx, cy, radius, z, name, quality, inset=True):
    parts: list[M.Mesh] = []
    if inset:
        disc = M.disc(radius, z + 0.015, z + 0.035, segments=_seg(40, quality))
        _styled(disc, name, "#2a2f36", "dial", "dial", "guilloche")
        disc.translated(cx, cy, 0)
        parts.append(disc)
    ring = M.torus(radius, 0.055, z=z + 0.04, segments=_seg(48, quality),
                   wire_segments=_seg(6, quality))
    white = _is_speedmaster(spec)
    _styled(ring, f"{name}_ring", "#ecebe4" if white else "#d8d3c4",
            "dial", "steel", "lacquered" if white else "polished")
    ring.translated(cx, cy, 0)
    parts.append(ring)
    hand = M.rounded_slab(0.10, radius * 0.82, 0.035, 0.04,
                          segments=_seg(4, quality), name=f"{name}_hand")
    hand.rotated_z(35).translated(cx, cy, z + 0.06)
    _styled(hand, f"{name}_hand", "#ecebe4" if white else "#e9edf2",
            "hand", "steel", "lacquered" if white else "polished")
    parts.append(hand)
    return parts


def hand_parts(spec: Spec, stack: dict, quality: str = "high") -> list[M.Mesh]:
    z_bottom = float(stack.get("z_hands_bottom",
                               stack.get("z_hands_top", 7.0)
                               - float(spec.get("hands.stack_height_mm") or 0.9)))
    t = float(spec.get("hands.thickness_mm") or 0.25)
    style = spec.get("hands.style")
    material_name = str(spec.get("hands.material") or "polished steel")
    material_key, color = _hand_material(material_name)
    lume_on = bool(spec.get("hands.lume")) and material_name != "blued steel"
    if _is_vantara(spec):
        # The starter's visual-only `hands.style` is leaf; if the owner edits
        # the style it is respected rather than silently overwritten.  The
        # reference uses emerald-green lacquered hands over the green
        # medallion, with a warm gold centre cap rather than steel.
        lume_on = False
        material_key, color = "dial", "#1f9d55"
    lume_color = _lume_color(spec)
    out: list[M.Mesh] = []

    hour_len = float(spec.get("hands.hour_length_mm"))
    minute_len = float(spec.get("hands.minute_length_mm"))
    second_len = float(spec.get("hands.second_length_mm"))
    if _is_vantara(spec):
        # The medallion is wider than the generic subdial; cap the hour leaf
        # so its mass stays visually anchored to the 12 o'clock pivot there.
        hour_len = min(hour_len, 10.0)
    art = _dial_art(spec)
    # White-gold references read as bright metal under the studio key light;
    # a mirror finish on a narrow hand reflects the black backdrop and reads
    # as a grey slab.  Satin keeps the hands legible at presentation scale.
    hand_finish = ("satin" if art in ("nautilus", "royaloak")
                   and material_key == "steel" else None)
    if _is_vantara(spec):
        hand_finish = "lacquered"
    hand_lume_factor = 0.30 if art in ("nautilus", "royaloak") else 0.42
    hour_width = 2.8 if art == "speedmaster" else (
        2.4 if art in ("nautilus", "royaloak") else 3.4)
    if _is_vantara(spec):
        hour_width = 1.9
    # Classic 10:10 presentation pose.  Baton/syringe slabs are built along
    # +X (rotation is 90 degrees offset from the clock angle); leaf, dauphine
    # and skeleton hands are built along +Y and use the clock angle directly.
    if style in ("baton", "syringe"):
        hour_angle, minute_angle = 150, 30
    elif _is_vantara(spec):
        # Leaf hands grow along +Y; +60 degrees is 10 o'clock (short hour) and
        # +300 degrees is 2 o'clock (long minute) on the reference medallion.
        hour_angle, minute_angle = 60, 300
    else:
        hour_angle, minute_angle = 300, 60
    if art and art != "vantara":
        # The canonical lengths are derived from the solver's 90%-bore dial;
        # the visible opening is narrower for these references, so the hands
        # are scaled to the visible dial instead of overhanging the rehaut.
        display_r = _display_dial_radius(spec)
        hour_len = display_r * 0.57
        minute_len = display_r * 0.925
        second_len = display_r * 0.955

    out += _hand("hour_hand", style, hour_len,
                 hour_width, t, z_bottom, hour_angle, color,
                 material_key, lume_on, lume_color, quality, hand_finish,
                 hand_lume_factor)
    # Hands are deliberately separated in Z to preserve a real stack order.
    minute_z = z_bottom + t + 0.06
    out += _hand("minute_hand", style, minute_len,
                 2.0 if art == "speedmaster" else (
                     1.9 if art in ("nautilus", "royaloak") else (
                         1.55 if art == "vantara" else 2.6)),
                 t, minute_z, minute_angle, color,
                 material_key, lume_on, lume_color, quality, hand_finish,
                 hand_lume_factor)

    second_z = minute_z + t + 0.06
    sec = M.rounded_slab(0.42, second_len + 4.0, t * 0.65, 0.18,
                         segments=_seg(4, quality), name="second_hand")
    sec.verts = [(x + (second_len - 4.0) / 2, y, z_) for x, y, z_ in sec.verts]
    sec.rotated_z(200).translated(0, 0, second_z)
    second_color = ("#eef1f3" if _is_speedmaster(spec)
                    else "#e9edf2" if art in ("nautilus", "royaloak")
                    else "#d9b45a" if _is_vantara(spec)
                    else "#b03a3a")
    second_key = ("lume" if _is_speedmaster(spec)
                  else "gold" if _is_vantara(spec) else "steel")
    second_finish = ("lacquered" if _is_speedmaster(spec)
                     else "satin" if art in ("nautilus", "royaloak")
                     else "polished")
    _styled(sec, "second_hand", second_color, "hand", second_key, second_finish)
    out.append(sec)
    counter = M.disc(0.62, 0, t * 0.65, segments=_seg(20, quality))
    counter.rotated_z(200).translated(
        -math.cos(math.radians(200)) * (second_len - 4.0) / 2,
        -math.sin(math.radians(200)) * (second_len - 4.0) / 2, second_z)
    _styled(counter, "second_counterweight", second_color, "hand", second_key,
            second_finish)
    out.append(counter)

    boss_z = z_bottom
    boss_finish = "satin" if art in ("nautilus", "royaloak") else "polished"
    boss = M.tube(0.35, 0.72, boss_z, second_z + t * 0.65 + 0.08,
                  segments=_seg(20, quality))
    _styled(boss, "hand_boss", "#cfd5dc", "hand", "steel", boss_finish)
    out.append(boss)
    cap = M.chamfered_disc(0.42, second_z + t * 0.65 + 0.05,
                           second_z + t * 0.65 + 0.12, 0.03,
                           segments=_seg(20, quality))
    _styled(cap, "hand_cap", "#cfd5dc", "hand", "steel", boss_finish)
    out.append(cap)

    comps = set(spec.get("movement.complications") or {})
    if {"triple-axis-tourbillon", "music-box"} & comps:
        # The Vantara keeps time on the documented off-centre 12 o'clock dial.
        # Scale the hour and minute leaf hands into that medallion (minute
        # reaches about 90% of its radius, hour about 60%): scaling by the
        # total hand-stack length made them read as tiny stubs.  The hub stays
        # full size in gold, and the seconds hand is reduced to a subtle
        # needle under the hub so it does not compete with the emblem.
        layout = _vantara_layout(spec)
        hx, hy = layout["time_subdial"]
        radius = float(layout["time_subdial_radius"])
        scale = min(1.0, radius * 0.88 / max(minute_len, 1.0))
        second_scale = 0.12
        for part in out:
            if part.name in ("hand_boss", "hand_cap"):
                _styled(part, part.name, "#e0c068", "hand", "gold", "polished")
            elif part.name in ("second_hand", "second_counterweight"):
                part.verts = [(x * second_scale, y * second_scale, z_)
                              for x, y, z_ in part.verts]
            else:
                part.verts = [(x * scale, y * scale, z_)
                              for x, y, z_ in part.verts]
            part.translated(hx, hy, 0)
            part.meta["time_dial_node"] = "time_subdial"
            part.meta["time_dial_center_mm"] = [round(hx, 3), round(hy, 3)]
            part.meta["placement"] = "off_centre_time_dial"
            part.meta["provenance_tag"] = "inferred"
    return out


def _hand_material(name: str) -> tuple[str, str]:
    if name == "gold":
        return "gold", "#e0c068"
    if name == "blued steel":
        return "steel", "#2b4a7a"
    if name == "lume-filled":
        return "steel", "#e9edf2"
    if name == "white lacquer":
        return "lume", "#f4f5f1"
    return "steel", "#e9edf2"


def _hand(name, style, length, width, thickness, z, angle, color,
          material_key="steel", lume_on=False, lume_color="#d8f0b0",
          quality="high", finish=None, lume_factor=0.42):
    tail = width * 1.1
    if style == "leaf":
        # A waisted, pointed leaf: slender tail, rounded shoulders at about
        # one third of the length, then a long taper to the tip.
        poly = [(0, -tail * 1.10), (width * 0.16, -tail * 0.30),
                (width * 0.26, length * 0.08), (width * 0.44, length * 0.24),
                (width * 0.50, length * 0.36), (width * 0.40, length * 0.54),
                (width * 0.25, length * 0.74), (width * 0.10, length * 0.90),
                (0, length), (-width * 0.10, length * 0.90),
                (-width * 0.25, length * 0.74), (-width * 0.40, length * 0.54),
                (-width * 0.50, length * 0.36), (-width * 0.44, length * 0.24),
                (-width * 0.26, length * 0.08), (-width * 0.16, -tail * 0.30)]
        m = M.extrude(poly, z, z + thickness, name)
    elif style == "dauphine":
        poly = [(0, -tail), (width / 2, length * 0.35), (0, length),
                (-width / 2, length * 0.35)]
        m = M.extrude(poly, z, z + thickness, name)
    elif style == "skeleton":
        m = M.box(-width / 2, -tail, z, width / 2, length * 0.15, z + thickness)
        tip = M.extrude([(0, length * 0.15), (width / 2, length * 0.2), (0, length),
                         (-width / 2, length * 0.2)], z, z + thickness, name + "_tip")
        m = M.merge([m, tip], name)
    else:  # baton / syringe
        body = M.rounded_slab(width, length + tail, thickness,
                              min(width / 2, 0.9), segments=_seg(5, quality),
                              name=name)
        body.verts = [(x + (length - tail) / 2, y, z_ + z) for x, y, z_ in body.verts]
        m = body
    m.rotated_z(angle)
    finish = finish or ("lacquered" if material_key == "lume" else "polished")
    _styled(m, name, color, "hand", material_key, finish)
    m.meta["length_mm"] = length
    parts = [m]
    if lume_on and style in ("baton", "leaf", "syringe", "dauphine"):
        if style == "dauphine":
            poly = [(0, length * 0.22), (width * 0.22, length * 0.42),
                    (0, length * 0.78), (-width * 0.22, length * 0.42)]
            inset = M.extrude(poly, z + thickness, z + thickness + 0.03,
                              name + "_lume")
        else:
            inset = M.rounded_slab(width * lume_factor, max(1.0, length * 0.62),
                                   thickness + 0.025,
                                   min(width * lume_factor / 2, 0.4),
                                   segments=_seg(4, quality), name=name + "_lume")
            # Baton slabs run along +X, so the luminous inlay advances along X
            # through the middle of the hand.  The old Y offset pushed it out
            # sideways as a detached parallel bar.
            inset.verts = [(x + length * 0.50, y, z_ + z)
                           for x, y, z_ in inset.verts]
        inset.rotated_z(angle)
        _styled(inset, name + "_lume", lume_color, "hand", "lume", "matte")
        parts.append(inset)
    return parts


# ---------------------------------------------------------------------------
# Strap
# ---------------------------------------------------------------------------
def _wrist_strap_geometry(width: float, taper: float, thickness: float,
                          l2l: float) -> dict:
    """Analytic wrist arc shared by every render preset."""
    end_y = max(8.0, l2l / 2 - 0.8)
    radius = max(end_y + 7.0, 30.0)
    theta0 = math.asin(min(0.985, end_y / radius))
    return {
        "width": width, "taper": taper, "thickness": thickness,
        "end_y": end_y, "radius": radius,
        "theta0": theta0, "theta1": 2.0 * math.pi - theta0,
        "z_centre": 3.0 - radius * math.cos(theta0),
    }


def _wrist_strap_point(geometry: dict, theta: float) -> tuple[float, float, float]:
    radius = geometry["radius"]
    return (0.0, radius * math.sin(theta),
            geometry["z_centre"] + radius * math.cos(theta))


def _wrist_strap_section(geometry: dict, theta: float) -> tuple[float, float, float]:
    y = geometry["radius"] * math.sin(theta)
    away = 1.0 - min(1.0, abs(y) / geometry["end_y"])
    width = max(8.0, geometry["width"] - geometry["taper"] * away)
    thickness = geometry["thickness"]
    corner = min(0.65, thickness * 0.34, width * 0.12)
    return width, thickness, corner


def _wrist_strap_frame(geometry: dict, theta: float):
    """Width, tangent and outward normal at one point of the wrist arc."""
    return ((1.0, 0.0, 0.0),
            (0.0, math.cos(theta), -math.sin(theta)),
            (0.0, math.sin(theta), math.cos(theta)))


def _wrist_strap_theta(geometry: dict, fraction: float) -> float:
    return (geometry["theta0"]
            + fraction * (geometry["theta1"] - geometry["theta0"]))


def _wrist_strap_sections(geometry: dict, quality: str):
    """Centre-line and sections for one continuous wrist-following strap.

    Critical angles (both spring-bar ends, +/-Y and the low point) are always
    sampled.  Extra points are distributed between those anchors by the render
    preset, so a low-preset band has fewer triangles but the same envelope.
    """
    theta0 = geometry["theta0"]
    theta1 = geometry["theta1"]
    anchors = (theta0, math.pi / 2.0, math.pi, 3.0 * math.pi / 2.0, theta1)
    total = max(16, 2 * int(round(32 * _QUALITY[_quality_name(quality)])))
    span = theta1 - theta0
    thetas: list[float] = []
    for start, end in zip(anchors, anchors[1:]):
        count = max(2, int(round(total * (end - start) / span)))
        thetas.extend(start + (end - start) * index / count
                      for index in range(count))
    thetas.append(theta1)
    path = [_wrist_strap_point(geometry, theta) for theta in thetas]
    sections = [_wrist_strap_section(geometry, theta) for theta in thetas]
    return path, sections


def _place_on_frame(mesh: M.Mesh, centre, width_axis, tangent, normal) -> M.Mesh:
    """Map a locally XY/Z mesh onto a swept section (width/tangent/normal)."""
    mesh.verts = [
        tuple(centre[axis] + width_axis[axis] * x + tangent[axis] * y
              + normal[axis] * z for axis in range(3))
        for x, y, z in mesh.verts
    ]
    return mesh


def _vantara_scale_tile(width: float, length: float, height: float,
                        corner: float, quality: str) -> M.Mesh:
    """Rounded, stepped alligator-scale pillow in local x/y/z (z outward)."""
    steps = max(2, int(round(3 * _QUALITY[_quality_name(quality)])))
    c = min(corner, width * 0.42, length * 0.42)

    def layer(w_scale: float, l_scale: float, c_scale: float,
              z0: float, z1: float) -> M.Mesh:
        poly = M.rounded_rect_profile(width * w_scale, length * l_scale,
                                      max(0.08, c * c_scale), steps)
        return M.extrude(poly, z0, z1, "counter")

    base = layer(1.0, 1.0, 1.0, 0.0, height * 0.56)
    mid = layer(0.965, 0.965, 0.985, height * 0.54, height * 0.82)
    top = layer(0.90, 0.90, 0.97, height * 0.80, height)
    return M.ensure_outward(M.merge([base, mid, top], "alligator_scale"))


def _vantara_strap_details(spec: Spec, geometry: dict, quality: str) -> list[M.Mesh]:
    """Sculpted green alligator scales, stitching, edge welts and deployant."""
    parts: list[M.Mesh] = []
    radius = geometry["radius"]
    thickness = geometry["thickness"]
    width = geometry["width"]
    theta0 = geometry["theta0"]
    span = geometry["theta1"] - theta0
    arm_end = theta0 + 0.44 * 0.5 * span
    arm_span = arm_end - theta0
    arc_len = radius * arm_span
    outer_z = thickness / 2.0

    tones = [
        ("#1a6a42", "green"),
        ("#238252", "emerald"),
        ("#145536", "forest"),
        ("#2d9763", "leaf"),
        ("#0e472c", "deep"),
    ]
    groups: dict[str, list[M.Mesh]] = {name: [] for _, name in tones}

    # Four subtly different scale rows repeat down each arm; 3 columns across
    # (slightly wider centre scales, narrower side scales) gives 24 scales per
    # arm.  Each scale is real stepped 3-D volume seated on the strap surface.
    rows = 8
    field_half = 9.35
    gap = 0.18
    centre_w = 6.38
    side_w = (2.0 * field_half - centre_w - 2.0 * gap) / 2.0
    columns = (
        (-field_half + side_w / 2.0, side_w),
        (0.0, centre_w),
        (field_half - side_w / 2.0, side_w),
    )
    start_s = 1.15
    end_s = arc_len - 1.05
    row_len = (end_s - start_s) / rows
    for mirror in (False, True):
        for row_index in range(rows):
            s_mid = start_s + row_len * (row_index + 0.5)
            theta_base = theta0 + s_mid / radius
            theta = (2.0 * math.pi - theta_base) if mirror else theta_base
            width_axis, tangent, normal = _wrist_strap_frame(geometry, theta)
            point = _wrist_strap_point(geometry, theta)
            surface = tuple(point[axis] + normal[axis] * (outer_z + 0.004)
                            for axis in range(3))
            for col_index, (x_off, col_w) in enumerate(columns):
                # Mild deterministic length variation keeps the alligator
                # pattern from reading as a machined tile grid.
                vhash = math.sin((row_index + 1) * 12.37 + col_index * 7.13
                                 + (3.1 if mirror else 0.0)) * 0.5 + 0.5
                scale_len = row_len - 0.30 - 0.10 * vhash
                scale_w = col_w - 0.04 - 0.05 * ((row_index * 3 + col_index)
                                                 % 3) / 2.0
                tile = _vantara_scale_tile(scale_w, scale_len, 0.40,
                                           0.55, quality)
                centre = tuple(surface[axis] + width_axis[axis] * x_off
                               for axis in range(3))
                _place_on_frame(tile, centre, width_axis, tangent, normal)
                M.ensure_outward(tile)
                tone_index = int((math.sin((row_index + 1) * 5.71
                                           + (col_index + 1) * 3.17
                                           + (2.3 if mirror else 0.0))
                                  * 0.5 + 0.5) * 3.999)
                if row_index == 0 and col_index == 1:
                    tone_index = 1
                if row_index == rows - 1 and col_index == 1:
                    tone_index = 0
                tone_color, tone_name = tones[max(0, min(4, tone_index))]
                _styled(tile, f"strap_scale_{tone_name}", tone_color, "strap",
                        "leather", "satin")
                tile.meta["provenance_tag"] = "visual_only"
                tile.meta["detail"] = "alligator_scale_geometry"
                groups[tone_name].append(tile)
    for _, name in tones:
        if not groups[name]:
            continue
        merged = M.ensure_outward(M.merge(groups[name], f"strap_scales_{name}"))
        color = next(c for c, n in tones if n == name)
        _styled(merged, f"strap_scales_{name}", color, "strap", "leather",
                "satin")
        merged.meta["provenance_tag"] = "visual_only"
        merged.meta["detail"] = "alligator_scale_geometry"
        merged.meta["scales"] = len(groups[name])
        parts.append(merged)

    # Stitched thread rows and raised edge welts along both sides of each arm.
    stitch_shells: list[M.Mesh] = []
    welt_shells: list[M.Mesh] = []
    stitch_step = 1.28
    n_stitch = max(8, int(round((arc_len - 1.6) / stitch_step)))
    for mirror in (False, True):
        for index in range(n_stitch):
            s = 1.0 + (arc_len - 1.6) * (index + 0.5) / n_stitch
            theta_base = theta0 + s / radius
            theta = (2.0 * math.pi - theta_base) if mirror else theta_base
            width_axis, tangent, normal = _wrist_strap_frame(geometry, theta)
            point = _wrist_strap_point(geometry, theta)
            for side in (-1, 1):
                x_off = side * (width / 2.0 - 0.82)
                centre = tuple(
                    point[axis] + normal[axis] * (outer_z + 0.035)
                    + width_axis[axis] * x_off for axis in range(3))
                dash = M.box(-0.075, -0.42, 0.0, 0.075, 0.42, 0.115)
                _place_on_frame(dash, centre, width_axis, tangent, normal)
                M.ensure_outward(dash)
                stitch_shells.append(dash)
        # Edge welts as short bevelled segments hugging the strap border.
        welt_segments = 14
        for index in range(welt_segments):
            s0 = (arc_len - 0.6) * index / welt_segments
            s1 = (arc_len - 0.6) * (index + 1) / welt_segments
            theta_base = theta0 + (s0 + s1) * 0.5 / radius
            theta = (2.0 * math.pi - theta_base) if mirror else theta_base
            width_axis, tangent, normal = _wrist_strap_frame(geometry, theta)
            point = _wrist_strap_point(geometry, theta)
            for side in (-1, 1):
                x_off = side * (width / 2.0 - 0.30)
                centre = tuple(
                    point[axis] + normal[axis] * (outer_z + 0.045)
                    + width_axis[axis] * x_off for axis in range(3))
                seg_len = (s1 - s0) * 0.97
                welt = M.box(-0.16, -seg_len / 2.0, 0.0,
                             0.16, seg_len / 2.0, 0.16)
                _place_on_frame(welt, centre, width_axis, tangent, normal)
                M.ensure_outward(welt)
                welt_shells.append(welt)
    stitching = M.ensure_outward(M.merge(stitch_shells, "strap_stitching"))
    _styled(stitching, "strap_stitching", "#7cc99a", "strap", "leather",
            "satin")
    stitching.meta["provenance_tag"] = "visual_only"
    stitching.meta["detail"] = "saddle_stitch_geometry"
    parts.append(stitching)
    welts = M.ensure_outward(M.merge(welt_shells, "strap_edge_welt"))
    _styled(welts, "strap_edge_welt", "#124d32", "strap", "leather", "satin")
    welts.meta["provenance_tag"] = "visual_only"
    welts.meta["detail"] = "rolled_edge_geometry"
    parts.append(welts)

    # Rose-gold folding deployant clasp seated over the +Y arm scales.
    theta = _wrist_strap_theta(geometry, 0.205)
    width_axis, tangent, normal = _wrist_strap_frame(geometry, theta)
    point = _wrist_strap_point(geometry, theta)
    centre = tuple(point[axis] + normal[axis] * (outer_z + 0.47)
                   for axis in range(3))
    rose = "#d9a08a"
    rose_light = "#eac4ae"
    rose_dark = "#a86d56"

    def clasp_mesh(mesh: M.Mesh, name: str, color: str, finish: str) -> None:
        _place_on_frame(mesh, centre, width_axis, tangent, normal)
        M.ensure_outward(mesh)
        _styled(mesh, name, color, "strap", "rose_gold", finish)
        mesh.meta["provenance_tag"] = "visual_only"
        mesh.meta["detail"] = "rose_gold_deployant"
        parts.append(mesh)

    csteps = max(2, int(round(3 * _QUALITY[_quality_name(quality)])))
    frame_poly = M.rounded_rect_profile(15.6, 8.6, 1.55, csteps)
    frame = M.extrude(frame_poly, 0.0, 0.34, "buckle")
    clasp_mesh(frame, "buckle", rose, "polished")
    lever_poly = M.rounded_rect_profile(9.0, 5.6, 1.25, csteps)
    lever = M.extrude(lever_poly, 0.30, 0.62, "buckle_clasp")
    clasp_mesh(lever, "buckle_clasp", rose_light, "polished")
    ridge_poly = M.rounded_rect_profile(5.2, 1.25, 0.55, csteps)
    ridge = M.extrude(ridge_poly, 0.58, 0.76, "buckle_clasp_ridge")
    clasp_mesh(ridge, "buckle_clasp_ridge", rose_dark, "satin")
    hinges: list[M.Mesh] = []
    for y_off in (-4.15, 4.15):
        bar = M.disc(0.40, 0.0, 13.6, segments=_seg(18, quality))
        bar.verts = [(z - 6.8, y_off + x, 0.38 + y)
                     for x, y, z in bar.verts]
        hinges.append(bar)
    clasp_mesh(M.merge(hinges, "buckle_hinges"), "buckle_hinges",
               rose_dark, "satin")
    buttons: list[M.Mesh] = []
    for side in (-1, 1):
        for y_off in (-2.35, 2.35):
            # Build button as a short cylinder pointing across the strap.
            btn = M.disc(0.55, 0.0, 0.28, segments=_seg(14, quality))
            btn.verts = [(z * side + side * 7.55, y + y_off, x + 0.24)
                         for x, y, z in btn.verts]
            buttons.append(btn)
    clasp_mesh(M.merge(buttons, "buckle_buttons"), "buckle_buttons",
               rose_light, "polished")
    return parts


def strap_parts(spec: Spec, stack: dict, quality: str = "high") -> list[M.Mesh]:
    material_name = str(spec.get("strap.material") or "none")
    if material_name == "none":
        return []
    width = float(spec.get("strap.width_mm") or spec.get("case.lug_width_mm") or 20)
    taper = float(spec.get("strap.taper_mm") or 0)
    color = str(spec.get("strap.color") or "black")
    l2l = float(spec.get("case.lug_to_lug_mm"))
    key = {"leather": "leather", "rubber": "rubber",
           "steel bracelet": "steel", "nato": "nato"}[material_name]
    thickness = {"leather": 2.2, "rubber": 2.4, "steel bracelet": 2.8,
                 "nato": 1.3}[material_name]
    # An integrated steel bracelet has no spring-bar lugs to span.  Anchor the
    # first link at the case flank itself and widen the band to its real
    # centre width; otherwise the published lug-to-lug leaves the bracelet
    # floating several millimetres below the case.
    outline = _case_outline(spec)
    integrated = bool(outline) and material_name == "steel bracelet"
    if integrated:
        half = float(spec.get("case.diameter_mm")) / 2.0
        extent = max(abs(y) for _, y in outline) * half
        l2l = 2.0 * max(8.0, extent - 0.15)
        width = max(width, float(spec.get("case.diameter_mm")) * 0.56)
    geometry = _wrist_strap_geometry(width, taper, thickness, l2l)
    corner_steps = max(2, int(round(3 * _QUALITY[_quality_name(quality)])))
    parts: list[M.Mesh] = []

    # The presentation stand is two open arms, not a closed wrist loop.  A
    # closed loop passes directly behind the case and hides the exhibition
    # caseback; two arms leave the whole back visible while still reaching
    # below the case so the watch reads as mounted on a stand.
    arm_reach = 0.44  # fraction of the half-circle below each spring bar
    span = geometry["theta1"] - geometry["theta0"]
    arm_end = geometry["theta0"] + arm_reach * 0.5 * span
    arm_samples = max(8, int(round(30 * _QUALITY[_quality_name(quality)])))
    arm_meshes: list[M.Mesh] = []
    for mirror in (False, True):
        arm_start = geometry["theta0"]
        anchors = [arm_start]
        if arm_start < math.pi / 2.0 < arm_end:
            anchors.append(math.pi / 2.0)
        anchors.append(arm_end)
        thetas: list[float] = []
        arm_span = arm_end - arm_start
        for lo, hi in zip(anchors, anchors[1:]):
            count = max(1, int(round(arm_samples * (hi - lo) / arm_span)))
            thetas.extend(lo + (hi - lo) * index / count
                          for index in range(count))
        thetas.append(arm_end)
        if mirror:
            thetas = [2.0 * math.pi - theta for theta in thetas]
        arm_path = [_wrist_strap_point(geometry, theta) for theta in thetas]
        arm_sections = [_wrist_strap_section(geometry, theta)
                        for theta in thetas]
        arm_meshes.append(M.sweep_sections(
            arm_path, arm_sections, "strap_arm", corner_segments=corner_steps))
    band = M.merge(arm_meshes, "strap")
    vantara_leather = _is_vantara(spec) and material_name == "leather"
    band_color = "#0e452c" if vantara_leather else (
        "#3f4b3a" if material_name == "nato" else (
            "#b7bec6" if material_name == "steel bracelet" else color))
    band_finish = "satin" if vantara_leather else (
        "brushed" if material_name in ("nato", "steel bracelet") else "matte")
    band_texture = "scales" if vantara_leather else (
        "weave" if material_name == "nato" else (
            "grain" if material_name in ("leather", "rubber") else None))
    _styled(band, "strap", band_color, "strap", key, band_finish, band_texture)
    if vantara_leather:
        # The scales follow the strap's visible XY surface, not the cylindrical
        # atan2 projection (which collapses to a stripe along the 12/6 arms).
        band.meta["uv_projection"] = "planar"
    parts.append(band)
    if vantara_leather:
        parts += _vantara_strap_details(spec, geometry, quality)

    def add_section_part(name: str, fractions, width_delta: float,
                         height_delta: float, part_color: str,
                         part_material: str, finish: str) -> None:
        # Accessories are positioned on the analytic arc, not on a quality
        # dependent sample index.  Only the number of intermediate samples
        # changes with the preset.
        samples = max(3, int(round(8 * _QUALITY[_quality_name(quality)])))
        start, end = fractions
        thetas = [_wrist_strap_theta(
            geometry, start + (end - start) * index / (samples - 1))
                  for index in range(samples)]
        sub_path = [_wrist_strap_point(geometry, theta) for theta in thetas]
        sub_sections = []
        for theta in thetas:
            width, height, corner = _wrist_strap_section(geometry, theta)
            sub_sections.append((
                width + width_delta, height + height_delta,
                min(0.8, corner + max(0.0, width_delta) * 0.3)))
        mesh = M.sweep_sections(sub_path, sub_sections, name,
                                corner_segments=corner_steps)
        _styled(mesh, name, part_color, "strap", part_material, finish)
        parts.append(mesh)

    if material_name == "steel bracelet":
        # Separate end links bridge the first and last band sections to the
        # spring bars.  They are real swept meshes, not a texture or a drawn
        # seam, but the bracelet is still a band plus links rather than a
        # single-piece integrated solid.
        add_section_part("end_link", (0.0, 0.055), 1.2, 0.5,
                         "#b7bec6", "steel", "brushed")
        link_count = 9 if _quality_name(quality) != "low" else 5
        arm_max = 0.5 * arm_reach
        for link in range(link_count):
            half = link_count // 2
            slot = link if link < half else link - half
            local = 0.03 + (arm_max - 0.05) * slot / max(1, half - 1)
            fraction = local if link < half else 1.0 - local
            add_section_part("strap_link", (fraction - 0.012, fraction + 0.012),
                             0.8, 0.5, "#c3c9d0", "steel", "brushed")
        add_section_part("end_link", (0.945, 1.0), 1.2, 0.5,
                         "#b7bec6", "steel", "brushed")
    elif not vantara_leather:
        for fraction in (0.08, 0.92):
            add_section_part("strap_keeper", (fraction - 0.015, fraction + 0.015),
                             1.6, 0.6, band_color, key, band_finish)

    if material_name in ("leather", "rubber") and not vantara_leather:
        for fraction in (0.12, 0.15, 0.18):
            theta = _wrist_strap_theta(geometry, fraction)
            width_axis, tangent, normal = _wrist_strap_frame(geometry, theta)
            point = _wrist_strap_point(geometry, theta)
            centre = tuple(point[axis] + normal[axis] * (thickness / 2.0 + 0.01)
                           for axis in range(3))
            hole = M.disc(0.34, 0.0, 0.08, segments=_seg(14, quality))
            _place_on_frame(hole, centre, width_axis, tangent, normal)
            _styled(hole, "strap_hole", "#14171c", "strap", "rubber", "matte")
            parts.append(hole)

        theta = _wrist_strap_theta(geometry, 0.205)
        width_axis, tangent, normal = _wrist_strap_frame(geometry, theta)
        point = _wrist_strap_point(geometry, theta)
        centre = tuple(point[axis] + normal[axis] * (thickness / 2.0 + 0.30)
                       for axis in range(3))
        buckle = M.tube(2.0, 2.7, 0.0, 0.55, segments=_seg(24, quality))
        _place_on_frame(buckle, centre, width_axis, tangent, normal)
        _styled(buckle, "buckle", "#c9ced6", "strap", "steel", "polished")
        parts.append(buckle)
    return parts


# ---------------------------------------------------------------------------
def build_scene(spec: Spec, quality: str = "high") -> dict:
    """Parts plus a tree, mass roll-up and viewer payload.

    ``quality`` is a rendering/performance hint for the mesh builders.  It does
    not alter the spec, the solved dimensions or the verification report.
    """
    quality = _quality_name(quality)
    parts = build_parts(spec, quality)
    tree: dict[str, list[str]] = {}
    masses = {}
    for p in parts:
        role = p.role
        group = {"case": "Case", "dial": "Dial", "hand": "Hands",
                 "movement": "Movement", "complication": "Complications",
                 "crystal": "Crystal", "gasket": "Case", "strap": "Strap",
                 "custom": "Custom Parts"}.get(
                     role, "Other")
        tree.setdefault(group, []).append(p.name)
        density = DENSITY.get(p.material, materials.density(p.material))
        masses[p.name] = round(p.volume() * density / 1000.0, 3)
    return {
        "parts": parts,
        "tree": tree,
        "mass_g": round(sum(masses.values()), 2),
        "part_masses_g": masses,
        "triangles": sum(len(p.faces) for p in parts),
        "bounds": _assembly_bounds(parts),
        "quality": quality,
    }


def _assembly_bounds(parts) -> dict:
    if not parts:
        return {"min": [0, 0, 0], "max": [0, 0, 0], "size": [0, 0, 0]}
    mins = [min(p.bounds()["min"][i] for p in parts) for i in range(3)]
    maxs = [max(p.bounds()["max"][i] for p in parts) for i in range(3)]
    return {"min": [round(v, 2) for v in mins], "max": [round(v, 2) for v in maxs],
            "size": [round(maxs[i] - mins[i], 2) for i in range(3)]}
