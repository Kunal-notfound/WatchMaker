"""Reference-to-model comparison and bounded reconstruction proposals.

Phase 1 produced evidence; this module consumes that evidence **read-only**.  It
projects the canonical mesh scene into a typed orthographic view, compares a
coarse silhouette with a calibrated reference raster, and turns reviewed
measurements into explicit spec diffs.  Nothing here writes a ``Spec``.

The comparison is deliberately a *diagnostic*, not metrology: snapshots are
rasterised at a fixed resolution, aligned by bounding box, and allowed one
horizontal mirror.  Perspective references stay explicitly invalid for
engineering comparison.  Refinement is bounded, deterministic and always ends
with a proposal plus a diff; publishing it still requires the existing
``solve -> build_scene -> verify -> Studio.commit`` path.
"""

from __future__ import annotations

import copy
import math
import time
from typing import Any, Iterable

from . import calibration as calibration_db
from . import optimise
from .components import COMPONENTS
from .measurements import Measurement, STATUS_UNKNOWN
from .schema import FIELDS, Spec
from .verify import summary as check_summary

RECONSTRUCTION_SCHEMA_VERSION = 1

# (u axis, v axis, sign of u, sign of v) for the watch coordinate system.  The
# mesh is built with Z as the case axis.  Close-ups and perspective views fall
# back to the front projection but are marked invalid for engineering use.
VIEW_PROJECTIONS = {
    "front": ((0, 2), 1.0, -1.0),
    "rear": ((0, 2), -1.0, -1.0),
    "left": ((1, 2), -1.0, -1.0),
    "right": ((1, 2), 1.0, -1.0),
    "top": ((0, 1), 1.0, 1.0),
    "bottom": ((0, 1), 1.0, -1.0),
    "section": ((0, 2), 1.0, -1.0),
}
FALLBACK_VIEW = "front"

MAX_REFINE_ITERATIONS = 8
MIN_REFINE_ITERATIONS = 1


class ReconstructionError(ValueError):
    """Raised for an internally inconsistent comparison or proposal input."""


def new_report_id(prefix: str = "rec") -> str:
    import uuid
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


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


def _selected_parts(parts: Iterable[Any], component: str = "") -> list[Any]:
    """Select scene parts by component id, role or literal part-name prefix."""
    items = list(parts)
    key = str(component or "").strip().lower()
    if not key:
        return items
    component_def = COMPONENTS.get(key)
    if component_def is not None:
        names = {str(name).lower() for name in component_def.parts}
        role = str(component_def.role or "").lower()
        selected = []
        for part in items:
            name = str(part.name or "").lower()
            part_role = str(part.role or "").lower()
            if part_role == role or any(
                    name == candidate or name.startswith(candidate + "_")
                    for candidate in names):
                selected.append(part)
        return selected
    return [part for part in items
            if key in str(part.name or "").lower()
            or key in str(part.role or "").lower()]


def _view_spec(view: str) -> tuple[tuple[int, int], float, float, bool]:
    text = str(view or FALLBACK_VIEW).lower()
    axes, su, sv = VIEW_PROJECTIONS.get(text, VIEW_PROJECTIONS[FALLBACK_VIEW])
    recognised = text in VIEW_PROJECTIONS
    return axes, su, sv, recognised


def _normalise_points(points: list[tuple[float, float]], size: int,
                      margin: int) -> tuple[list[tuple[float, float]], dict]:
    if not points:
        return [], {"min": [0.0, 0.0], "max": [0.0, 0.0], "size": [0.0, 0.0]}
    min_u = min(point[0] for point in points)
    max_u = max(point[0] for point in points)
    min_v = min(point[1] for point in points)
    max_v = max(point[1] for point in points)
    span_u, span_v = max_u - min_u, max_v - min_v
    span = max(span_u, span_v, 1e-9)
    usable = max(1.0, float(size - 1 - 2 * margin))
    scale = usable / span
    centre_u, centre_v = (min_u + max_u) / 2.0, (min_v + max_v) / 2.0
    middle = (size - 1) / 2.0
    mapped = [((point[0] - centre_u) * scale + middle,
               -(point[1] - centre_v) * scale + middle)
              for point in points]
    return mapped, {
        "min": [round(min_u, 4), round(min_v, 4)],
        "max": [round(max_u, 4), round(max_v, 4)],
        "size": [round(span_u, 4), round(span_v, 4)],
        "mm_per_grid_px": round(span / usable, 6),
    }


def _fill_triangle(mask: list[bool], size: int,
                   p0: tuple[float, float], p1: tuple[float, float],
                   p2: tuple[float, float]) -> None:
    denominator = ((p1[1] - p2[1]) * (p0[0] - p2[0])
                   + (p2[0] - p1[0]) * (p0[1] - p2[1]))
    if abs(denominator) < 1e-12:
        return
    min_x = max(0, int(math.floor(min(p0[0], p1[0], p2[0]))))
    max_x = min(size - 1, int(math.ceil(max(p0[0], p1[0], p2[0]))))
    min_y = max(0, int(math.floor(min(p0[1], p1[1], p2[1]))))
    max_y = min(size - 1, int(math.ceil(max(p0[1], p1[1], p2[1]))))
    for y in range(min_y, max_y + 1):
        sample_y = y + 0.5
        for x in range(min_x, max_x + 1):
            sample_x = x + 0.5
            a = ((p1[1] - p2[1]) * (sample_x - p2[0])
                 + (p2[0] - p1[0]) * (sample_y - p2[1])) / denominator
            b = ((p2[1] - p0[1]) * (sample_x - p2[0])
                 + (p0[0] - p2[0]) * (sample_y - p2[1])) / denominator
            c = 1.0 - a - b
            if a >= -1e-9 and b >= -1e-9 and c >= -1e-9:
                mask[y * size + x] = True


def _boundary(mask: list[bool], size: int) -> tuple[list[bool], list[tuple[int, int]]]:
    boundary = [False] * (size * size)
    points: list[tuple[int, int]] = []
    for y in range(size):
        for x in range(size):
            if not mask[y * size + x]:
                continue
            edge = False
            for dy, dx in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = x + dx, y + dy
                if not (0 <= nx < size and 0 <= ny < size) \
                        or not mask[ny * size + nx]:
                    edge = True
                    break
            if edge:
                boundary[y * size + x] = True
                points.append((x, y))
    return boundary, points


def _dilate(points: Iterable[tuple[int, int]], size: int, radius: int) -> list[bool]:
    out = [False] * (size * size)
    for x, y in points:
        for dy in range(-radius, radius + 1):
            ny = y + dy
            if not 0 <= ny < size:
                continue
            for dx in range(-radius, radius + 1):
                nx = x + dx
                if 0 <= nx < size:
                    out[ny * size + nx] = True
    return out


def _mirror_points(points: list[tuple[int, int]], size: int) -> list[tuple[int, int]]:
    return [(size - 1 - x, y) for x, y in points]


def _mask_overlap(left: list[bool], right: list[bool]) -> dict:
    intersection = sum(1 for a, b in zip(left, right) if a and b)
    union = sum(1 for a, b in zip(left, right) if a or b)
    return {"intersection": intersection, "union": union,
            "iou": round(intersection / union, 4) if union else 0.0}


def _coverage(points: list[tuple[int, int]], dilated: list[bool], size: int) -> float:
    if not points:
        return 0.0
    hits = sum(1 for x, y in points if dilated[y * size + x])
    return round(hits / len(points), 4)


def project_scene(parts: Iterable[Any], *, view: str = "front",
                  size: int = 96, component: str = "") -> dict:
    """Project scene triangles to a normalised silhouette/edge raster."""
    size = _clamp_int(size, 32, 192, 96)
    margin = 4
    axes, su, sv, _ = _view_spec(view)
    selected = _selected_parts(parts, component)
    points: list[tuple[float, float]] = []
    triangles: list[tuple[tuple[float, float], ...]] = []
    for part in selected:
        for face in getattr(part, "faces", []):
            if len(face) != 3:
                continue
            verts = getattr(part, "verts", [])
            if max(face) >= len(verts):
                continue
            projected = []
            for index in face:
                vertex = verts[index]
                projected.append((su * float(vertex[axes[0]]),
                                  sv * float(vertex[axes[1]])))
                points.append(projected[-1])
            triangles.append(tuple(projected))
    if not points:
        return {
            "mask": [False] * (size * size),
            "boundary": [],
            "bounds": {"min": [0, 0], "max": [0, 0], "size": [0, 0]},
            "part_count": 0, "triangle_count": 0, "size": size,
        }
    mapped_points, bounds = _normalise_points(points, size, margin)
    # ``points`` and ``triangles`` share the same order for the first N values.
    mapped_triangles = []
    cursor = 0
    for triangle in triangles:
        mapped_triangles.append(tuple(mapped_points[cursor:cursor + 3]))
        cursor += 3
    mask = [False] * (size * size)
    for triangle in mapped_triangles:
        _fill_triangle(mask, size, *triangle)
    boundary, boundary_points = _boundary(mask, size)
    return {
        "mask": mask,
        "boundary": boundary_points,
        "bounds": bounds,
        "part_count": len(selected),
        "triangle_count": len(triangles),
        "size": size,
        "_boundary_mask": boundary,
    }


def reference_edge_points(image: calibration_db.GrayImage, *, size: int = 96,
                          quantile: float = 0.86) -> dict:
    """Extract a coarse, largest-component edge silhouette from a raster."""
    size = _clamp_int(size, 32, 192, 96)
    edges = calibration_db.sobel_edges(image)
    mask, threshold = calibration_db.edge_mask(edges, quantile=quantile)
    components = calibration_db.connected_components(
        mask, image.width, image.height, min_area=2)
    chosen = components[0]["points"] if components else [
        (index % image.width, index // image.width)
        for index, value in enumerate(mask) if value]
    min_x = min((point[0] for point in chosen), default=0)
    max_x = max((point[0] for point in chosen), default=0)
    min_y = min((point[1] for point in chosen), default=0)
    max_y = max((point[1] for point in chosen), default=0)
    span = max(max_x - min_x, max_y - min_y, 1)
    usable = max(1.0, float(size - 1 - 8))
    scale = usable / span
    mid_x, mid_y = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0
    middle = (size - 1) / 2.0
    mapped = [((x - mid_x) * scale + middle, (y - mid_y) * scale + middle)
              for x, y in chosen]
    points = [(max(0, min(size - 1, int(round(x)))),
               max(0, min(size - 1, int(round(y))))) for x, y in mapped]
    return {
        "points": points,
        "threshold": threshold,
        "edge_pixels": sum(1 for value in mask if value),
        "components": len(components),
        "bounds_px": [min_x, min_y, max_x, max_y],
        "size": size,
    }


def measurement_residuals(spec: Spec, measurements: Iterable[Measurement | dict]) -> dict:
    """Compare measurements with canonical values without applying them."""
    rows: list[dict] = []
    for item in measurements:
        measurement = item if isinstance(item, Measurement) \
            else Measurement.from_dict(item)
        field = FIELDS.get(measurement.target)
        proposal = measurement.spec_proposal()
        row = {
            "measurement_id": measurement.id,
            "target": measurement.target,
            "status": measurement.status,
            "value": measurement.value,
            "interval": measurement.interval(),
            "current": None,
            "deviation": None,
            "eligible_for_spec_review": proposal["eligible_for_spec_review"],
            "reason": proposal["reason"],
        }
        if measurement.status == STATUS_UNKNOWN:
            row["reason"] = "unknown value remains unknown"
            rows.append(row)
            continue
        if field is None or field.get("unit") != "mm":
            row["reason"] = "target is not a millimetre-valued spec field"
            rows.append(row)
            continue
        current = _finite(spec.get(measurement.target))
        if current is None:
            row["reason"] = "canonical field is not numeric"
            rows.append(row)
            continue
        row["current"] = current
        if measurement.value is None:
            rows.append(row)
            continue
        interval = measurement.interval() or (measurement.value, measurement.value)
        low, high = interval
        if low <= current <= high:
            deviation = 0.0
        else:
            deviation = min(abs(current - low), abs(current - high)) \
                / max(abs(measurement.value), 1e-6)
        row["deviation"] = round(deviation, 6)
        rows.append(row)
    usable = [row["deviation"] for row in rows
              if row["eligible_for_spec_review"] and row["deviation"] is not None]
    return {
        "rows": rows,
        "mean_eligible_deviation": round(sum(usable) / len(usable), 6)
        if usable else None,
        "eligible_count": len(usable),
        "unknown_count": sum(1 for row in rows if row["status"] == STATUS_UNKNOWN),
    }


def compare_reference(spec: Spec, *, reference: dict,
                      image: calibration_db.GrayImage,
                      scene: dict | None = None,
                      calibration: dict | None = None,
                      measurements: Iterable[Measurement | dict] = (),
                      view: str = "", component: str = "",
                      size: int = 96) -> dict:
    """Create a read-only reference-to-model diagnostic report."""
    if image is None:
        raise ReconstructionError("a decodable reference raster is required")
    solved = spec
    if not solved.get("derived.stack"):
        from .solver import solve
        solved, _ = solve(spec)
    scene = scene or None
    if scene is None:
        from .parts import build_scene
        scene = build_scene(solved, "high")
    chosen_view = str(view or (reference or {}).get("view") or FALLBACK_VIEW)
    axes, _, _, recognised_view = _view_spec(chosen_view)
    projection = str((reference or {}).get("projection") or "unknown")
    engineering_valid = (projection == "orthographic" and recognised_view
                         and chosen_view not in ("perspective", "close_up",
                                                 "macro", "other"))
    model = project_scene(scene.get("parts", []), view=chosen_view,
                          size=size, component=component)
    reference_edges = reference_edge_points(image, size=size)
    size = model["size"]
    model_points = model["boundary"]
    candidates = [
        ("none", model_points),
        ("horizontal", _mirror_points(model_points, size)),
    ]
    reference_dilated = _dilate(reference_edges["points"], size, 1)
    best = {"mirror": "none", "iou": -1.0, "coverage": 0.0}
    for mirror, points in candidates:
        model_dilated = _dilate(points, size, 1)
        overlap = _mask_overlap(reference_dilated, model_dilated)
        coverage = _coverage(points, reference_dilated, size)
        if (overlap["iou"], coverage) > (best["iou"], best["coverage"]):
            best = {"mirror": mirror, "iou": overlap["iou"],
                    "coverage": coverage, "overlap": overlap}
    model_dilated_wide = _dilate(
        _mirror_points(model_points, size) if best["mirror"] == "horizontal"
        else model_points, size, 3)
    reference_coverage = _coverage(
        reference_edges["points"], model_dilated_wide, size)
    scale = _finite((calibration or {}).get("scale_mm_per_px"))
    linear_scale_valid = bool((calibration or {}).get("linear_scale_valid"))
    scale_report = None
    if scale and scale > 0:
        reference_span_px = max(
            reference_edges["bounds_px"][2] - reference_edges["bounds_px"][0],
            reference_edges["bounds_px"][3] - reference_edges["bounds_px"][1])
        scale_report = {
            "scale_mm_per_px": round(scale, 6),
            "linear_scale_valid": linear_scale_valid,
            "reference_span_px": reference_span_px,
            "reference_span_mm_advisory": round(reference_span_px * scale, 4),
            "model_span_mm": max(model["bounds"]["size"]),
            "note": ("advisory only: the calibrated span and the full silhouette "
                     "bbox may describe different features"),
        }
    residuals = measurement_residuals(solved, measurements)
    diagnostic = []
    if best["iou"] > 0:
        diagnostic.append(best["iou"])
    if residuals["mean_eligible_deviation"] is not None:
        diagnostic.append(
            max(0.0, 1.0 - min(1.0, residuals["mean_eligible_deviation"])))
    return {
        "schema_version": RECONSTRUCTION_SCHEMA_VERSION,
        "kind": "reference_comparison",
        "reference_id": str((reference or {}).get("id") or ""),
        "view": chosen_view,
        "projection": projection,
        "projection_axes": list(axes),
        "component": str(component or ""),
        "engineering_valid": engineering_valid,
        "image_size_px": [image.width, image.height],
        "raster_size": size,
        "silhouette": {
            "edge_iou": best["iou"],
            "model_boundary_coverage": best["coverage"],
            "reference_edge_coverage": reference_coverage,
            "mirror": best["mirror"],
            "model_bounds_mm": model["bounds"],
            "reference_bounds_px": reference_edges["bounds_px"],
            "reference_components": reference_edges["components"],
            "edge_threshold": round(reference_edges["threshold"], 3),
            "model_part_count": model["part_count"],
            "model_triangle_count": model["triangle_count"],
        },
        "scale": scale_report,
        "measurements": residuals,
        "diagnostic_score": round(sum(diagnostic) / len(diagnostic), 4)
        if diagnostic else None,
        "checksum": str(solved.get("derived.checksum") or ""),
        "limitations": [
            "coarse fixed-resolution raster comparison, not sub-pixel metrology",
            "internal reference edges can dominate the largest edge component",
            "bounding-box normalisation and one horizontal mirror are the only alignment",
            "perspective or unrecognised views are never valid engineering comparisons",
            "image-derived measurements remain non-exact and cannot drive the spec silently",
        ],
        "can_mutate_spec": False,
    }


def build_proposal(spec: Spec, measurements: Iterable[Measurement | dict], *,
                   label: str = "measurement review proposal") -> dict:
    """Create an explicit, review-only spec diff from reviewed measurements."""
    ops: list[dict] = []
    blocked: list[dict] = []
    by_id: dict[str, dict] = {}
    for item in measurements:
        measurement = item if isinstance(item, Measurement) \
            else Measurement.from_dict(item)
        record = measurement.to_dict()
        by_id[measurement.id] = record
        proposal = measurement.spec_proposal()
        field = FIELDS.get(measurement.target)
        if not proposal["eligible_for_spec_review"]:
            blocked.append({"measurement_id": measurement.id,
                            "target": measurement.target,
                            "reason": proposal["reason"]})
            continue
        if field is None or field.get("unit") != "mm":
            blocked.append({"measurement_id": measurement.id,
                            "target": measurement.target,
                            "reason": "target is not a millimetre-valued spec field"})
            continue
        if measurement.target.startswith("derived.") \
                or measurement.target in spec.locks:
            blocked.append({"measurement_id": measurement.id,
                            "target": measurement.target,
                            "reason": "field is derived or locked"})
            continue
        ops.append({
            "op": "replace",
            "path": measurement.target,
            "value": measurement.value,
            "from": spec.get(measurement.target),
            "measurement_id": measurement.id,
            "note": f"{measurement.status} evidence from {measurement.method or 'manual entry'}",
        })
    ops.sort(key=lambda item: item["path"])
    return {
        "schema_version": RECONSTRUCTION_SCHEMA_VERSION,
        "kind": "spec_proposal",
        "id": new_report_id("proposal"),
        "label": label,
        "baseline": {
            "checksum": str(spec.get("derived.checksum") or ""),
            "name": str(spec.get("meta.name") or ""),
        },
        "ops": ops,
        "blocked": blocked,
        "measurements": by_id,
        "reviewed": False,
        "approved": False,
        "requires_human_review": True,
        "can_mutate_spec": False,
        "created_at": round(time.time(), 3),
    }


def candidate_from_proposal(spec: Spec, proposal: dict) -> tuple[Spec, list[dict], list[dict]]:
    """Apply reviewed ops to a *copy* using provenance-aware Spec writes."""
    candidate = spec.copy()
    applied: list[dict] = []
    skipped: list[dict] = []
    measurements = proposal.get("measurements") or {}
    for op in proposal.get("ops") or []:
        path = str(op.get("path") or "")
        field = FIELDS.get(path)
        if field is None or field.get("unit") != "mm" \
                or path.startswith("derived."):
            skipped.append({"path": path, "reason": "not a writable mm field"})
            continue
        if path in candidate.locks:
            skipped.append({"path": path, "reason": "locked field"})
            continue
        if "value" not in op:
            skipped.append({"path": path, "reason": "missing value"})
            continue
        before = candidate.get(path)
        evidence = measurements.get(str(op.get("measurement_id") or ""), {})
        ok = candidate.set(
            path, op["value"], tag="reviewed_evidence",
            source=str(op.get("measurement_id") or ""),
            note=str(op.get("note") or evidence.get("method") or "reviewed measurement"))
        if not ok:
            skipped.append({"path": path, "reason": "write refused"})
            continue
        applied.append({"path": path, "from": before, "to": candidate.get(path),
                        "measurement_id": str(op.get("measurement_id") or "")})
    return candidate, applied, skipped


def refinement_budget(value: Any) -> int:
    return _clamp_int(value, MIN_REFINE_ITERATIONS, MAX_REFINE_ITERATIONS, 4)


def refine(spec: Spec, measurements: Iterable[Measurement | dict], *,
           max_iterations: int = 4) -> dict:
    """Bounded deterministic search for a better measurement-consistent spec.

    Every trial goes through :func:`optimise.build_candidate` (solver, mesh
    builder and verifier).  The best candidate is returned as an explicit diff;
    the input ``Spec`` is never changed and no studio state is touched.
    """
    items = [item if isinstance(item, Measurement) else Measurement.from_dict(item)
             for item in measurements]
    budget = refinement_budget(max_iterations)
    proposal = build_proposal(spec, items, label="bounded refinement result")
    baseline_score = measurement_residuals(spec, items)["mean_eligible_deviation"]
    baseline = spec.copy()
    current = spec.copy()
    current_score = baseline_score
    applied: list[dict] = []
    trace: list[dict] = []
    remaining = list(proposal["ops"])
    iterations = 0
    for _ in range(min(budget, len(remaining))):
        best = None
        for op in remaining:
            trial = optimise.build_candidate(
                current, [{"path": op["path"], "value": op["value"]}],
                label="measurement refinement")
            if trial["error"] or not trial["applied"]:
                continue
            score = measurement_residuals(trial["spec"], items)["mean_eligible_deviation"]
            if score is None:
                continue
            check_report = check_summary(trial["checks"])
            if check_report.get("fail", 0):
                continue
            if current_score is None or score < current_score - 1e-9:
                if best is None or score < best["score"] - 1e-9:
                    best = {"op": op, "score": score, "trial": trial}
        iterations += 1
        if best is None:
            break
        op = best["op"]
        current = best["trial"]["spec"]
        current_score = best["score"]
        applied.append({
            "path": op["path"], "from": op.get("from"),
            "value": op["value"], "to": op["value"],
            "measurement_id": op.get("measurement_id"),
        })
        remaining = [item for item in remaining if item["path"] != op["path"]]
        trace.append({
            "iteration": iterations, "path": op["path"],
            "score": round(current_score, 6),
            "checksum": str(current.get("derived.checksum") or ""),
        })
    diff = []
    for item in applied:
        before = baseline.get(item["path"])
        after = current.get(item["path"])
        if before != after:
            diff.append({"path": item["path"], "from": before, "to": after})
    failed = [item for item in proposal["blocked"]]
    # Proposal ops are addressed by ``path``; blocked rows use ``target``.
    # Both shapes reach this report, so keep the field that is actually present.
    failed += [{"target": op.get("target") or op.get("path") or "",
                "reason": "not used by refinement"} for op in remaining]
    return {
        "schema_version": RECONSTRUCTION_SCHEMA_VERSION,
        "kind": "refinement",
        "id": new_report_id("refine"),
        "label": "bounded measurement refinement",
        "baseline": {
            "checksum": str(baseline.get("derived.checksum") or ""),
            "score": baseline_score,
        },
        "best": {
            "checksum": str(current.get("derived.checksum") or ""),
            "score": current_score,
            "improvement": (None if baseline_score is None or current_score is None
                            else round(baseline_score - current_score, 6)),
        },
        "max_iterations": budget,
        "iterations": iterations,
        "trace": trace,
        "ops": applied,
        "diff": diff,
        "not_applied": failed,
        "candidate_spec": current.to_dict(),
        "reviewed": False,
        "approved": False,
        "requires_human_review": True,
        "can_mutate_spec": False,
    }
