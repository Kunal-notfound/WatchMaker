"""Additive assembly metadata and deterministic interference diagnostics.

This module reports on the *existing* mesh scene.  It does not invent a new
geometry kernel, change the canonical spec, or make a certified clearance
claim.  The broad phase uses exact mesh AABBs; the narrow phase samples
triangles and uses deterministic segment/triangle and point/triangle tests.
Contacts are classified against explicit expected interface roles so deliberate
assemblies (bezel in case, gasket under crystal) are not mistaken for faults.

All distances are millimetres in the mesh coordinate system (Z is the case
axis).  ``provenance`` is ``calculated_sample`` rather than ``calculated``:
sampling can miss a local collision, and no tolerance stack or solid-kernel
boolean is performed.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

INTERFERENCE_SCHEMA_VERSION = 1
DEFAULT_CLEARANCE_MM = 0.05
DEFAULT_SWEPT_ANGLES = (0.0, 90.0, 180.0, 270.0)
MAX_TRIANGLES_PER_PART = 48
MAX_TRIANGLE_PAIR_TESTS = 4000
_EPS = 1e-9

EXPECTED_INTERFACES = frozenset({
    frozenset(("case", "case")),
    frozenset(("case", "gasket")),
    frozenset(("case", "crystal")),
    frozenset(("case", "dial")),
    frozenset(("case", "movement")),
    frozenset(("case", "strap")),
    frozenset(("crystal", "gasket")),
    frozenset(("crystal", "dial")),
    frozenset(("gasket", "dial")),
    frozenset(("dial", "movement")),
    frozenset(("dial", "complication")),
    frozenset(("dial", "custom")),
    frozenset(("movement", "complication")),
})

FUNCTIONAL_PARENT = {
    "case": "root",
    "gasket": "case",
    "crystal": "case",
    "movement": "case",
    "strap": "case",
    "dial": "movement",
    "hand": "dial",
    "complication": "movement",
}


class InterferenceError(ValueError):
    """Raised when an interference report cannot be constructed."""


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clearance(value: Any) -> float:
    number = _finite(value)
    if number is None or number < 0:
        raise InterferenceError("clearance_mm must be a non-negative number")
    return min(number, 5.0)


def raw_bounds(part: Any) -> dict:
    verts = list(getattr(part, "verts", []) or [])
    if not verts:
        return {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0],
                "size": [0.0, 0.0, 0.0]}
    lows = [min(float(vertex[axis]) for vertex in verts) for axis in range(3)]
    highs = [max(float(vertex[axis]) for vertex in verts) for axis in range(3)]
    return {
        "min": [round(value, 6) for value in lows],
        "max": [round(value, 6) for value in highs],
        "size": [round(highs[i] - lows[i], 6) for i in range(3)],
    }


def _aabb_relation(left: dict, right: dict, clearance: float) -> dict:
    gaps = [max(left["min"][axis] - right["max"][axis],
                right["min"][axis] - left["max"][axis])
            for axis in range(3)]
    separated = [gap for gap in gaps if gap > 0]
    distance = math.sqrt(sum(gap * gap for gap in separated))
    if distance > clearance + _EPS:
        return {"relation": "far", "distance_mm": round(distance, 6),
                "overlap": False}
    return {
        "relation": "overlap" if not separated else "near",
        "distance_mm": 0.0 if not separated else round(distance, 6),
        "overlap": not separated,
    }


def assembly_report(scene: dict, *, spec: Spec | None = None) -> dict:
    """Describe part pose, dimensions, material and functional grouping."""
    parts = []
    for part in scene.get("parts", []) or []:
        bounds = raw_bounds(part)
        centre = [(bounds["min"][axis] + bounds["max"][axis]) / 2.0
                  for axis in range(3)]
        role = str(getattr(part, "role", "") or "part")
        meta = getattr(part, "meta", {}) or {}
        parts.append({
            "name": str(getattr(part, "name", "") or ""),
            "role": role,
            "functional_parent": FUNCTIONAL_PARENT.get(role, "root"),
            "material": str(getattr(part, "material", "") or ""),
            "color": str(getattr(part, "color", "") or ""),
            "triangles": len(getattr(part, "faces", []) or []),
            "bounds_mm": bounds,
            "approx_position_mm": [round(value, 4) for value in centre],
            "pose_source": "bounding-box centre of already-placed mesh vertices",
            "meta": {key: meta[key] for key in ("material_key", "finish", "texture")
                     if key in meta},
        })
    return {
        "schema_version": INTERFERENCE_SCHEMA_VERSION,
        "kind": "assembly",
        "parts": parts,
        "tree": dict(scene.get("tree", {}) or {}),
        "bounds_mm": dict(scene.get("bounds", {}) or {}),
        "part_count": len(parts),
        "triangle_count": int(scene.get("triangles", 0) or 0),
        "checksum": str((spec or {}).get("derived.checksum", "")) if spec else "",
        "notes": [
            "pose is reported from bounds; mesh transforms are already baked into vertices",
            "functional_parent is a grouping hint, not a validated mechanical joint",
            "no STEP, B-rep, tolerance or mating-feature model is implied",
        ],
    }


def _sample_faces(part: Any, limit: int) -> list[tuple[tuple[float, float, float], ...]]:
    verts = list(getattr(part, "verts", []) or [])
    faces = list(getattr(part, "faces", []) or [])
    if not faces:
        return []
    if len(faces) <= limit:
        indices = range(len(faces))
    else:
        indices = [int(round(index * (len(faces) - 1) / max(1, limit - 1)))
                   for index in range(limit)]
    result = []
    for index in sorted(set(indices)):
        face = faces[index]
        if len(face) != 3 or max(face) >= len(verts):
            continue
        result.append((tuple(float(value) for value in verts[face[0]]),
                       tuple(float(value) for value in verts[face[1]]),
                       tuple(float(value) for value in verts[face[2]])))
    return result


def _dot(left, right) -> float:
    return left[0] * right[0] + left[1] * right[1] + left[2] * right[2]


def _cross(left, right):
    return (left[1] * right[2] - left[2] * right[1],
            left[2] * right[0] - left[0] * right[2],
            left[0] * right[1] - left[1] * right[0])


def _sub(left, right):
    return (left[0] - right[0], left[1] - right[1], left[2] - right[2])


def _add(left, right):
    return (left[0] + right[0], left[1] + right[1], left[2] + right[2])


def _scale(vector, factor):
    return (vector[0] * factor, vector[1] * factor, vector[2] * factor)


def _triangle_bounds(triangle):
    return {
        "min": [min(point[axis] for point in triangle) for axis in range(3)],
        "max": [max(point[axis] for point in triangle) for axis in range(3)],
    }


def _segment_triangle_hit(start, end, tri) -> bool:
    direction = _sub(end, start)
    edge1 = _sub(tri[1], tri[0])
    edge2 = _sub(tri[2], tri[0])
    cross_direction_edge2 = _cross(direction, edge2)
    determinant = _dot(edge1, cross_direction_edge2)
    if abs(determinant) < _EPS:
        return False
    inverse = 1.0 / determinant
    offset = _sub(start, tri[0])
    u = _dot(offset, cross_direction_edge2) * inverse
    if u < -_EPS or u > 1.0 + _EPS:
        return False
    cross_offset_edge1 = _cross(offset, edge1)
    v = _dot(direction, cross_offset_edge1) * inverse
    if v < -_EPS or u + v > 1.0 + _EPS:
        return False
    t = _dot(edge2, cross_offset_edge1) * inverse
    return -_EPS <= t <= 1.0 + _EPS


def _point_in_triangle(point, tri) -> bool:
    edge0 = _sub(tri[1], tri[0])
    edge1 = _sub(tri[2], tri[0])
    normal = _cross(edge0, edge1)
    length = math.sqrt(_dot(normal, normal))
    if length < _EPS:
        return False
    # Barycentric edge tests are only meaningful in the triangle's plane; a
    # point off the plane can still project inside the triangle, which would
    # otherwise report a false contact for meshes that only share an AABB.
    unit = _scale(normal, 1.0 / length)
    if abs(_dot(unit, _sub(point, tri[0]))) > 1e-4:
        return False
    for first, second in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
        if _dot(normal, _cross(_sub(second, first), _sub(point, first))) < -_EPS:
            return False
    return True


def _triangle_pair_hit(left, right) -> bool:
    for start, end in ((left[0], left[1]), (left[1], left[2]), (left[2], left[0])):
        if _segment_triangle_hit(start, end, right):
            return True
    for start, end in ((right[0], right[1]), (right[1], right[2]), (right[2], right[0])):
        if _segment_triangle_hit(start, end, left):
            return True
    return (_point_in_triangle(left[0], right)
            or _point_in_triangle(right[0], left))


def _point_in_mesh(point, triangles) -> bool:
    """Parity ray test so a small part fully inside another is not missed.

    The ray direction uses irrational-ish ratios so it is extremely unlikely to
    pass exactly through a shared edge or vertex, which would double-count a
    crossing and flip the parity.
    """
    end = (point[0] + 1.0e6, point[1] + 4.13154e5, point[2] + 2.71828e5)
    crossings = sum(1 for triangle in triangles
                    if _segment_triangle_hit(point, end, triangle))
    return crossings % 2 == 1


def _compare_triangle_sets(left: list, right: list, *, clearance: float,
                           max_tests: int, allow_nesting: bool = True) -> dict:
    tested = 0
    hits: list[dict] = []
    truncated = False
    for left_index, left_triangle in enumerate(left):
        left_bounds = _triangle_bounds(left_triangle)
        for right_index, right_triangle in enumerate(right):
            right_bounds = _triangle_bounds(right_triangle)
            if _aabb_relation(left_bounds, right_bounds, clearance)["relation"] == "far":
                continue
            if tested >= max_tests:
                truncated = True
                break
            tested += 1
            if _triangle_pair_hit(left_triangle, right_triangle):
                hits.append({"left_triangle": left_index,
                             "right_triangle": right_index})
                if len(hits) >= 8:
                    return {"intersection_detected": True, "intersections": hits,
                            "tested_pairs": tested, "truncated": truncated,
                            "sampled": True}
        if truncated:
            break
    if not hits and left and right and allow_nesting:
        # Surface crossings catch most contacts; the parity check catches a
        # small closed part nested inside a larger closed part.  It is only
        # meaningful when both sampled sets describe complete closed meshes:
        # a truncated sample of an annulus looks solid to a parity ray.
        for triangle in left[:8]:
            if _point_in_mesh(triangle[0], right):
                hits.append({"left_vertex_inside_right": True,
                             "right_triangle_count": len(right)})
                break
        if not hits:
            for triangle in right[:8]:
                if _point_in_mesh(triangle[0], left):
                    hits.append({"right_vertex_inside_left": True,
                                 "left_triangle_count": len(left)})
                    break
    return {
        "intersection_detected": bool(hits),
        "intersections": hits,
        "tested_pairs": tested,
        "truncated": truncated,
        "sampled": True,
    }


def interference_report(scene: dict, *, clearance_mm: float = DEFAULT_CLEARANCE_MM,
                        max_triangles_per_part: int = MAX_TRIANGLES_PER_PART,
                        max_triangle_pair_tests: int = MAX_TRIANGLE_PAIR_TESTS,
                        include_expected: bool = False,
                        spec: Spec | None = None) -> dict:
    """Broad-phase AABB plus sampled triangle interference report."""
    clearance = _clearance(clearance_mm)
    cap = _clamp_int(max_triangles_per_part, 8, 600, MAX_TRIANGLES_PER_PART)
    test_cap = _clamp_int(max_triangle_pair_tests, 100, 200000,
                          MAX_TRIANGLE_PAIR_TESTS)
    parts = list(scene.get("parts", []) or [])
    records = [{"name": str(getattr(part, "name", "") or ""),
                "role": str(getattr(part, "role", "") or "part"),
                "bounds": raw_bounds(part), "part": part} for part in parts]
    pairs: list[dict] = []
    for index, left in enumerate(records):
        for right in records[index + 1:]:
            relation = _aabb_relation(left["bounds"], right["bounds"], clearance)
            if relation["relation"] == "far":
                continue
            roles = frozenset((left["role"], right["role"]))
            # Parts inside one functional role are nested sub-assemblies by
            # construction (wheels on arbors, lume on indices, hand caps on
            # hands).  They can be opt-in reviewed with include_expected.
            expected = (left["role"] == right["role"]
                        or roles in EXPECTED_INTERFACES)
            pair = {
                "a": left["name"], "b": right["name"],
                "roles": sorted(roles),
                "aabb_relation": relation["relation"],
                "aabb_distance_mm": relation["distance_mm"],
                "expected_interface": expected,
                "action": "expected_contact" if expected else "review",
                "narrow_phase": None,
            }
            if (not expected or include_expected) and relation["overlap"]:
                left_triangles = _sample_faces(left["part"], cap)
                right_triangles = _sample_faces(right["part"], cap)
                pair["narrow_phase"] = _compare_triangle_sets(
                    left_triangles, right_triangles,
                    clearance=clearance, max_tests=test_cap,
                    allow_nesting=(len(getattr(left["part"], "faces", []) or []) <= cap
                                   and len(getattr(right["part"], "faces", []) or []) <= cap))
            pairs.append(pair)
    conflicts = [pair for pair in pairs
                 if (pair.get("narrow_phase") or {}).get("intersection_detected")]
    crystal_conflicts = [pair for pair in conflicts
                         if not pair["expected_interface"]
                         and ("crystal" in (pair["a"], pair["b"]))]
    truncated = any((pair.get("narrow_phase") or {}).get("truncated") for pair in pairs)
    review_pairs = [pair for pair in pairs if pair["action"] == "review"]
    status = ("fail" if crystal_conflicts else "review" if conflicts
              else "unknown" if truncated else "pass")
    return {
        "schema_version": INTERFERENCE_SCHEMA_VERSION,
        "kind": "interference",
        "clearance_mm": clearance,
        "expected_interfaces": [sorted(roles) for roles in EXPECTED_INTERFACES]
        + [["<same role>", "<same role>"]],
        "summary": {
            "part_count": len(parts),
            "broad_phase_pairs": len(pairs),
            "expected_contact_pairs": sum(1 for pair in pairs
                                          if pair["expected_interface"]),
            "review_pairs": len(review_pairs),
            "approximate_intersections": len(conflicts),
            "crystal_intersections": len(crystal_conflicts),
            "truncated": truncated,
            "status": status,
        },
        "pairs": pairs,
        "provenance": "calculated_sample",
        "checksum": str((spec or {}).get("derived.checksum", "")) if spec else "",
        "limitations": [
            "broad phase uses exact mesh AABBs; narrow phase samples triangles",
            "sampling can miss a small local interference; truncated checks are reported",
            "expected interfaces are assembly groupings, not tolerance validation",
            "a sampled crystal intersection gates the report to fail, but clearance is not certified",
            "no solid-kernel boolean, tolerance stack or physical collision simulation",
        ],
    }


def _rotated_vertices(part: Any, angle_deg: float, cap: int):
    verts = list(getattr(part, "verts", []) or [])
    faces = list(getattr(part, "faces", []) or [])
    if len(faces) <= cap:
        indices = range(len(faces))
    else:
        indices = [int(round(index * (len(faces) - 1) / max(1, cap - 1)))
                   for index in range(cap)]
    radians = math.radians(angle_deg)
    cosine, sine = math.cos(radians), math.sin(radians)
    rotated = []
    for x, y, z in verts:
        rotated.append((x * cosine - y * sine, x * sine + y * cosine, z))
    triangles = []
    for index in sorted(set(indices)):
        face = faces[index]
        if len(face) == 3 and max(face) < len(rotated):
            triangles.append(tuple(rotated[item] for item in face))
    bounds = {
        "min": [min(point[axis] for point in rotated) for axis in range(3)],
        "max": [max(point[axis] for point in rotated) for axis in range(3)],
    }
    return triangles, bounds


def swept_volume_report(scene: dict, *, angles_deg: Iterable[float] = DEFAULT_SWEPT_ANGLES,
                        clearance_mm: float = DEFAULT_CLEARANCE_MM,
                        max_triangles_per_part: int = 72,
                        max_triangle_pair_tests: int = 12000,
                        spec: Spec | None = None) -> dict:
    """Sample hand rotation against non-hand parts for gross collisions."""
    clearance = _clearance(clearance_mm)
    cap = _clamp_int(max_triangles_per_part, 8, 300, 72)
    test_cap = _clamp_int(max_triangle_pair_tests, 100, 100000, 12000)
    angles = []
    for value in angles_deg:
        number = _finite(value)
        if number is not None and number not in angles:
            angles.append(number)
    if not angles:
        angles = list(DEFAULT_SWEPT_ANGLES)
    parts = list(scene.get("parts", []) or [])
    hands = [part for part in parts if str(getattr(part, "role", "") or "") == "hand"][:8]
    obstacles = [part for part in parts
                 if str(getattr(part, "role", "") or "") != "hand"][:32]
    checks: list[dict] = []
    contacts: list[dict] = []
    truncated = False
    for angle in angles[:12]:
        for hand in hands:
            hand_triangles, hand_bounds = _rotated_vertices(hand, angle, cap)
            bounds = dict(hand_bounds)
            bounds["size"] = [bounds["max"][axis] - bounds["min"][axis]
                              for axis in range(3)]
            for obstacle in obstacles:
                other_bounds = raw_bounds(obstacle)
                relation = _aabb_relation(bounds, other_bounds, clearance)
                if relation["relation"] == "far":
                    continue
                hit = {"angle_deg": angle, "hand": str(hand.name),
                       "obstacle": str(obstacle.name),
                       "aabb_relation": relation["relation"],
                       "intersection_detected": False}
                if relation["overlap"]:
                    result = _compare_triangle_sets(
                        hand_triangles, _sample_faces(obstacle, cap),
                        clearance=clearance, max_tests=test_cap)
                    hit["intersection_detected"] = result["intersection_detected"]
                    hit["tested_pairs"] = result["tested_pairs"]
                    truncated = truncated or result["truncated"]
                    if result["intersection_detected"]:
                        contacts.append(hit)
                checks.append(hit)
    status = "review" if contacts else ("unknown" if truncated else "pass")
    return {
        "schema_version": INTERFERENCE_SCHEMA_VERSION,
        "kind": "swept_volume",
        "angles_deg": angles[:12],
        "hand_count": len(hands),
        "obstacle_count": len(obstacles),
        "checks": checks,
        "contacts": contacts,
        "summary": {"check_count": len(checks),
                    "contact_count": len(contacts),
                    "truncated": truncated, "status": status},
        "provenance": "calculated_sample",
        "checksum": str((spec or {}).get("derived.checksum", "")) if spec else "",
        "limitations": [
            "rigid rotation around Z only; no pivoting, flex or escapement motion",
            "sampled triangles and a capped obstacle set can miss local contact",
            "contact requires engineering review; no dynamic simulation is performed",
        ],
    }
