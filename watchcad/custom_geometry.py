"""Typed, validated parametric geometry authored at runtime.

This module is the *structured* CAD authoring layer.  An agent never writes raw
mesh bytes or Python: it writes a small JSON part record into the canonical
``custom.parts`` document.  A part record names one of a fixed set of
deterministic primitives, its placement, material and optional presentation
motion.  The mesh builder is a pure function of those records, so any authored
part is reviewable, patchable, undoable and exported through the same path as a
starter part.

Every produced mesh is a presentation-grade triangulation.  There is no boolean
kernel, tolerance model, feature tree or manufacturing certification here.  The
records are honest about that: they carry provenance and an explicit note.
"""

from __future__ import annotations

import copy
import hashlib
import math
import re
from typing import Any

from . import gears, materials, mesh as M

SCHEMA_VERSION = 1
MAX_PARTS = 200
MAX_COPIES = 64
MAX_POINTS = 256

PRIMITIVES = (
    "box", "disc", "chamfered_disc", "tube", "frustum", "dome", "lens",
    "sphere", "torus", "arc_ring", "knurled_disc", "perforated_disc",
    "extrude", "revolve", "rounded_slab", "sweep_ribbon", "gear",
)

ROLES = ("custom", "complication", "dial", "hand", "movement", "case",
         "crystal", "gasket")
MOTION_KINDS = ("static", "rotate", "oscillate", "translate")
FINISHES = ("brushed", "polished", "satin", "matte", "bead-blasted",
            "lacquered")
TEXTURES = ("none", "brushed", "radial", "guilloche", "grain", "weave")
PROVENANCE_TAGS = ("user", "agent", "inferred", "sourced", "visual_only")

# Stack keys that a part may anchor to instead of using a hard-coded Z value.
STACK_ANCHORS = frozenset({
    "caseback_mm", "movement_mm", "complications_mm", "dial_mm", "hands_mm",
    "crystal_mm", "clearances_mm", "required_case_thickness_mm",
    "available_case_thickness_mm", "margin_mm", "radial_margin_mm",
    "z_caseback_top", "z_plate_top", "z_movement_top", "z_complications_top",
    "z_dial_bottom", "z_dial_top", "z_hands_bottom", "z_hands_top",
    "z_crystal_bottom", "z_case_top", "z_crown_axis",
    "movement_to_dial_gap_mm",
})

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# Required parameter names by primitive.  Every primitive also accepts the
# optional `segments` parameter, capped for viewport safety.
REQUIRED: dict[str, tuple[str, ...]] = {
    "box": ("size_mm",),
    "disc": ("radius_mm", "height_mm"),
    "chamfered_disc": ("radius_mm", "height_mm"),
    "tube": ("inner_radius_mm", "outer_radius_mm", "height_mm"),
    "frustum": ("r0_mm", "r1_mm", "height_mm"),
    "dome": ("radius_mm", "height_mm"),
    "lens": ("radius_mm", "height_mm"),
    "sphere": ("radius_mm",),
    "torus": ("radius_mm", "wire_mm"),
    "arc_ring": ("inner_radius_mm", "outer_radius_mm", "height_mm"),
    "knurled_disc": ("radius_mm", "height_mm"),
    "perforated_disc": ("radius_mm", "height_mm"),
    "extrude": ("points", "height_mm"),
    "revolve": ("profile",),
    "rounded_slab": ("width_mm", "length_mm", "height_mm", "corner_radius_mm"),
    "sweep_ribbon": ("path", "width_mm", "height_mm"),
    "gear": ("module_mm", "teeth"),
}

# Optional parameters accepted in addition to the required ones and `segments`.
OPTIONAL: dict[str, tuple[str, ...]] = {
    "chamfered_disc": ("chamfer_mm",),
    "lens": ("edge_mm",),
    "arc_ring": ("start_deg", "end_deg"),
    "knurled_disc": ("teeth", "depth_mm"),
    "perforated_disc": ("holes", "hole_segments"),
    "revolve": ("closed",),
    "gear": ("height_mm", "rotation_deg"),
}

_POSITIVE = frozenset({
    "radius_mm", "height_mm", "outer_radius_mm", "r0_mm", "r1_mm",
    "wire_mm", "width_mm", "length_mm", "corner_radius_mm", "module_mm",
    "depth_mm", "edge_mm", "chamfer_mm",
})
_NONNEGATIVE = frozenset({"inner_radius_mm", "start_deg", "end_deg"})


class CustomGeometryError(ValueError):
    """A part record cannot produce a bounded, deterministic mesh."""


def _number(value: Any, label: str, *, minimum: float | None = None,
            maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CustomGeometryError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise CustomGeometryError(f"{label} must be finite")
    if minimum is not None and number < minimum:
        raise CustomGeometryError(f"{label} must be at least {minimum}")
    if maximum is not None and number > maximum:
        raise CustomGeometryError(f"{label} must be at most {maximum}")
    return number


def _vector(value: Any, label: str, length: int, *, bounds: float = 100.0) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise CustomGeometryError(f"{label} must be a list of {length} numbers")
    return [_number(item, f"{label}[{index}]", minimum=-bounds, maximum=bounds)
            for index, item in enumerate(value)]


def _points(value: Any, label: str, length: int, *, dimensions: int = 2) -> list[list[float]]:
    if not isinstance(value, (list, tuple)) or not 2 <= len(value) <= MAX_POINTS:
        raise CustomGeometryError(f"{label} must contain 2..{MAX_POINTS} points")
    return [_vector(point, f"{label}[{index}]", dimensions) for index, point in enumerate(value)]


def _parameters(raw: Any, primitive: str) -> dict:
    if not isinstance(raw, dict):
        raise CustomGeometryError("parameters must be an object")
    keys = REQUIRED[primitive]
    missing = [key for key in keys if key not in raw]
    if missing:
        raise CustomGeometryError("missing parameter(s): " + ", ".join(missing))
    allowed = set(keys) | set(OPTIONAL.get(primitive, ())) | {"segments"}
    unknown = [key for key in raw if key not in allowed]
    if unknown:
        raise CustomGeometryError("unknown parameter(s): " + ", ".join(sorted(unknown)))
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "points":
            out[key] = _points(value, "parameters.points", 2)
            continue
        if key == "path":
            out[key] = _points(value, "parameters.path", 2)
            continue
        if key == "profile":
            out[key] = _points(value, "parameters.profile", 2)
            continue
        if key == "size_mm":
            out[key] = _vector(value, "parameters.size_mm", 3)
            continue
        if key == "teeth":
            out[key] = int(_number(value, "parameters.teeth", minimum=6, maximum=360))
            continue
        if key == "segments":
            out[key] = int(_number(value, "parameters.segments", minimum=8,
                                   maximum=256))
            continue
        if key == "hole_segments":
            out[key] = int(_number(value, "parameters.hole_segments", minimum=8,
                                   maximum=64))
            continue
        if key == "rotation_deg":
            out[key] = _number(value, "parameters.rotation_deg", minimum=-360,
                               maximum=360)
            continue
        if key == "closed":
            if not isinstance(value, bool):
                raise CustomGeometryError("parameters.closed must be a boolean")
            out[key] = value
            continue
        if key == "holes":
            if not isinstance(value, list) or len(value) > 64:
                raise CustomGeometryError("parameters.holes must contain at most 64 holes")
            holes = []
            for index, row in enumerate(value):
                hole = _vector(row, f"parameters.holes[{index}]", 3)
                if hole[2] <= 0:
                    raise CustomGeometryError("hole radius must be positive")
                holes.append(hole)
            out[key] = holes
            continue
        limit = 360.0 if key.endswith("_deg") else 100.0
        minimum = 0.0 if key in _NONNEGATIVE or key in _POSITIVE else -limit
        maximum = limit if key.endswith("_deg") else 100.0
        number = _number(value, f"parameters.{key}", minimum=minimum,
                         maximum=maximum)
        if key in _POSITIVE and number <= 0:
            raise CustomGeometryError(f"parameters.{key} must be positive")
        out[key] = number
    if primitive in ("tube", "arc_ring") and out.get("inner_radius_mm", 0) >= out.get(
            "outer_radius_mm", 0):
        raise CustomGeometryError("inner radius must be smaller than outer radius")
    if primitive == "frustum" and (out["r0_mm"] <= 0 or out["r1_mm"] <= 0):
        raise CustomGeometryError("frustum radii must be positive")
    if primitive == "box" and any(size <= 0 for size in out["size_mm"]):
        raise CustomGeometryError("box dimensions must be positive")
    if primitive == "sweep_ribbon" and len(out["path"]) < 2:
        raise CustomGeometryError("a sweep path needs at least two points")
    if primitive == "revolve" and len(out["profile"]) < 3:
        raise CustomGeometryError("a revolution profile needs at least three points")
    if primitive == "arc_ring" and out.get("end_deg", 360.0) <= out.get("start_deg", 0.0):
        raise CustomGeometryError("arc end_deg must be greater than start_deg")
    if primitive == "rounded_slab":
        if out["corner_radius_mm"] >= min(out["width_mm"], out["length_mm"]) / 2:
            raise CustomGeometryError("corner radius must be smaller than half the slab footprint")
    if primitive == "perforated_disc":
        out.setdefault("holes", [])
        for index, (hx, hy, hr) in enumerate(out["holes"]):
            if math.hypot(hx, hy) + hr >= out["radius_mm"]:
                raise CustomGeometryError(
                    f"parameters.holes[{index}] extends beyond the disc radius")
    if primitive == "chamfered_disc":
        out.setdefault("chamfer_mm", 0.12)
        if out["chamfer_mm"] >= min(out["radius_mm"], out["height_mm"]) / 2:
            raise CustomGeometryError("chamfer must be smaller than half the disc radius and height")
    if primitive == "knurled_disc" and "teeth" not in out:
        out["teeth"] = 36
    if primitive == "knurled_disc" and "depth_mm" not in out:
        out["depth_mm"] = 0.25
    if primitive == "lens" and "edge_mm" not in out:
        out["edge_mm"] = min(0.12, out["height_mm"] * 0.5)
    if primitive == "gear" and "height_mm" not in out:
        out["height_mm"] = 0.5
    return out


def _motion(raw: Any) -> dict:
    if raw is None:
        return {"kind": "static", "axis": [0.0, 0.0, 1.0],
                "rate_deg_s": 0.0, "amplitude_deg": 0.0,
                "frequency_hz": 0.0, "phase_deg": 0.0}
    if not isinstance(raw, dict):
        raise CustomGeometryError("motion must be an object")
    kind = str(raw.get("kind", "static"))
    if kind not in MOTION_KINDS:
        raise CustomGeometryError(f"unsupported motion kind {kind!r}")
    axis = _vector(raw.get("axis", [0.0, 0.0, 1.0]), "motion.axis", 3, bounds=1.0)
    norm = math.sqrt(sum(value * value for value in axis))
    if kind != "static" and norm < 0.5:
        raise CustomGeometryError("motion.axis must not be zero")
    if norm > 1e-9:
        axis = [round(value / norm, 6) for value in axis]
    limit = 10000.0
    return {
        "kind": kind,
        "axis": axis,
        "rate_deg_s": _number(raw.get("rate_deg_s", 0.0), "motion.rate_deg_s",
                              minimum=-limit, maximum=limit),
        "amplitude_deg": _number(raw.get("amplitude_deg", 0.0),
                                 "motion.amplitude_deg",
                                 minimum=-500.0, maximum=500.0),
        "frequency_hz": _number(raw.get("frequency_hz", 0.0),
                                "motion.frequency_hz", minimum=0.0, maximum=100.0),
        "phase_deg": _number(raw.get("phase_deg", 0.0), "motion.phase_deg",
                             minimum=-720.0, maximum=720.0),
    }


def normalise_part(raw: Any, *, index: int | None = None) -> dict:
    """Validate and canonicalise one authored part record."""
    if not isinstance(raw, dict):
        raise CustomGeometryError("every custom part must be an object")
    part_id = str(raw.get("id", "") or "").strip().lower()
    if not _ID_RE.match(part_id):
        raise CustomGeometryError(
            f"part id {part_id!r} must be 2..64 lowercase letters, digits, '-' or '_'")
    primitive = str(raw.get("primitive", "") or "").strip().lower()
    if primitive not in PRIMITIVES:
        raise CustomGeometryError(f"unsupported primitive {primitive!r}")
    role = str(raw.get("role", "custom") or "custom").strip().lower()
    if role not in ROLES:
        raise CustomGeometryError(f"unsupported part role {role!r}")
    material = str(raw.get("material", "steel") or "steel").strip().lower()
    if material not in materials.MATERIALS:
        raise CustomGeometryError(f"unknown presentation material {material!r}")
    color = str(raw.get("color", "") or "")
    if color and not _HEX_RE.match(color):
        raise CustomGeometryError(f"color {color!r} must be a #rrggbb hex value")
    if not color:
        color = getattr(materials.MATERIALS[material], "color", "#b9c2cc")
    finish = str(raw.get("finish", "brushed") or "brushed").strip().lower()
    if finish not in FINISHES:
        raise CustomGeometryError(f"unsupported finish {finish!r}")
    texture = str(raw.get("texture", "none") or "none").strip().lower()
    if texture not in TEXTURES:
        raise CustomGeometryError(f"unsupported texture {texture!r}")
    tag = str(raw.get("provenance_tag", "agent") or "agent").strip().lower()
    if tag not in PROVENANCE_TAGS:
        raise CustomGeometryError(f"unsupported provenance tag {tag!r}")
    anchor = raw.get("z_anchor", None)
    if isinstance(anchor, str) and anchor not in STACK_ANCHORS:
        raise CustomGeometryError(f"unknown z_anchor {anchor!r}")
    if anchor is not None and not isinstance(anchor, str):
        _number(anchor, "z_anchor", minimum=-100.0, maximum=100.0)
    xy_scale = raw.get("xy_scale", None)
    if xy_scale is not None:
        if not isinstance(xy_scale, dict):
            raise CustomGeometryError("xy_scale must be an object")
        field = str(xy_scale.get("field", "") or "")
        if "." not in field or not all(part.isidentifier() for part in field.split(".")):
            raise CustomGeometryError("xy_scale.field must be a dotted spec path")
        reference = _number(xy_scale.get("reference", 1.0),
                            "xy_scale.reference", minimum=1e-6, maximum=1000.0)
        xy_scale = {"field": field, "reference": reference}
    out = {
        "id": part_id,
        "label": str(raw.get("label", part_id.replace("_", " ").title()) or part_id),
        "primitive": primitive,
        "role": role,
        "material": material,
        "color": color,
        "finish": finish,
        "texture": texture,
        "position_mm": _vector(raw.get("position_mm", [0.0, 0.0, 0.0]),
                               "position_mm", 3),
        "rotation_deg": _vector(raw.get("rotation_deg", [0.0, 0.0, 0.0]),
                                "rotation_deg", 3, bounds=720.0),
        "scale": _vector(raw.get("scale", [1.0, 1.0, 1.0]), "scale", 3,
                         bounds=10.0),
        "parameters": _parameters(raw.get("parameters"), primitive),
        "motion": _motion(raw.get("motion")),
        "z_anchor": anchor,
        "z_offset_mm": _number(raw.get("z_offset_mm", 0.0), "z_offset_mm",
                               minimum=-100.0, maximum=100.0),
        "xy_scale": xy_scale,
        "enclosure": str(raw.get("enclosure", "") or "") or None,
        "provenance_tag": tag,
        "note": str(raw.get("note", "") or "")[:400],
        "schema_version": int(raw.get("schema_version", SCHEMA_VERSION) or SCHEMA_VERSION),
    }
    if any(value <= 0 for value in out["scale"]):
        raise CustomGeometryError("scale components must be positive")
    if index is not None and out["id"] != str(index):
        raise CustomGeometryError(f"part key {index!r} does not match id {part_id!r}")
    return out


def validate_parts(parts: Any) -> list[dict]:
    """Return spec-style issues for the complete authored part dictionary."""
    if parts is None:
        parts = {}
    if not isinstance(parts, dict):
        return [{"level": "error", "path": "custom.parts",
                 "message": "custom.parts must be an object keyed by part id"}]
    issues: list[dict] = []
    if len(parts) > MAX_PARTS:
        issues.append({"level": "error", "path": "custom.parts",
                       "message": f"at most {MAX_PARTS} authored parts are allowed"})
    seen: set[str] = set()
    for key, raw in parts.items():
        path = f"custom.parts.{key}"
        try:
            part = normalise_part(raw, index=str(key))
        except CustomGeometryError as exc:
            issues.append({"level": "error", "path": path, "message": str(exc)})
            continue
        if part["id"] in seen:
            issues.append({"level": "error", "path": path,
                           "message": f"duplicate part id {part['id']!r}"})
        seen.add(part["id"])
        if part["role"] == "custom" and not part["note"]:
            issues.append({"level": "warning", "path": path + ".note",
                           "message": "authored parts should carry a provenance note"})
    return issues


def _segments(part: dict, quality: str) -> int:
    base = int(part["parameters"].get("segments", 48))
    factor = {"low": 0.5, "medium": 0.75, "high": 1.0}.get(quality, 1.0)
    return max(8, min(256, int(round(base * factor))))


def _scale_xyz(mesh: M.Mesh, sx: float, sy: float, sz: float) -> M.Mesh:
    mesh.verts = [(x * sx, y * sy, z * sz) for x, y, z in mesh.verts]
    mesh.normals = None
    return mesh


def _primitive_mesh(part: dict, quality: str) -> M.Mesh:
    p = part["parameters"]
    primitive = part["primitive"]
    seg = _segments(part, quality)
    name = part["id"]
    if primitive == "box":
        sx, sy, sz = p["size_mm"]
        return M.box(-sx / 2, -sy / 2, 0.0, sx / 2, sy / 2, sz)
    if primitive == "disc":
        return M.disc(p["radius_mm"], 0.0, p["height_mm"], seg)
    if primitive == "chamfered_disc":
        return M.chamfered_disc(p["radius_mm"], 0.0, p["height_mm"],
                                p.get("chamfer_mm", 0.12), seg)
    if primitive == "tube":
        return M.tube(p["inner_radius_mm"], p["outer_radius_mm"],
                      0.0, p["height_mm"], seg)
    if primitive == "frustum":
        return M.frustum(p["r0_mm"], p["r1_mm"], 0.0, p["height_mm"], seg)
    if primitive == "dome":
        return M.dome(p["radius_mm"], 0.0, p["height_mm"], seg)
    if primitive == "lens":
        return M.lens(p["radius_mm"], 0.0, p["height_mm"],
                      p.get("edge_mm", 0.12), seg)
    if primitive == "sphere":
        r = p["radius_mm"]
        profile = []
        for index in range(9):
            angle = -math.pi / 2 + math.pi * index / 8
            profile.append((r * math.cos(angle), r * math.sin(angle)))
        return M.revolve(profile, seg, closed=False)
    if primitive == "torus":
        return M.torus(p["radius_mm"], p["wire_mm"], p["wire_mm"],
                       seg, max(6, min(24, seg // 4)))
    if primitive == "arc_ring":
        return M.arc_ring(p["inner_radius_mm"], p["outer_radius_mm"],
                          0.0, p["height_mm"], p.get("start_deg", 0.0),
                          p.get("end_deg", 360.0), seg)
    if primitive == "knurled_disc":
        return M.knurled_disc(p["radius_mm"], 0.0, p["height_mm"],
                              p.get("teeth", 36), p.get("depth_mm", 0.25), seg)
    if primitive == "perforated_disc":
        return M.perforated_disc(
            p["radius_mm"], [tuple(hole) for hole in p.get("holes", [])],
            0.0, p["height_mm"], seg, p.get("hole_segments", 20), name)
    if primitive == "extrude":
        return M.extrude([tuple(point) for point in p["points"]],
                         0.0, p["height_mm"], name)
    if primitive == "revolve":
        return M.revolve([tuple(point) for point in p["profile"]], seg,
                         closed=bool(p.get("closed", True)))
    if primitive == "rounded_slab":
        return M.rounded_slab(p["width_mm"], p["length_mm"], p["height_mm"],
                              p["corner_radius_mm"], max(6, seg // 6), name)
    if primitive == "sweep_ribbon":
        return M.sweep_ribbon([tuple(point) for point in p["path"]],
                              p["width_mm"], 0.0, p["height_mm"], name)
    if primitive == "gear":
        poly, info = gears.profile_polygon(
            int(p["teeth"]), float(p["module_mm"]),
            math.radians(float(p.get("rotation_deg", 0.0))))
        mesh = M.extrude(poly, 0.0, float(p["height_mm"]), name)
        mesh.meta["gear"] = {"teeth": int(p["teeth"]),
                             "module_mm": float(p["module_mm"]),
                             "pitch_radius_mm": round(float(info["pitch_radius"]), 4)
                             if "pitch_radius" in info else None}
        return mesh
    raise CustomGeometryError(f"unsupported primitive {primitive!r}")


def _resolved_position(part: dict, spec, stack: dict) -> list[float]:
    position = list(part["position_mm"])
    anchor = part.get("z_anchor")
    if isinstance(anchor, str):
        position[2] = float(stack.get(anchor, 0.0)) + float(part["z_offset_mm"])
    elif anchor is not None:
        position[2] = float(anchor) + float(part["z_offset_mm"])
    xy_scale = part.get("xy_scale")
    if xy_scale:
        current = spec.get(xy_scale["field"])
        if isinstance(current, (int, float)) and not isinstance(current, bool):
            factor = float(current) / float(xy_scale["reference"])
            position[0] *= factor
            position[1] *= factor
    return position


def build_parts(spec, quality: str = "high") -> list[M.Mesh]:
    """Build every authored part from the canonical document."""
    raw_parts = spec.get("custom.parts") or {}
    if not raw_parts:
        return []
    stack = spec.get("derived.stack") or {}
    built: list[M.Mesh] = []
    for key, raw in raw_parts.items():
        part = normalise_part(raw, index=str(key))
        mesh = _primitive_mesh(part, quality)
        mesh.name = part["id"]
        mesh.color = part["color"]
        mesh.role = part["role"]
        mesh.material = part["material"]
        sx, sy, sz = part["scale"]
        _scale_xyz(mesh, sx, sy, sz)
        for axis, degrees in zip(("x", "y", "z"), part["rotation_deg"]):
            if degrees:
                mesh.rotated(axis, degrees)
        x, y, z = _resolved_position(part, spec, stack)
        mesh.translated(x, y, z)
        motion = part["motion"]
        box = mesh.bounds()
        centre = [(box["min"][i] + box["max"][i]) / 2 for i in range(3)]
        mesh.meta.update({
            "custom_part": True,
            "custom_id": part["id"],
            "custom_primitive": part["primitive"],
            "provenance_tag": part["provenance_tag"],
            "material_key": part["material"],
            "finish": part["finish"],
            "texture": part["texture"],
            "role_group": part["role"],
            "authored_parameters": copy.deepcopy(part["parameters"]),
            "authored_position_mm": [round(value, 4) for value in (x, y, z)],
            "authored_scale": [round(float(value), 6) for value in part["scale"]],
            "authored_rotation_deg": [round(float(value), 6)
                                      for value in part["rotation_deg"]],
            "note": part["note"],
        })
        if part["enclosure"]:
            mesh.meta["enclosure"] = part["enclosure"]
        if motion["kind"] != "static":
            mesh.meta["motion"] = {
                "kind": motion["kind"],
                "axis": motion["axis"],
                "rate_deg_s": motion["rate_deg_s"],
                "phase_deg": motion["phase_deg"],
                "amplitude_deg": motion["amplitude_deg"],
                "frequency_hz": motion["frequency_hz"],
                # A authored rotation uses the watch axis; the centre is kept
                # for the glTF extras schema even though the viewer rotates the
                # node about its own origin.
                "center_mm": [round(value, 4) for value in centre],
                "status": "inferred",
                "note": part["note"] or "authored presentation motion; not factory timing",
            }
        built.append(mesh)
    return built


def describe_parts(spec, scene: dict | None = None) -> list[dict]:
    """Read-only part catalogue plus measured scene bounds where available."""
    raw_parts = spec.get("custom.parts") or {}
    by_name: dict[str, Any] = {}
    for part in (scene or {}).get("parts", []):
        if getattr(part, "meta", {}).get("custom_part"):
            by_name[part.meta["custom_id"]] = part
    rows = []
    for key, raw in raw_parts.items():
        try:
            part = normalise_part(raw, index=str(key))
        except CustomGeometryError as exc:
            rows.append({"id": str(key), "error": str(exc)})
            continue
        mesh = by_name.get(part["id"])
        rows.append({
            "id": part["id"],
            "label": part["label"],
            "primitive": part["primitive"],
            "role": part["role"],
            "material": part["material"],
            "motion": part["motion"]["kind"],
            "z_anchor": part["z_anchor"],
            "provenance": part["provenance_tag"],
            "bounds": mesh.bounds() if mesh is not None else None,
            "triangles": len(mesh.faces) if mesh is not None else 0,
        })
    return rows


# ---------------------------------------------------------------------------
# Conversational authoring helpers
# ---------------------------------------------------------------------------
_PRIMITIVE_WORDS = (
    ("sphere", ("sphere", "orb", "ball", "planet", "sun", "moon", "globe")),
    ("gear", ("gear", "wheel", "pinion")),
    ("tube", ("ring", "annulus", "collar", "hoop")),
    ("arc_ring", ("arc", "sector", "segment", "arch")),
    ("torus", ("torus", "donut")),
    ("box", ("bar", "bridge", "arm", "rod", "beam", "bracket", "block")),
    ("disc", ("disc", "disk", "plate", "puck")),
)
_COLOR_WORDS = {
    "red": "#8a2630", "blue": "#244a78", "green": "#24563c",
    "gold": "#d8bd6a", "brass": "#c8a24a", "black": "#20242a",
    "white": "#e8e6df", "silver": "#c9ced6", "bronze": "#a8794a",
}
_MATERIAL_WORDS = {
    "gold": "gold", "brass": "brass", "steel": "steel",
    "titanium": "titanium", "ceramic": "ceramic", "copper": "copper",
    "bronze": "bronze", "ruby": "jewel",
}
_ADD = re.compile(r"\b(add|create|insert|place|-model)\b", re.I)
_REMOVE = re.compile(r"\b(remove|delete|drop)\b", re.I)
_PATTERN = re.compile(r"\b(pattern|repeat|array|duplicate|copy)\b", re.I)
_NUMBER_MM = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:mm|millimet(?:er|re)s?)?", re.I)


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug[:48] or "part"


def _first_number(text: str) -> float | None:
    match = _NUMBER_MM.search(text)
    return float(match.group(1)) if match else None


def parse_custom_part_request(text: str) -> dict | None:
    """Derive a bounded, reviewable part record from a natural add request.

    This parser is deliberately narrow.  If the request does not clearly name a
    primitive and a size, it returns ``None`` and the assistant asks a question
    instead of inventing geometry.
    """
    request = str(text or "")
    if not _ADD.search(request):
        return None
    primitive = None
    lowered = request.lower()
    for candidate, words in _PRIMITIVE_WORDS:
        if any(re.search(r"\b" + re.escape(word) + r"\b", lowered) for word in words):
            primitive = candidate
            break
    if primitive is None:
        return None
    size = _first_number(request)
    if size is None or not 0.1 <= size <= 100.0:
        return None
    # A bare size is read as a diameter (the common way a part is requested);
    # an explicit radius is honoured as a radius.  This keeps a one-number
    # request bounded instead of inventing a second dimension.
    radius_word = bool(re.search(r"\bradius\b", lowered))
    diameter = radius_word is False or bool(re.search(r"dia(?:meter)?|across|wide", lowered))
    base = size if radius_word else size / 2.0
    base = min(40.0, max(0.2, base))
    params: dict[str, Any]
    if primitive == "sphere":
        params = {"radius_mm": round(base, 3)}
    elif primitive == "tube":
        params = {"inner_radius_mm": round(base * 0.82, 3),
                  "outer_radius_mm": round(base, 3), "height_mm": 0.4}
    elif primitive == "arc_ring":
        params = {"inner_radius_mm": round(base * 0.82, 3),
                  "outer_radius_mm": round(base, 3), "height_mm": 0.3,
                  "start_deg": 0.0, "end_deg": 300.0}
    elif primitive == "box":
        params = {"size_mm": [round(base, 3), 0.8, 0.35]}
    elif primitive == "gear":
        params = {"module_mm": 0.16, "teeth": 40, "height_mm": 0.45}
    elif primitive == "torus":
        params = {"radius_mm": round(base, 3), "wire_mm": 0.3}
    else:
        params = {"radius_mm": round(base, 3), "height_mm": 0.35}
    position = [0.0, 0.0, 0.0]
    z_anchor = "z_dial_top"
    z_offset = round(-base * 0.5, 4)
    if re.search(r"12\s*o.?clock|top", lowered):
        position = [0.0, base * 0.6, 0.0]
    elif re.search(r"3\s*o.?clock|right", lowered):
        position = [base * 0.6, 0.0, 0.0]
    elif re.search(r"6\s*o.?clock|bottom", lowered):
        position = [0.0, -base * 0.6, 0.0]
    xyz = re.search(r"x\s*=\s*(-?\d+(?:\.\d+)?).*?y\s*=\s*(-?\d+(?:\.\d+)?).*?z\s*=\s*(-?\d+(?:\.\d+)?)", lowered)
    if xyz:
        position = [float(xyz.group(1)), float(xyz.group(2)), 0.0]
        z_anchor = float(xyz.group(3))
        z_offset = 0.0
    label_match = re.search(r"(?:called|named)\s+[\"']?([a-z0-9 _-]{2,40})", lowered)
    quoted = re.search(r"[\"']([^\"']{2,40})[\"']", request)
    label = (quoted.group(1) if quoted else
             label_match.group(1) if label_match else primitive)
    material = next((value for word, value in _MATERIAL_WORDS.items()
                     if re.search(r"\b" + word + r"\b", lowered)), "brass")
    color = next((value for word, value in _COLOR_WORDS.items()
                  if re.search(r"\b" + word + r"\b", lowered)), None)
    motion = {"kind": "static"}
    if re.search(r"rotat|spin|orbit|carrier", lowered):
        rate = 6.0 if "minute" in lowered else 12.0
        motion = {"kind": "rotate", "axis": [0.0, 0.0, 1.0],
                  "rate_deg_s": rate}
    elif re.search(r"oscillat|swing|rock", lowered):
        motion = {"kind": "oscillate", "axis": [0.0, 1.0, 0.0],
                  "amplitude_deg": 12.0, "frequency_hz": 0.5}
    part = {
        "id": _slug(label) + "_" + hashlib.sha1(request.encode()).hexdigest()[:4],
        "label": label.strip().title(),
        "primitive": primitive,
        "role": "custom",
        "material": material,
        "color": color or "",
        "finish": "polished" if "polish" in lowered else "brushed",
        "position_mm": position,
        "z_anchor": z_anchor,
        "z_offset_mm": z_offset,
        "parameters": params,
        "motion": motion,
        "provenance_tag": "agent",
        "note": ("Inferred from a conversational request; review dimensions "
                 "before treating them as product data."),
    }
    try:
        return normalise_part(part)
    except CustomGeometryError:
        return None


def parse_pattern_request(text: str, parts: dict) -> dict | None:
    """Derive bounded pattern arguments when a known part is named."""
    request = str(text or "")
    if not _PATTERN.search(request):
        return None
    lowered = request.lower()
    source = None
    for key, raw in (parts or {}).items():
        label = str(raw.get("label", key)).lower()
        if key.lower() in lowered or (len(label) > 2 and label in lowered):
            source = str(key)
            break
    if source is None:
        return None
    count_match = re.search(r"(\d+)\s*(?:times|copies|instances|fold)", lowered)
    count = int(count_match.group(1)) if count_match else 3
    count = max(1, min(MAX_COPIES, count))
    if re.search(r"linear|row|line|along", lowered):
        mode = "linear"
    else:
        mode = "circular"
    radius_match = re.search(r"radius\s*(-?\d+(?:\.\d+)?)", lowered)
    step_match = re.search(r"step\s*(-?\d+(?:\.\d+)?)", lowered)
    return {
        "source": source,
        "copies": count,
        "mode": mode,
        "radius_mm": float(radius_match.group(1)) if radius_match else 12.0,
        "step_mm": float(step_match.group(1)) if step_match else 4.0,
        "prefix": re.sub(r"[^a-z0-9]+", "_", source.lower()).strip("_")[:32],
    }


_UPDATE = re.compile(r"\b(make|change|set|turn|move|rotate|scale|colour|color)\b", re.I)


def parse_custom_update_request(text: str, parts: dict) -> dict | None:
    """Derive bounded field changes for one named authored part.

    This deliberately handles presentation edits only: colour, material,
    finish, placement, radius/height and motion.  If the request is ambiguous it
    returns ``None`` so the assistant asks instead of inventing geometry.
    """
    request = str(text or "")
    if not _UPDATE.search(request):
        return None
    lowered = request.lower()
    source = None
    for key, raw in (parts or {}).items():
        label = str(raw.get("label", key)).lower()
        names = [str(key).lower()]
        if label:
            names.append(label)
        for name in names:
            if len(name) >= 3 and name in lowered:
                if source is None or len(name) > len(source[0]):
                    source = (name, str(key))
    if source is None:
        return None
    part_id = source[1]
    try:
        current = normalise_part(parts[part_id], index=part_id)
    except CustomGeometryError:
        return None
    changes: dict[str, Any] = {}
    color = next((value for word, value in _COLOR_WORDS.items()
                  if re.search(r"\b" + word + r"\b", lowered)), None)
    if color:
        changes["color"] = color
    material = next((value for word, value in _MATERIAL_WORDS.items()
                     if re.search(r"\b" + word + r"\b", lowered)), None)
    if material:
        changes["material"] = material
    finish = next((value for value in FINISHES
                   if re.search(r"\b" + re.escape(value) + r"\b", lowered)), None)
    if finish:
        changes["finish"] = finish
    xyz = re.search(
        r"x\s*=\s*(-?\d+(?:\.\d+)?).*?y\s*=\s*(-?\d+(?:\.\d+)?).*?z\s*=\s*(-?\d+(?:\.\d+)?)",
        lowered)
    if xyz:
        changes["position_mm"] = [float(xyz.group(1)), float(xyz.group(2)),
                                  float(xyz.group(3))]
    radius = re.search(r"radius\s*(?:to|of|=)?\s*(-?\d+(?:\.\d+)?)\s*mm?", lowered)
    if radius and "radius_mm" in current["parameters"]:
        value = float(radius.group(1))
        if 0.1 <= value <= 100:
            changes["parameters"] = {"radius_mm": value}
    height = re.search(r"height\s*(?:to|of|=)?\s*(-?\d+(?:\.\d+)?)\s*mm?", lowered)
    if height and "height_mm" in current["parameters"]:
        value = float(height.group(1))
        if 0.05 <= value <= 100:
            changes.setdefault("parameters", {})["height_mm"] = value
    if re.search(r"rotat|spin|orbit|carrier", lowered):
        changes["motion"] = {"kind": "rotate", "axis": [0.0, 0.0, 1.0],
                             "rate_deg_s": 12.0}
    elif re.search(r"oscillat|swing|rock", lowered):
        changes["motion"] = {"kind": "oscillate", "axis": [0.0, 1.0, 0.0],
                             "amplitude_deg": 12.0, "frequency_hz": 0.5}
    elif re.search(r"static|stop moving|freeze", lowered):
        changes["motion"] = {"kind": "static"}
    return {"id": part_id, "changes": changes} if changes else None


def pattern_parts(parts: dict, args: dict) -> dict[str, dict]:
    """Create bounded copies of an authored part without mutating ``parts``."""
    if not isinstance(parts, dict):
        raise CustomGeometryError("custom.parts must be an object")
    source_id = str(args.get("source", "") or "").strip().lower()
    if source_id not in parts:
        raise CustomGeometryError(f"unknown custom part {source_id!r}")
    source = normalise_part(parts[source_id], index=source_id)
    copies = int(args.get("copies", 3))
    if not 1 <= copies <= MAX_COPIES:
        raise CustomGeometryError(f"copies must be between 1 and {MAX_COPIES}")
    mode = str(args.get("mode", "circular") or "circular").lower()
    if mode not in ("circular", "linear"):
        raise CustomGeometryError("pattern mode must be 'circular' or 'linear'")
    radius = _number(args.get("radius_mm", 12.0), "radius_mm", minimum=0.0,
                     maximum=60.0)
    step = _number(args.get("step_mm", 4.0), "step_mm", minimum=-60.0,
                   maximum=60.0)
    prefix = _slug(str(args.get("prefix") or source_id))
    out: dict[str, dict] = {}
    for index in range(1, copies + 1):
        clone = copy.deepcopy(source)
        clone["id"] = f"{prefix}_copy_{index:02d}"
        clone["label"] = f"{source['label']} {index}"
        position = list(clone["position_mm"])
        if mode == "circular":
            angle = 2.0 * math.pi * index / copies
            position[0] = radius * math.cos(angle)
            position[1] = radius * math.sin(angle)
            rotation = list(clone["rotation_deg"])
            rotation[2] += math.degrees(angle)
            clone["rotation_deg"] = rotation
            if clone["motion"]["kind"] != "static":
                clone["motion"]["phase_deg"] += math.degrees(angle)
        else:
            position[0] += step * index
        clone["position_mm"] = position
        clone["note"] = (source["note"] + " Patterned copy; presentation only.")[:400]
        out[clone["id"]] = normalise_part(clone)
    return out
