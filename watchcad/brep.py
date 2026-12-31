"""Real B-rep parametric CAD built on CadQuery / OpenCascade (OCP).

This is the *editable CAD* path that sits beside the dependency-free mesh
kernel in :mod:`watchcad.mesh`.  Meshes remain the render/STL representation;
this module produces analytic solids, performs real booleans, fillets,
chamfers, shells and holes, records feature dependencies, and writes ISO
10303-21 STEP (AP214 by default, AP242 on request) that is re-imported and
validated with the same kernel that wrote it.

Two sources feed the B-rep assembly:

* authored ``custom.parts`` records are rebuilt exactly from their validated
  primitive parameters (plus scale/rotation/translation);
* generated scene meshes are rebuilt analytically.  A cylindrical/rotational
  mesh becomes a revolved profile, a two-level prism becomes an extruded
  outline, and a gear with tooth metadata becomes a real toothed solid.  When a
  mesh cannot be classified it is rebuilt as its axis-aligned bounding box and
  the report says so; nothing is claimed to be a manufacturable feature tree it
  is not.

Every exported solid carries its source method (``custom``/``gear``/
``revolve``/``prism``/``bounds``) so consumers can audit the fidelity instead of
guessing.  The public entry points are :func:`collect_scene_parts`,
:func:`export_scene`, :func:`read_step` and :func:`self_test`.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import traceback
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import mesh as M

SCHEMA_VERSION = 1
BACKEND = "cadquery"
DEFAULT_SCHEMA = "AP214"
SUPPORTED_SCHEMAS = ("AP214", "AP242")
SCHEMA_FILES = {
    "AP214": "AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }",
    "AP242": "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF { 1 0 10303 242 1 0 0 }",
}
# CadQuery/OCP names for Interface_Static("write.step.schema").
_OCP_SCHEMA = {"AP214": "AP214IS", "AP242": "AP242DIS"}
MAX_SCENE_PARTS = 320
CONVEX_SIMPLIFY_TOL = 1e-4


class BRepError(ValueError):
    """A feature, solid or STEP export could not be produced."""


# ---------------------------------------------------------------------------
# Lazy backend access
# ---------------------------------------------------------------------------

def _cq():
    try:
        import cadquery as cq  # noqa: PLC0415 - optional heavy dependency
    except Exception as exc:  # noqa: BLE001 - optional dependency
        raise BRepError(f"CadQuery is not importable: {type(exc).__name__}: {exc}") from exc
    return cq


def available() -> bool:
    """True when the CadQuery/OCP B-rep kernel can be imported."""
    try:
        _cq()
        return True
    except BRepError:
        return False


def _color(hex_value: str, cq=None):
    cq = cq or _cq()
    text = str(hex_value or "#b9c2cc").lstrip("#")
    if len(text) != 6:
        text = "b9c2cc"
    try:
        r, g, b = (int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        r, g, b = 0.72, 0.76, 0.80
    return cq.Color(r, g, b)


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


# ---------------------------------------------------------------------------
# Typed feature graph (creation, transforms, booleans, fillet/chamfer/shell)
# ---------------------------------------------------------------------------

@dataclass
class Feature:
    """A typed parametric feature record.

    ``inputs`` are feature ids.  Primitive features take no input; boolean and
    modifier features consume their inputs, which is what makes an edit to a
    parent visible in every dependent feature and lets the report validate the
    dependency graph before building anything.
    """

    id: str
    kind: str
    parameters: dict = field(default_factory=dict)
    inputs: list[str] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind,
                "parameters": dict(self.parameters),
                "inputs": list(self.inputs), "note": self.note}


PRIMITIVE_KINDS = frozenset({
    "box", "disc", "tube", "frustum", "sphere", "torus", "extrude",
    "revolve", "rounded_slab", "gear", "prism", "cylinder", "cone",
    "chamfered_disc", "dome", "lens", "arc_ring", "knurled_disc",
    "perforated_disc", "sweep_ribbon", "spring", "loft",
})
BOOLEAN_KINDS = frozenset({"union", "difference", "intersection"})
MODIFIER_KINDS = frozenset({"fillet", "chamfer", "shell", "holes"})


def _require_number(params: dict, key: str, *, positive: bool = True) -> float:
    if key not in params:
        raise BRepError(f"feature parameter {key!r} is required")
    value = _finite(params[key], float("nan"))
    if not math.isfinite(value):
        raise BRepError(f"feature parameter {key!r} must be finite")
    if positive and value <= 0:
        raise BRepError(f"feature parameter {key!r} must be positive")
    return value


def _points(params: dict, key: str, *, minimum: int = 3) -> list[tuple[float, float]]:
    raw = params.get(key)
    if not isinstance(raw, (list, tuple)) or len(raw) < minimum:
        raise BRepError(f"feature parameter {key!r} needs at least {minimum} points")
    out: list[tuple[float, float]] = []
    for index, point in enumerate(raw):
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            raise BRepError(f"{key}[{index}] must be a 2-D point")
        x, y = _finite(point[0], float("nan")), _finite(point[1], float("nan"))
        if not math.isfinite(x) or not math.isfinite(y):
            raise BRepError(f"{key}[{index}] must be finite")
        out.append((x, y))
    return out


def _workplane_for_prism(cq, points, height: float):
    return (cq.Workplane("XY").polyline(points).close()
            .extrude(float(height)))


def _clean_profile(profile: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Snap the axis and remove zero-length edges that break OCC revolve."""
    cleaned: list[tuple[float, float]] = []
    for radius, height in profile:
        radius = 0.0 if abs(float(radius)) < 1e-9 else float(radius)
        height = float(height)
        if not cleaned or math.hypot(radius - cleaned[-1][0],
                                     height - cleaned[-1][1]) > 1e-9:
            cleaned.append((radius, height))
    if len(cleaned) >= 2 and math.hypot(cleaned[0][0] - cleaned[-1][0],
                                        cleaned[0][1] - cleaned[-1][1]) <= 1e-9:
        cleaned.pop()
    return cleaned


def _revolve_profile(cq, profile: list[tuple[float, float]]):
    """Revolve a closed (radius, z) loop about the world Z axis.

    The ``XZ`` workplane maps local y to world z, and CadQuery's revolve axis
    is local, so ``(0, 1, 0)`` sweeps the profile around the vertical axis.
    """
    points = _clean_profile(profile)
    if len(points) < 3:
        raise BRepError("revolve profile needs at least three distinct points")
    return (cq.Workplane("XZ").polyline(points).close()
            .revolve(360.0, (0, 0, 0), (0, 1, 0)))


def _circle_polygon(radius: float, count: int, *,
                    start_deg: float = 0.0,
                    end_deg: float = 360.0) -> list[tuple[float, float]]:
    count = max(8, min(512, int(count)))
    degrees = end_deg - start_deg
    if degrees <= 0:
        degrees += 360.0
    return [
        (radius * math.cos(math.radians(start_deg + degrees * i / count)),
         radius * math.sin(math.radians(start_deg + degrees * i / count)))
        for i in range(count)
    ]


def _capsule_outline(length: float, width: float, radius: float,
                     segments: int = 10) -> list[tuple[float, float]]:
    r = max(1e-4, min(radius, width / 2.0))
    half = max(1e-4, length / 2.0 - r)
    seg = max(3, int(segments))
    points: list[tuple[float, float]] = []
    for i in range(seg + 1):
        a = -math.pi / 2 + math.pi * i / seg
        points.append((half + r * math.cos(a), r * math.sin(a)))
    for i in range(seg + 1):
        a = math.pi / 2 + math.pi * i / seg
        points.append((-half + r * math.cos(a), r * math.sin(a)))
    if r > 0 and abs(width / 2.0 - r) > 1e-9:
        points = [(x, y * (width / 2.0) / r) for x, y in points]
    cleaned: list[tuple[float, float]] = []
    for point in points:
        if not cleaned or math.hypot(point[0] - cleaned[-1][0],
                                     point[1] - cleaned[-1][1]) > 1e-9:
            cleaned.append(point)
    return cleaned


def _ribbon_outline(path: list[tuple[float, float]], width: float) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for x, y in path:
        if not points or math.hypot(x - points[-1][0], y - points[-1][1]) > 1e-9:
            points.append((x, y))
    if len(points) < 2:
        raise BRepError("sweep_ribbon path needs at least two distinct points")
    half = max(1e-4, float(width)) / 2.0
    left: list[tuple[float, float]] = []
    right: list[tuple[float, float]] = []
    for i, (x, y) in enumerate(points):
        prev = points[max(0, i - 1)]
        nxt = points[min(len(points) - 1, i + 1)]
        dx, dy = nxt[0] - prev[0], nxt[1] - prev[1]
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length * half, dx / length * half
        left.append((x + nx, y + ny))
        right.append((x - nx, y - ny))
    return left + list(reversed(right))


def _loft_primitive(cq, params: dict):
    """Loft a stack of equal-vertex-count sections along the Z axis.

    Each section is either a circle ``{z_mm, radius_mm}`` or a polygon
    ``{z_mm, points}``.  This is the kernel capability a case band, a tapered
    lug/end-link or a variable-width bracelet link needs: the primitive mesh
    kernel can only sweep constant cross-sections, so authored B-rep features
    use this instead.  Every section must carry the same vertex count so the
    lofted faces stay deterministic and never twist.
    """
    raw = params.get("sections")
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        raise BRepError("loft.sections needs at least two section objects")
    if len(raw) > 64:
        raise BRepError("loft.sections is limited to 64 sections")
    segments = max(8, min(256, int(_finite(params.get("segments"), 48))))
    rows: list[tuple[float, list[tuple[float, float]]]] = []
    for index, section in enumerate(raw):
        if not isinstance(section, dict):
            raise BRepError(f"loft.sections[{index}] must be an object")
        z = _finite(section.get("z_mm"), float("nan"))
        if not math.isfinite(z):
            raise BRepError(f"loft.sections[{index}].z_mm must be finite")
        rotation = math.radians(_finite(section.get("rotation_deg"), 0.0))
        points: list[tuple[float, float]]
        if section.get("points") is not None:
            points = _points(section, "points")
        else:
            radius = _require_number(section, "radius_mm")
            points = _circle_polygon(radius, segments)
        if rotation:
            cos_a, sin_a = math.cos(rotation), math.sin(rotation)
            points = [(x * cos_a - y * sin_a, x * sin_a + y * cos_a)
                      for x, y in points]
        cleaned = _clean_profile(points)
        if len(cleaned) < 3:
            raise BRepError(f"loft.sections[{index}] needs at least three points")
        rows.append((z, cleaned))
    count = len(rows[0][1])
    for index, (_, points) in enumerate(rows):
        if len(points) != count:
            raise BRepError(
                "loft sections must all have the same vertex count "
                f"(section 0 has {count}, section {index} has {len(points)})")
    for index in range(1, len(rows)):
        if rows[index][0] <= rows[index - 1][0]:
            raise BRepError("loft sections must have strictly increasing z_mm")
    workplane = cq.Workplane("XY")
    previous_z = 0.0
    for z, points in rows:
        workplane = workplane.workplane(offset=z - previous_z)
        workplane = workplane.polyline(points).close()
        previous_z = z
    return workplane.loft(ruled=bool(params.get("ruled", False)),
                          combine=True)


def _variable_radii(params: dict, count: int) -> list[float]:
    """Read a constant or per-edge fillet/chamfer size list."""
    raw = params.get("radii_mm", params.get("radius_mm"))
    if raw is None:
        raise BRepError("feature parameter 'radius_mm' or 'radii_mm' is required")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        values = [float(raw)] * count
    elif isinstance(raw, (list, tuple)):
        values = [float(value) for value in raw]
        if len(values) == 1:
            values *= count
        if len(values) != count:
            raise BRepError(
                f"fillet radii_mm has {len(values)} values for {count} selected edges")
    else:
        raise BRepError("fillet radius_mm/radii_mm must be a number or a list")
    for value in values:
        if not math.isfinite(value) or value <= 0:
            raise BRepError("fillet radii must be positive finite numbers")
    return values


def _variable_fillet(cq, base, params: dict):
    """Fillet selected edges, allowing a different radius on each edge."""
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet  # noqa: PLC0415

    workplane = base if hasattr(base, "findSolid") else cq.Workplane("XY").newObject([base])
    solid = workplane.findSolid()
    edges = _edge_selector(workplane, params.get("edges", "all")).vals()
    if not edges:
        raise BRepError("fillet selected no edges")
    radii = _variable_radii(params, len(edges))
    builder = BRepFilletAPI_MakeFillet(solid.wrapped)
    for radius, edge in zip(radii, edges):
        builder.Add(float(radius), edge.wrapped)
    # CadQuery's own Solid.fillet never trusts IsDone() here: OpenCascade
    # returns a valid compound from this builder while IsDone() can stay false.
    # Fall through to the same shape build and let the caller validate volume.
    try:
        result = cq.Solid(builder.Shape())
    except Exception as exc:  # noqa: BLE001 - surface a useful CAD error
        raise BRepError(f"variable fillet failed: {exc}") from exc
    return cq.Workplane("XY").newObject([result.clean()])


def _variable_chamfer(cq, base, params: dict):
    """Chamfer selected edges with an optional per-edge distance."""
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE  # noqa: PLC0415
    from OCP.TopExp import TopExp  # noqa: PLC0415
    from OCP.TopTools import (  # noqa: PLC0415
        TopTools_IndexedDataMapOfShapeListOfShape,
    )
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    workplane = base if hasattr(base, "findSolid") else cq.Workplane("XY").newObject([base])
    solid = workplane.findSolid()
    edges = _edge_selector(workplane, params.get("edges", "all")).vals()
    if not edges:
        raise BRepError("chamfer selected no edges")
    lengths = _variable_radii(
        {"radii_mm": params.get("lengths_mm", params.get("length_mm"))}, len(edges))
    mapping = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(
        solid.wrapped, TopAbs_EDGE, TopAbs_FACE, mapping)
    builder = BRepFilletAPI_MakeChamfer(solid.wrapped)
    for distance, edge in zip(lengths, edges):
        face = mapping.FindFromKey(edge.wrapped).First()
        builder.Add(float(distance), float(distance), edge.wrapped,
                    TopoDS.Face(face))
    try:
        result = cq.Solid(builder.Shape())
    except Exception as exc:  # noqa: BLE001 - surface a useful CAD error
        raise BRepError(f"variable chamfer failed: {exc}") from exc
    return cq.Workplane("XY").newObject([result.clean()])


def _primitive(cq, kind: str, params: dict):
    """Build one primitive workplane/shape in its local frame (Z up)."""
    if kind in ("box",):
        size = params.get("size_mm") or [
            params.get("length_mm", 1.0), params.get("width_mm", 1.0),
            params.get("height_mm", 1.0)]
        if not isinstance(size, (list, tuple)) or len(size) != 3:
            raise BRepError("box.size_mm must be three lengths")
        sx, sy, sz = (_require_number({"v": v}, "v") for v in size)
        return cq.Workplane("XY").box(sx, sy, sz, centered=(True, True, False))
    if kind in ("disc", "cylinder"):
        radius = _require_number(params, "radius_mm")
        height = _require_number(params, "height_mm")
        return cq.Workplane("XY").circle(radius).extrude(height)
    if kind == "chamfered_disc":
        radius = _require_number(params, "radius_mm")
        height = _require_number(params, "height_mm")
        chamfer = max(0.0, min(_finite(params.get("chamfer_mm"), 0.12),
                               radius * 0.4, height * 0.45))
        if chamfer <= 1e-9:
            return cq.Workplane("XY").circle(radius).extrude(height)
        profile = [(0.0, 0.0), (radius - chamfer, 0.0),
                   (radius, chamfer), (radius, height - chamfer),
                   (radius - chamfer, height), (0.0, height)]
        return _revolve_profile(cq, profile)
    if kind == "dome":
        radius = _require_number(params, "radius_mm")
        height = _require_number(params, "height_mm")
        steps = max(4, min(64, int(params.get("segments", 16))))
        profile: list[tuple[float, float]] = [(0.0, 0.0), (radius, 0.0)]
        for index in range(1, steps + 1):
            angle = (math.pi / 2.0) * index / steps
            profile.append((radius * math.cos(angle),
                            height * math.sin(angle)))
        profile.append((0.0, height))
        return _revolve_profile(cq, profile)
    if kind == "lens":
        radius = _require_number(params, "radius_mm")
        height = _require_number(params, "height_mm")
        edge = max(0.0, min(_finite(params.get("edge_mm"), 0.12),
                            height * 0.9))
        cap = max(0.01, height - edge)
        steps = max(4, min(64, int(params.get("segments", 16))))
        profile = [(0.0, 0.0), (max(0.0, radius - 0.08), 0.0),
                   (radius, min(0.08, edge)), (radius, edge)]
        for index in range(1, steps + 1):
            angle = (math.pi / 2.0) * index / steps
            profile.append((radius * math.cos(angle),
                            edge + cap * math.sin(angle)))
        profile.append((0.0, height))
        return _revolve_profile(cq, profile)
    if kind == "arc_ring":
        inner = _require_number(params, "inner_radius_mm", positive=False)
        outer = _require_number(params, "outer_radius_mm")
        height = _require_number(params, "height_mm")
        start = _finite(params.get("start_deg"), 0.0)
        end = _finite(params.get("end_deg"), 360.0)
        if inner >= outer:
            raise BRepError("arc_ring inner radius must be smaller than the outer radius")
        if end - start >= 359.999:
            if inner <= 1e-6:
                return cq.Workplane("XY").circle(outer).extrude(height)
            return (cq.Workplane("XY").circle(outer).circle(inner)
                    .extrude(height))
        count = max(8, min(512, int(params.get("segments", 48))))
        outer_points = _circle_polygon(outer, count, start_deg=start, end_deg=end)
        inner_points = _circle_polygon(inner, count, start_deg=start, end_deg=end)
        outline = outer_points + list(reversed(inner_points))
        return _workplane_for_prism(cq, outline, height)
    if kind == "knurled_disc":
        radius = _require_number(params, "radius_mm")
        height = _require_number(params, "height_mm")
        teeth = max(6, min(240, int(params.get("teeth", 36))))
        depth = max(0.02, min(_finite(params.get("depth_mm"), 0.25),
                              radius * 0.45))
        count = max(teeth * 2, 24)
        outline = [
            ((radius - (depth if index % 2 else 0.0))
             * math.cos(2.0 * math.pi * index / count),
             (radius - (depth if index % 2 else 0.0))
             * math.sin(2.0 * math.pi * index / count))
            for index in range(count)
        ]
        return _workplane_for_prism(cq, outline, height)
    if kind == "spring":
        radius = _require_number(params, "radius_mm")
        wire = _require_number(params, "wire_radius_mm")
        height = _require_number(params, "height_mm")
        turns = max(1.0, min(64.0, _finite(params.get("turns"), 5.0)))
        if wire >= radius:
            raise BRepError("spring wire radius must be smaller than the coil radius")
        pitch = height / turns
        helix = cq.Wire.makeHelix(pitch, height, radius)
        profile = cq.Workplane("XY").center(radius, 0).circle(wire)
        try:
            return profile.sweep(helix, makeSolid=True, isFrenet=True)
        except Exception as exc:  # noqa: BLE001 - surface a useful CAD error
            raise BRepError(f"spring sweep failed: {exc}") from exc
    if kind == "perforated_disc":
        radius = _require_number(params, "radius_mm")
        height = _require_number(params, "height_mm")
        holes = params.get("holes") or []
        if not isinstance(holes, (list, tuple)):
            raise BRepError("perforated_disc.holes must be a list")
        shape = cq.Workplane("XY").circle(radius).extrude(height)
        for index, hole in enumerate(holes):
            if not isinstance(hole, (list, tuple)) or len(hole) < 3:
                raise BRepError(f"perforated_disc.holes[{index}] needs cx, cy, r")
            cx, cy, hole_r = (_finite(hole[0]), _finite(hole[1]),
                              _finite(hole[2]))
            if hole_r <= 0 or math.hypot(cx, cy) + hole_r >= radius - 1e-6:
                raise BRepError(f"perforated_disc hole {index} is not inside the disc")
            cutter = (cq.Workplane("XY").center(cx, cy).circle(hole_r)
                      .extrude(height + 2.0).translate((0, 0, -1.0)))
            shape = shape.cut(cutter)
        return shape
    if kind == "tube":
        outer = _require_number(params, "outer_radius_mm")
        inner = _require_number(params, "inner_radius_mm", positive=False)
        height = _require_number(params, "height_mm")
        if inner <= 0:
            return cq.Workplane("XY").circle(outer).extrude(height)
        if inner >= outer:
            raise BRepError("tube inner radius must be smaller than the outer radius")
        return (cq.Workplane("XY").circle(outer).circle(inner)
                .extrude(height))
    if kind in ("frustum", "cone"):
        r0 = _require_number(params, "r0_mm")
        r1 = _require_number(params, "r1_mm")
        height = _require_number(params, "height_mm")
        return (cq.Workplane("XY").circle(r0)
                .workplane(offset=height).circle(r1).loft(combine=True))
    if kind == "sphere":
        return cq.Workplane("XY").sphere(_require_number(params, "radius_mm"))
    if kind == "torus":
        radius = _require_number(params, "radius_mm")
        wire = _require_number(params, "wire_mm")
        try:
            shape = cq.Workplane("XY").torus(radius, wire)
        except AttributeError:
            shape = cq.Workplane("XY").newObject([cq.Solid.makeTorus(radius, wire)])
        # The mesh primitive sits on z=0 with its tube radius as the height
        # offset, so lift the analytic torus to the same frame.
        return shape.translate((0, 0, wire))
    if kind == "extrude":
        points = _points(params, "points")
        return _workplane_for_prism(cq, points, _require_number(params, "height_mm"))
    if kind == "prism":
        points = _points(params, "points")
        return _workplane_for_prism(cq, points, _require_number(params, "height_mm"))
    if kind == "revolve":
        profile = _points(params, "profile")
        return _revolve_profile(cq, profile)
    if kind == "rounded_slab":
        width = _require_number(params, "width_mm")
        length = _require_number(params, "length_mm")
        height = _require_number(params, "height_mm")
        radius = _require_number(params, "corner_radius_mm", positive=False)
        outline = _capsule_outline(length, width, radius,
                                   int(params.get("segments", 12)))
        return _workplane_for_prism(cq, outline, height)
    if kind == "sweep_ribbon":
        path = _points(params, "path", minimum=2)
        width = _require_number(params, "width_mm")
        height = _require_number(params, "height_mm")
        return _workplane_for_prism(cq, _ribbon_outline(path, width), height)
    if kind == "loft":
        return _loft_primitive(cq, params)
    if kind == "gear":
        points = _compact_gear_profile(
            int(_require_number(params, "teeth")),
            _require_number(params, "module_mm"),
            rotation_deg=_finite(params.get("rotation_deg"), 0.0))
        return _workplane_for_prism(
            cq, points, _require_number(params, "height_mm"))
    raise BRepError(f"unsupported primitive feature kind {kind!r}")


def _edge_selector(shape, selection: Any):
    work = shape
    if selection in (None, "all", "*"):
        return work.edges()
    axis = str(selection).upper()
    if axis in ("X", "Y", "Z"):
        return work.edges(f"|{axis}")
    return work.edges(str(selection))


def _build_one(cq, feature: Feature, built: dict[str, Any]):
    kind = feature.kind
    params = feature.parameters or {}
    if kind in PRIMITIVE_KINDS:
        return _primitive(cq, kind, params)
    inputs = [built.get(fid) for fid in feature.inputs]
    if kind in BOOLEAN_KINDS:
        if len(inputs) < 2 or any(shape is None for shape in inputs):
            raise BRepError(f"{feature.id}: boolean needs at least two built inputs")
        result = inputs[0]
        for other in inputs[1:]:
            if kind == "union":
                result = result.union(other)
            elif kind == "difference":
                result = result.cut(other)
            else:
                result = result.intersect(other)
        return result
    if not inputs or inputs[0] is None:
        raise BRepError(f"{feature.id}: {kind} needs one built input")
    base = inputs[0]
    if kind == "fillet":
        if params.get("radii_mm") is not None:
            return _variable_fillet(cq, base, params)
        radius = _require_number(params, "radius_mm")
        return _edge_selector(base, params.get("edges", "all")).fillet(radius)
    if kind == "chamfer":
        if params.get("lengths_mm") is not None:
            return _variable_chamfer(cq, base, params)
        length = _require_number(params, "length_mm")
        return _edge_selector(base, params.get("edges", "all")).chamfer(length)
    if kind == "shell":
        thickness = _require_number(params, "thickness_mm")
        opening = params.get("opening", ">Z")
        try:
            return base.faces(opening).shell(-thickness)
        except Exception:  # noqa: BLE001 - openings are best-effort
            return base.shell(-thickness)
    if kind == "holes":
        radius = _require_number(params, "radius_mm")
        depth = _finite(params.get("depth_mm"), 0.0)
        points = params.get("points") or [[0.0, 0.0]]
        if not isinstance(points, (list, tuple)):
            raise BRepError(f"{feature.id}: holes.points must be a list")
        cutter = cq.Workplane("XY")
        for point in points:
            x, y = _finite(point[0]), _finite(point[1])
            cutter = cutter.center(x, y).circle(radius)
        height = depth if depth > 0 else 1000.0
        cutter = cutter.extrude(height) if depth > 0 else cutter.extrude(1000.0, both=True)
        return base.cut(cutter)
    raise BRepError(f"unsupported feature kind {kind!r}")


def build_features(features: Iterable[Feature | dict]) -> dict:
    """Topologically build a feature graph and return shapes + a report.

    Duplicate ids, unknown inputs, cycles and empty shapes fail loudly.  The
    report is deterministic and includes each feature's dependency list and
    measured volume, which is what the approval/rollback layer records.
    """
    cq = _cq()
    rows = [row if isinstance(row, Feature) else Feature(**row) for row in features]
    ids = [row.id for row in rows]
    duplicates = [key for key, count in Counter(ids).items() if count > 1]
    if duplicates:
        raise BRepError("duplicate feature id(s): " + ", ".join(sorted(duplicates)))
    by_id = {row.id: row for row in rows}
    for row in rows:
        missing = [fid for fid in row.inputs if fid not in by_id]
        if missing:
            raise BRepError(f"{row.id}: unknown input(s) {', '.join(missing)}")
    built: dict[str, Any] = {}
    visiting: set[str] = set()
    report: list[dict] = []

    def visit(feature_id: str):
        if feature_id in built:
            return built[feature_id]
        if feature_id in visiting:
            raise BRepError(f"feature dependency cycle at {feature_id!r}")
        visiting.add(feature_id)
        feature = by_id[feature_id]
        for parent in feature.inputs:
            visit(parent)
        shape = _build_one(cq, feature, built)
        if shape is None:
            raise BRepError(f"{feature.id}: produced no shape")
        solid = shape.val() if hasattr(shape, "val") else shape
        if solid is None or solid.Volume() <= 1e-9:
            raise BRepError(f"{feature.id}: produced an empty solid")
        built[feature_id] = shape
        report.append({
            "id": feature.id,
            "kind": feature.kind,
            "inputs": list(feature.inputs),
            "volume_mm3": round(float(solid.Volume()), 6),
            "faces": len(solid.Faces()),
            "valid": bool(solid.isValid()),
        })
        visiting.discard(feature_id)
        return shape

    for row in rows:
        visit(row.id)
    return {"features": report, "shapes": built,
            "order": [row.id for row in rows]}


# ---------------------------------------------------------------------------
# Canonical feature document (custom.features)
# ---------------------------------------------------------------------------

FEATURE_KINDS = tuple(sorted(PRIMITIVE_KINDS | BOOLEAN_KINDS | MODIFIER_KINDS))
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_TRANSFORM_KEYS = ("position_mm", "rotation_deg", "scale")
MAX_DOCUMENT_FEATURES = 128


class BRepDocumentError(ValueError):
    """A canonical feature document is structurally invalid."""


def _feature_vector(value: Any, label: str, length: int,
                    default: tuple[float, ...], *,
                    positive: bool = False) -> list[float]:
    if value is None:
        return list(default)
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise BRepDocumentError(f"{label} must be {length} numbers")
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise BRepDocumentError(f"{label} must contain numbers")
        number = float(item)
        if not math.isfinite(number):
            raise BRepDocumentError(f"{label} must contain finite numbers")
        if positive and number <= 0:
            raise BRepDocumentError(f"{label} components must be positive")
        out.append(number)
    return out


def normalise_feature_record(raw: Any, *, index: str | None = None) -> dict:
    """Validate one canonical B-rep feature record."""
    if not isinstance(raw, dict):
        raise BRepDocumentError("every feature must be an object")
    feature_id = str(raw.get("id", "") or "").strip().lower()
    if not _ID_RE.match(feature_id):
        raise BRepDocumentError(
            f"feature id {feature_id!r} must be 2..64 lowercase letters, "
            "digits, '-' or '_'")
    if index is not None and feature_id != str(index):
        raise BRepDocumentError(f"feature key {index!r} does not match id {feature_id!r}")
    kind = str(raw.get("kind", "") or "").strip().lower()
    if kind not in FEATURE_KINDS:
        raise BRepDocumentError(f"unsupported feature kind {kind!r}")
    parameters = raw.get("parameters") or {}
    if not isinstance(parameters, dict):
        raise BRepDocumentError("feature parameters must be an object")
    inputs = raw.get("inputs") or []
    if not isinstance(inputs, (list, tuple)) or not all(
            isinstance(item, str) and item for item in inputs):
        raise BRepDocumentError("feature inputs must be a list of feature ids")
    inputs = [str(item).strip().lower() for item in inputs]
    if kind in PRIMITIVE_KINDS:
        if inputs:
            raise BRepDocumentError(f"primitive {feature_id!r} takes no inputs")
    elif kind in BOOLEAN_KINDS:
        if len(inputs) < 2:
            raise BRepDocumentError(f"{kind} {feature_id!r} needs at least two inputs")
    elif kind in MODIFIER_KINDS:
        if len(inputs) != 1:
            raise BRepDocumentError(f"{kind} {feature_id!r} needs exactly one input")
    role = str(raw.get("role", "custom") or "custom").strip().lower()
    material = str(raw.get("material", "steel") or "steel").strip().lower()
    color = str(raw.get("color", "") or "")
    if color and not re.match(r"^#[0-9a-fA-F]{6}$", color):
        raise BRepDocumentError(f"color {color!r} must be a #rrggbb hex value")
    transform_raw = raw.get("transform") or {}
    if not isinstance(transform_raw, dict):
        raise BRepDocumentError("feature transform must be an object")
    unknown = sorted(set(transform_raw) - set(_TRANSFORM_KEYS))
    if unknown:
        raise BRepDocumentError(
            "unsupported transform key(s): " + ", ".join(unknown))
    transform = {
        "position_mm": _feature_vector(transform_raw.get("position_mm"),
                                       "transform.position_mm", 3,
                                       (0.0, 0.0, 0.0)),
        "rotation_deg": _feature_vector(transform_raw.get("rotation_deg"),
                                        "transform.rotation_deg", 3,
                                        (0.0, 0.0, 0.0)),
        "scale": _feature_vector(transform_raw.get("scale"),
                                 "transform.scale", 3,
                                 (1.0, 1.0, 1.0), positive=True),
    }
    return {
        "id": feature_id,
        "kind": kind,
        "parameters": dict(parameters),
        "inputs": inputs,
        "role": role,
        "material": material,
        "color": color,
        "note": str(raw.get("note", "") or "")[:300],
        "transform": transform,
    }


def validate_feature_document(document: Any) -> list[dict]:
    """Return spec-style issues for ``custom.features`` without touching OCP."""
    if document in (None, {}):
        return []
    if not isinstance(document, dict):
        return [{"level": "error", "path": "custom.features",
                 "message": "custom.features must be an object keyed by feature id"}]
    issues: list[dict] = []
    if len(document) > MAX_DOCUMENT_FEATURES:
        issues.append({"level": "error", "path": "custom.features",
                       "message": f"at most {MAX_DOCUMENT_FEATURES} B-rep features are allowed"})
    records: dict[str, dict] = {}
    for key, raw in document.items():
        path = f"custom.features.{key}"
        try:
            record = normalise_feature_record(raw, index=str(key))
        except BRepDocumentError as exc:
            issues.append({"level": "error", "path": path, "message": str(exc)})
            continue
        records[record["id"]] = record
    for record in records.values():
        missing = [fid for fid in record["inputs"] if fid not in records]
        if missing:
            issues.append({"level": "error",
                           "path": f"custom.features.{record['id']}.inputs",
                           "message": "unknown input(s): " + ", ".join(missing)})
    # Cycle detection over the accepted records.
    visiting: set[str] = set()
    done: set[str] = set()

    def walk(feature_id: str, trail: list[str]) -> None:
        if feature_id in done:
            return
        if feature_id in visiting:
            issues.append({"level": "error",
                           "path": f"custom.features.{feature_id}",
                           "message": "dependency cycle: " + " -> ".join(trail + [feature_id])})
            return
        visiting.add(feature_id)
        for parent in records[feature_id]["inputs"]:
            if parent in records:
                walk(parent, trail + [feature_id])
        visiting.discard(feature_id)
        done.add(feature_id)

    for feature_id in records:
        walk(feature_id, [])
    if not any(record["kind"] not in BOOLEAN_KINDS | MODIFIER_KINDS
               for record in records.values()) and records:
        issues.append({"level": "error", "path": "custom.features",
                       "message": "a feature document needs at least one primitive feature"})
    return issues


def feature_roots(document: dict) -> list[str]:
    """Feature ids not consumed by another feature, in deterministic order."""
    used = {fid for record in document.values()
            if isinstance(record, dict)
            for fid in (record.get("inputs") or [])}
    return [fid for fid in document if fid not in used]


def build_feature_document(document: Any) -> tuple[list["BRepPart"], dict]:
    """Build a canonical feature document into renderable/exportable solids."""
    if not document:
        return [], {"features": 0, "roots": 0, "skipped": []}
    issues = [row for row in validate_feature_document(document)
              if row.get("level") == "error"]
    if issues:
        raise BRepDocumentError("; ".join(row["message"] for row in issues))
    records = {key: normalise_feature_record(raw, index=str(key))
               for key, raw in document.items()}
    rows = [Feature(record["id"], record["kind"], record["parameters"],
                    record["inputs"], record["note"])
            for record in records.values()]
    built = build_features(rows)
    parts: list[BRepPart] = []
    used: set[str] = set()
    for root in feature_roots(records):
        record = records[root]
        shape = built["shapes"][root]
        solid = shape.val() if hasattr(shape, "val") else shape
        transform = record["transform"]
        solid = _gtransform(solid, *transform["scale"])
        for axis, degrees in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)),
                                 transform["rotation_deg"]):
            if abs(degrees) > 1e-9:
                from OCP.gp import gp_Dir, gp_Pnt  # noqa: PLC0415
                solid = solid.rotate(gp_Pnt(0, 0, 0), gp_Dir(*axis),
                                     float(degrees))
        solid = solid.translate(tuple(transform["position_mm"]))
        parts.append(BRepPart(
            name=root,
            product=_unique(root, used),
            solid=solid,
            role=record["role"],
            material=record["material"],
            color=record["color"] or "#b9c2cc",
            source="feature_document",
            method="features",
            volume_mm3=float(solid.Volume()),
            valid=bool(solid.isValid()),
            meta={"root": root,
                  "feature_count": len(records),
                  "feature_ids": list(records)},
        ))
    return parts, {"features": len(records), "roots": len(parts),
                   "skipped": []}


def tessellate_feature_document_mesh(document: Any) -> list[M.Mesh]:
    """Pure-Python preview tessellation fallback for authored feature roots.

    CadQuery/OCP remains the canonical B-rep kernel.  On installations without
    that optional dependency the viewport still needs the authored primitives
    (for example the Speedmaster' lofted lugs and spring bars) so the scene,
    placement checks and glTF export stay coherent.  This fallback only covers
    the analytic primitive kinds used by the bundled starters and applies the
    same scale/rotate/translate transform order as :func:`build_feature_document`.
    Boolean and modifier graphs still require the real kernel.
    """
    if not document:
        return []
    issues = [row for row in validate_feature_document(document)
              if row.get("level") == "error"]
    if issues:
        raise BRepDocumentError("; ".join(row["message"] for row in issues))
    records = {key: normalise_feature_record(raw, index=str(key))
               for key, raw in document.items()}
    built: dict[str, M.Mesh] = {}
    for root in feature_roots(records):
        record = records[root]
        kind = record["kind"]
        params = record["parameters"]
        if kind == "loft":
            sections = params.get("sections")
            if not isinstance(sections, (list, tuple)) or len(sections) < 2:
                raise BRepError(f"{root}: loft.sections needs at least two sections")
            rings: list[list[tuple[float, float, float]]] = []
            for index, section in enumerate(sections):
                if not isinstance(section, dict):
                    raise BRepError(f"{root}: loft.sections[{index}] must be an object")
                z = _finite(section.get("z_mm"), float("nan"))
                if not math.isfinite(z):
                    raise BRepError(f"{root}: loft section z_mm must be finite")
                rotation = math.radians(_finite(section.get("rotation_deg"), 0.0))
                if section.get("points") is not None:
                    points = _points(section, "points")
                else:
                    radius = _require_number(section, "radius_mm")
                    points = _circle_polygon(radius, max(8, min(256, int(
                        _finite(params.get("segments"), 48)))))
                if rotation:
                    cos_a, sin_a = math.cos(rotation), math.sin(rotation)
                    points = [(x * cos_a - y * sin_a, x * sin_a + y * cos_a)
                              for x, y in points]
                cleaned = _clean_profile(points)
                rings.append([(x, y, z) for x, y in cleaned])
            if any(len(ring) != len(rings[0]) for ring in rings):
                raise BRepError(f"{root}: loft sections must share a vertex count")
            if any(rings[i][0][2] <= rings[i - 1][0][2]
                   for i in range(1, len(rings))):
                raise BRepError(f"{root}: loft sections must have increasing z_mm")
            mesh = M.loft_rings(rings, root)
        elif kind == "disc":
            radius = _require_number(params, "radius_mm")
            height = _require_number(params, "height_mm")
            mesh = M.disc(radius, 0.0, height, segments=48)
        elif kind == "box":
            size = params.get("size_mm")
            if not isinstance(size, (list, tuple)) or len(size) < 3:
                raise BRepError(f"{root}: box.size_mm needs three values")
            sx, sy, sz = (float(v) for v in size[:3])
            mesh = M.box(-sx / 2.0, -sy / 2.0, 0.0, sx / 2.0, sy / 2.0, sz)
        else:
            raise BRepError(f"{root}: kind {kind!r} needs the CadQuery kernel")
        transform = record["transform"]
        sx, sy, sz = (float(v) for v in transform["scale"])
        if abs(sx - 1.0) > 1e-9 or abs(sy - 1.0) > 1e-9 or abs(sz - 1.0) > 1e-9:
            mesh.verts = [(x * sx, y * sy, z * sz) for x, y, z in mesh.verts]
        for axis, degrees in zip(("x", "y", "z"),
                                 transform["rotation_deg"]):
            if abs(float(degrees)) > 1e-9:
                mesh.rotated(axis, float(degrees))
        dx, dy, dz = (float(v) for v in transform["position_mm"])
        mesh.translated(dx, dy, dz)
        mesh.name = root
        mesh.role = record["role"]
        mesh.material = record["material"]
        mesh.color = record["color"] or "#b9c2cc"
        built[root] = M.ensure_outward(mesh)
    return [built[root] for root in feature_roots(records)]


def tessellate_solid(solid, name: str, *, tolerance: float = 0.08,
                     angular_tolerance: float = 0.20) -> M.Mesh:
    """Triangulate an analytic solid for the real-time viewer."""
    shape = solid.val() if hasattr(solid, "val") else solid
    vertices, triangles = shape.tessellate(tolerance, angular_tolerance)
    verts = [(float(vertex.x), float(vertex.y), float(vertex.z))
             for vertex in vertices]
    faces = [(int(a), int(b), int(c)) for a, b, c in triangles]
    mesh = M.Mesh(name, verts, faces)
    return M.ensure_outward(mesh)


# ---------------------------------------------------------------------------
# Mesh classification helpers
# ---------------------------------------------------------------------------

def _cluster(values: Iterable[float], tol: float) -> list[float]:
    ordered = sorted(float(value) for value in values)
    out: list[float] = []
    for value in ordered:
        if not out or abs(value - out[-1]) > tol:
            out.append(value)
        else:
            out[-1] = (out[-1] + value) / 2.0
    return out


def _convex_hull(points: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = sorted({(round(x, 5), round(y, 5)) for x, y in points})
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for point in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def _compact_gear_profile(teeth: int, module: float, *, rotation_deg: float = 0.0):
    """A real toothed outline with a bounded number of points per tooth."""
    teeth = max(6, min(240, int(teeth)))
    module = max(0.03, float(module))
    r_pitch = module * teeth / 2.0
    r_tip = r_pitch + 0.85 * module
    r_root = max(0.12, r_pitch - 1.35 * module)
    pitch_angle = 2.0 * math.pi / teeth
    tooth_half = 0.235 * pitch_angle
    root_half = 0.46 * pitch_angle
    tip_half = 0.085 * pitch_angle
    rotation = math.radians(float(rotation_deg))
    out: list[tuple[float, float]] = []
    for index in range(teeth):
        base = index * pitch_angle + rotation

        def polar(radius, phi):
            return (radius * math.cos(base + phi), radius * math.sin(base + phi))

        out.append(polar(r_root, -root_half))
        out.append(polar(r_pitch, -tooth_half))
        out.append(polar(r_tip, -tip_half))
        out.append(polar(r_tip, tip_half))
        out.append(polar(r_pitch, tooth_half))
        out.append(polar(r_root, root_half))
    # The next tooth starts at its own -root_half, so the gap is closed by the
    # straight root chord; emitting this tooth's +pitch-root_half point would
    # duplicate that vertex and make the OCC polygon invalid.
    cleaned: list[tuple[float, float]] = []
    for point in out:
        if not cleaned or math.hypot(point[0] - cleaned[-1][0],
                                     point[1] - cleaned[-1][1]) > 1e-9:
            cleaned.append(point)
    if len(cleaned) >= 3 and math.hypot(cleaned[0][0] - cleaned[-1][0],
                                        cleaned[0][1] - cleaned[-1][1]) <= 1e-9:
        cleaned.pop()
    return cleaned


def _mesh_vertices(mesh) -> list[tuple[float, float, float]]:
    return [(float(x), float(y), float(z)) for x, y, z in mesh.verts
            if all(math.isfinite(float(v)) for v in (x, y, z))]


def _is_rotational(points: list[tuple[float, float, float]],
                   cx: float, cy: float) -> bool:
    groups: Counter = Counter()
    for x, y, z in points:
        groups[(round(math.hypot(x - cx, y - cy), 2), round(z, 2))] += 1
    if not groups:
        return False
    repeated = sum(count for count in groups.values() if count >= 6)
    return repeated / max(1, len(points)) >= 0.55 and len(groups) >= 2


def _mesh_solid(mesh, *, quality: str = "high"):
    """Rebuild a scene mesh as an analytic solid with a declared method."""
    cq = _cq()
    meta = getattr(mesh, "meta", {}) or {}
    if meta.get("brep_document") and meta.get("brep_feature_id"):
        try:
            document_parts, _ = build_feature_document(meta["brep_document"])
            root = str(meta["brep_feature_id"])
            match = next((part for part in document_parts if part.name == root),
                         None)
            if match is not None:
                return match.solid, "features"
        except Exception:  # noqa: BLE001 - fall through to mesh reconstruction
            pass
    if meta.get("custom_part"):
        params = meta.get("authored_parameters") or {}
        primitive = meta.get("custom_primitive")
        if primitive and isinstance(params, dict):
            shape = _primitive(cq, primitive, params)
            return _place_custom(shape, meta, cq), "custom"
    gear = meta.get("gear")
    if not gear and meta.get("teeth") and meta.get("module_mm"):
        gear = {"teeth": meta.get("teeth"), "module_mm": meta.get("module_mm")}
    if isinstance(gear, dict) and gear.get("teeth") and gear.get("module_mm"):
        try:
            pts = _compact_gear_profile(
                int(gear["teeth"]), float(gear["module_mm"]),
                rotation_deg=_finite(meta.get("phase_deg"), 0.0))
            box = mesh.bounds()
            height = max(1e-3, box["max"][2] - box["min"][2])
            center_x = (box["min"][0] + box["max"][0]) / 2.0
            center_y = (box["min"][1] + box["max"][1]) / 2.0
            shape = _workplane_for_prism(cq, pts, height)
            shape = shape.translate((center_x, center_y, box["min"][2]))
            return shape.val(), "gear"
        except Exception:  # noqa: BLE001 - fall through to generic reconstruction
            pass
    points = _mesh_vertices(mesh)
    if len(points) < 3:
        raise BRepError(f"{mesh.name}: no finite vertices")
    box = mesh.bounds()
    x0, y0, z0 = (float(v) for v in box["min"])
    x1, y1, z1 = (float(v) for v in box["max"])
    if x1 - x0 <= 1e-6 or y1 - y0 <= 1e-6 or z1 - z0 <= 1e-6:
        raise BRepError(f"{mesh.name}: degenerate bounds")
    zs = _cluster((p[2] for p in points), 1e-3)
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    # Rotational profile: revolve the convex hull of (radius, z).  This is
    # exact for a disc/tube/frustum and a faithful analytic envelope for a
    # chamfered or profiled case band.  It is deliberately checked before the
    # prism branch so a box's four corners are never mistaken for a circle.
    if _is_rotational(points, cx, cy):
        profile = _convex_hull((math.hypot(p[0] - cx, p[1] - cy), p[2])
                               for p in points)
        profile = [(max(0.0, r), z) for r, z in profile]
        if len(profile) >= 3:
            try:
                shape = (cq.Workplane("XZ").polyline(profile).close()
                         .revolve(360.0, (0, 0, 0), (0, 1, 0)))
                shape = shape.translate((cx, cy, 0))
                solid = shape.val()
                if solid is not None and solid.Volume() > 1e-9:
                    return solid, "revolve"
            except Exception:  # noqa: BLE001 - profile may be non-manifold for OCC
                pass
    # two-level prism: extrude the convex outline of the largest Z face
    if len(zs) <= 3:
        outline = _convex_hull((p[0], p[1]) for p in points)
        if len(outline) >= 3:
            try:
                shape = _workplane_for_prism(cq, outline, z1 - z0)
                shape = shape.translate((0, 0, z0))
                solid = shape.val()
                if solid is not None and solid.Volume() > 1e-9:
                    return solid, "prism"
            except Exception:  # noqa: BLE001 - keep the bounded fallback
                pass
    # honest bounded fallback
    shape = (cq.Workplane("XY").box(x1 - x0, y1 - y0, z1 - z0,
                                    centered=(True, True, False))
             .translate(((x0 + x1) / 2.0, (y0 + y1) / 2.0, z0)))
    return shape.val(), "bounds"


def _gtransform(shape, sx: float, sy: float, sz: float):
    if abs(sx - 1.0) < 1e-9 and abs(sy - 1.0) < 1e-9 and abs(sz - 1.0) < 1e-9:
        return shape
    if abs(sx - sy) < 1e-9 and abs(sy - sz) < 1e-9:
        return shape.scale(sx)
    try:
        from OCP.gp import gp_GTrsf, gp_Mat  # noqa: PLC0415
        from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform  # noqa: PLC0415
        trsf = gp_GTrsf()
        trsf.SetVectorialPart(gp_Mat(sx, 0.0, 0.0,
                                     0.0, sy, 0.0,
                                     0.0, 0.0, sz))
        translated = BRepBuilderAPI_GTransform(shape.wrapped, trsf, True)
        translated.Build()
        return type(shape)(translated.Shape())
    except Exception as exc:  # noqa: BLE001 - fall back to a uniform scale
        raise BRepError(f"non-uniform scale failed: {type(exc).__name__}: {exc}") from exc


def _place_custom(shape, meta: dict, cq):
    position = meta.get("authored_position_mm") or [0.0, 0.0, 0.0]
    scale = meta.get("authored_scale") or [1.0, 1.0, 1.0]
    rotation = meta.get("authored_rotation_deg") or [0.0, 0.0, 0.0]
    solid = shape.val() if hasattr(shape, "val") else shape
    sx, sy, sz = (_finite(v, 1.0) for v in scale)
    solid = _gtransform(solid, sx, sy, sz)
    from OCP.gp import gp_Pnt, gp_Dir  # noqa: PLC0415
    for axis, degrees in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), rotation):
        if abs(float(degrees)) > 1e-9:
            solid = solid.rotate(gp_Pnt(0, 0, 0), gp_Dir(*axis),
                                 float(degrees))
    solid = solid.translate(tuple(_finite(v) for v in position))
    return solid


# ---------------------------------------------------------------------------
# Scene collection
# ---------------------------------------------------------------------------

@dataclass
class BRepPart:
    name: str
    product: str
    solid: Any
    role: str = "part"
    material: str = "steel"
    color: str = "#b9c2cc"
    source: str = "scene"
    method: str = "bounds"
    volume_mm3: float = 0.0
    valid: bool = False
    meta: dict = field(default_factory=dict)

    def summary(self) -> dict:
        return {
            "name": self.name,
            "product": self.product,
            "role": self.role,
            "material": self.material,
            "source": self.source,
            "method": self.method,
            "volume_mm3": round(float(self.volume_mm3), 6),
            "valid": bool(self.valid),
        }


def _unique(name: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "part")).strip("_") or "part"
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}_{index}"
        index += 1
    used.add(candidate)
    return candidate


def collect_scene_parts(scene: dict, *, limit: int = MAX_SCENE_PARTS,
                        include: Iterable[str] | None = None) -> tuple[list[BRepPart], list[dict]]:
    """Rebuild scene meshes as analytic solids.

    Returns ``(parts, skipped)``.  ``skipped`` records every part that could
    not be rebuilt, with the reason, so a build never silently drops geometry.
    """
    _cq()
    wanted = set(include) if include else None
    meshes = list((scene or {}).get("parts") or [])
    if wanted is not None:
        meshes = [m for m in meshes if m.name in wanted]
    # Largest parts first so a bounded export keeps the structural geometry.
    scored = []
    for mesh in meshes:
        try:
            box = mesh.bounds()
            volume = max(1e-9, (box["max"][0] - box["min"][0]) *
                         (box["max"][1] - box["min"][1]) *
                         (box["max"][2] - box["min"][2]))
        except Exception:  # noqa: BLE001 - malformed mesh is reported below
            volume = 0.0
        scored.append((volume, mesh))
    scored.sort(key=lambda row: (-row[0], row[1].name))
    used: set[str] = set()
    parts: list[BRepPart] = []
    skipped: list[dict] = []
    for volume, mesh in scored:
        if len(parts) >= max(1, int(limit)):
            skipped.append({"name": mesh.name,
                            "reason": f"export limit {limit} reached"})
            continue
        try:
            solid, method = _mesh_solid(mesh)
            part = BRepPart(
                name=mesh.name,
                product=_unique(mesh.name, used),
                solid=solid,
                role=getattr(mesh, "role", "part"),
                material=getattr(mesh, "material", "steel"),
                color=getattr(mesh, "color", "#b9c2cc"),
                source="custom" if (getattr(mesh, "meta", {}) or {}).get(
                    "custom_part") else "scene",
                method=method,
                volume_mm3=float(solid.Volume()),
                valid=bool(solid.isValid()),
            )
            parts.append(part)
        except Exception as exc:  # noqa: BLE001 - record and continue
            skipped.append({"name": getattr(mesh, "name", "part"),
                            "reason": f"{type(exc).__name__}: {exc}"})
    # Preserve a stable assembly order independent of the size sort.
    parts.sort(key=lambda part: part.product)
    return parts, skipped


# ---------------------------------------------------------------------------
# STEP writing and re-import validation
# ---------------------------------------------------------------------------

def _write_ap214_assembly(cq, parts: list[BRepPart], path: str) -> None:
    from cadquery.occ_impl.exporters.assembly import (  # noqa: PLC0415
        exportAssembly,
    )
    assembly = cq.Assembly(name="watchcad_assembly")
    for part in parts:
        assembly.add(cq.Workplane("XY").newObject([part.solid]),
                     name=part.product, color=_color(part.color, cq))
    ok = exportAssembly(assembly, path, mode="default", unit="MM")
    if not ok or not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise BRepError("CadQuery assembly exporter returned no STEP file")


def _write_ap242_compound(cq, parts: list[BRepPart], path: str) -> None:
    from OCP.IFSelect import IFSelect_RetDone  # noqa: PLC0415
    from OCP.Interface import Interface_Static  # noqa: PLC0415
    from OCP.STEPControl import (  # noqa: PLC0415
        STEPControl_StepModelType, STEPControl_Writer,
    )
    shapes = [part.solid for part in parts]
    compound = cq.Compound.makeCompound(shapes)
    Interface_Static.SetCVal_s("write.step.schema", _OCP_SCHEMA["AP242"])
    writer = STEPControl_Writer()
    status = writer.Transfer(compound.wrapped,
                             STEPControl_StepModelType.STEPControl_AsIs)
    if status != IFSelect_RetDone:
        raise BRepError("OCP rejected the AP242 compound transfer")
    if writer.Write(path) != IFSelect_RetDone:
        raise BRepError("OCP could not write the AP242 STEP file")
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise BRepError("AP242 export produced no STEP file")


def write_step(parts: Iterable[BRepPart], path: str,
               schema: str = DEFAULT_SCHEMA) -> dict:
    """Write a genuine B-rep STEP file (AP214 assembly or AP242 compound)."""
    cq = _cq()
    schema = str(schema or DEFAULT_SCHEMA).upper()
    if schema not in SUPPORTED_SCHEMAS:
        raise BRepError(f"unsupported STEP schema {schema!r}; "
                        f"choose {', '.join(SUPPORTED_SCHEMAS)}")
    items = list(parts)
    if not items:
        raise BRepError("no B-rep parts to export")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if schema == "AP242":
        _write_ap242_compound(cq, items, path)
    else:
        _write_ap214_assembly(cq, items, path)
    return {
        "schema": schema,
        "schema_declaration": SCHEMA_FILES[schema],
        "bytes": os.path.getsize(path),
        "parts": len(items),
        "path": path,
    }


def _schema_from_text(text: str) -> str:
    match = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", text, re.I)
    if not match:
        return "unknown"
    declaration = match.group(1)
    if "242" in declaration:
        return "AP242"
    if "214" in declaration:
        return "AP214"
    if "203" in declaration:
        return "AP203"
    return declaration[:40]


def read_step(path: str, *, workdir: str | None = None) -> dict:
    """Re-import a STEP file with the kernel and validate every solid."""
    cq = _cq()
    if not os.path.isfile(path):
        return {"valid": False, "reason": "file does not exist", "path": path}
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        schema = _schema_from_text(text)
        imported = cq.importers.importStep(path)
        solids = imported.solids().vals()
        volumes = [float(solid.Volume()) for solid in solids]
        valid_flags = [bool(solid.isValid()) for solid in solids]
        bbox = imported.val().BoundingBox() if hasattr(imported, "val") else None
        bounds = None
        if bbox is not None:
            bounds = {
                "min": [round(bbox.xmin, 6), round(bbox.ymin, 6), round(bbox.zmin, 6)],
                "max": [round(bbox.xmax, 6), round(bbox.ymax, 6), round(bbox.zmax, 6)],
                "size": [round(bbox.xlen, 6), round(bbox.ylen, 6), round(bbox.zlen, 6)],
            }
        products = []
        try:
            products = [shape.val().ShapeType() for shape in imported.vals()]
        except Exception:  # noqa: BLE001 - product enumeration is informational
            products = []
        return {
            "valid": bool(solids) and all(valid_flags),
            "path": path,
            "bytes": os.path.getsize(path),
            "schema": schema,
            "schema_declaration": next(
                (line.strip() for line in text.splitlines()
                 if "FILE_SCHEMA" in line.upper()), ""),
            "solid_count": len(solids),
            "valid_solid_count": sum(valid_flags),
            "volume_mm3": round(sum(volumes), 6),
            "bounds_mm": bounds,
            "products": products,
            "reader": "cadquery.importers.importStep (OpenCascade STEPControl)",
            "external_kernel_import": True,
        }
    except Exception as exc:  # noqa: BLE001 - never hide an import failure
        return {
            "valid": False,
            "path": path,
            "reason": f"{type(exc).__name__}: {exc}",
            "trace": traceback.format_exc(limit=4).splitlines()[-4:],
            "reader": "cadquery.importers.importStep (OpenCascade STEPControl)",
            "external_kernel_import": True,
        }


def export_scene(spec, scene: dict, root: str, *,
                 per_part: bool = True, schema: str = DEFAULT_SCHEMA,
                 limit: int = MAX_SCENE_PARTS) -> dict:
    """Export the scene as a validated B-rep STEP assembly and per-part files."""
    parts, skipped = collect_scene_parts(scene, limit=limit)
    if not parts:
        return {"emitted": False, "reason": "no scene part could be rebuilt as a solid",
                "skipped": skipped[:16]}
    model_path = os.path.join(root, "model.step")
    try:
        written = write_step(parts, model_path, schema=schema)
        validation = read_step(model_path)
    except Exception as exc:  # noqa: BLE001 - build must not crash
        return {"emitted": False, "file": "model.step",
                "error": f"{type(exc).__name__}: {exc}",
                "skipped": skipped[:16]}
    methods = Counter(part.method for part in parts)
    report = {
        "emitted": True,
        "file": "model.step",
        "backend": BACKEND,
        "schema": written["schema"],
        "bytes": written["bytes"],
        "part_count": len(parts),
        "methods": dict(sorted(methods.items())),
        "bounding_box_fallbacks": methods.get("bounds", 0),
        "skipped": skipped[:16],
        "skipped_count": len(skipped),
        "validation": validation,
        "validated_watchcad_part": bool(validation.get("valid")),
    }
    if per_part:
        part_dir = os.path.join(root, "parts")
        os.makedirs(part_dir, exist_ok=True)
        emitted, failed = [], []
        for part in parts:
            slug = re.sub(r"[^a-z0-9]+", "-", part.product.lower()).strip("-") or "part"
            path = os.path.join(part_dir, slug + ".step")
            try:
                write_step([part], path, schema=schema)
                check = read_step(path)
                if not check.get("valid"):
                    raise BRepError(check.get("reason") or "re-import invalid")
                emitted.append(os.path.basename(path))
            except Exception as exc:  # noqa: BLE001 - record per-part failure
                failed.append({"part": part.product,
                               "reason": f"{type(exc).__name__}: {exc}"})
        report["per_part"] = {
            "emitted": emitted,
            "count": len(emitted),
            "failed": failed[:8],
            "failed_count": len(failed),
        }
    return report


# ---------------------------------------------------------------------------
# Capability self-test on a real WatchCAD part
# ---------------------------------------------------------------------------

def self_test(*, workdir: str | None = None) -> dict:
    """Build a real WatchCAD part with features, export and re-import it.

    The part is a toothed wheel blank with a central bore and a fillet: it
    exercises primitives, a boolean cut and a modifier, not merely a test box.
    """
    try:
        cq = _cq()
        features = [
            Feature("blank", "tube", {"outer_radius_mm": 4.0,
                                      "inner_radius_mm": 1.25,
                                      "height_mm": 0.6}),
            Feature("toothed", "gear", {"teeth": 24, "module_mm": 0.16,
                                        "height_mm": 0.6}),
            Feature("pocket", "holes", {"radius_mm": 0.6,
                                        "points": [[2.6, 0.0], [-2.6, 0.0]]},
                    inputs=["toothed"]),
            Feature("wheel", "union", {}, inputs=["blank", "pocket"]),
        ]
        built = build_features(features)
        shape = built["shapes"]["wheel"].val()
        part = BRepPart(name="selftest_wheel", product="selftest_wheel",
                        solid=shape, role="movement", material="brass",
                        color="#c8a24a", source="feature", method="features",
                        volume_mm3=float(shape.Volume()),
                        valid=bool(shape.isValid()))
        with tempfile.TemporaryDirectory(prefix="watchcad-brep-", dir=workdir) as tmp:
            path = os.path.join(tmp, "selftest.step")
            for schema in ("AP214", "AP242"):
                target = os.path.join(tmp, f"selftest-{schema}.step")
                write_step([part], target, schema=schema)
                check = read_step(target)
                if not check.get("valid") or check.get("solid_count") != 1:
                    return {"validated": False, "backend": BACKEND,
                            "schema": schema, "reason": "round trip failed",
                            "validation": check}
                if schema == "AP214":
                    path = target
            check = read_step(path)
        return {
            "validated": True,
            "backend": BACKEND,
            "validated_watchcad_part": True,
            "roundtrip_schema": check.get("schema"),
            "solid_count": check.get("solid_count"),
            "volume_mm3": check.get("volume_mm3"),
            "features": built["features"],
            "note": ("builds a real WatchCAD toothed-wheel part from typed "
                     "features (tube + gear + boolean pocket), exports AP214 and "
                     "AP242, and re-imports both with OpenCascade"),
        }
    except Exception as exc:  # noqa: BLE001 - capability probe must not crash
        return {
            "validated": False,
            "backend": BACKEND,
            "validated_watchcad_part": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "trace": traceback.format_exc(limit=4).splitlines()[-4:],
        }
