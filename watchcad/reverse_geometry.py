"""Multi-view alignment and bounded reconstruction planning.

Nothing in this module creates geometry directly.  It reads existing evidence,
proposes explicit alignment and spec operations, and leaves canonical mutation
to the existing solve/verify/commit path.  Mesh evidence remains non-parametric;
a reconstruction plan never promotes an imported mesh to a CAD solid.
"""

from __future__ import annotations

import copy
import math
import time
from typing import Any, Iterable

from .components import COMPONENTS
from .measurements import Measurement, MeasurementError
from .schema import FIELDS

GEOMETRY_SCHEMA_VERSION = 1

STRATEGY_PARAMETRIC = "parametric"
STRATEGY_MESH = "mesh"
STRATEGY_HYBRID = "hybrid"
STRATEGY_CHOICES = (STRATEGY_PARAMETRIC, STRATEGY_MESH, STRATEGY_HYBRID)

MAX_PLAN_OPS = 8
MAX_RELATIVE_CHANGE = 0.15
MIN_REVIEW_NOTE = 8


class GeometryError(ValueError):
    """Raised for an unsafe or internally inconsistent reconstruction plan."""


def new_id(prefix: str = "geo") -> str:
    import uuid
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _vector(value: Any, length: int) -> list[float] | None:
    if value in (None, ""):
        return None
    items = list(value or [])
    if len(items) != length:
        return None
    out: list[float] = []
    for item in items:
        number = _finite(item)
        if number is None:
            return None
        out.append(number)
    return out


def _anchors(view: dict) -> dict[str, tuple[float, float]]:
    result: dict[str, tuple[float, float]] = {}
    for item in view.get("anchors") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("id") or "").strip()
        point = _vector(item.get("point_px") or item.get("point"), 2)
        if key and point is not None:
            result[key] = (point[0], point[1])
    return result


def _similarity(source: list[tuple[float, float]],
                target: list[tuple[float, float]]) -> dict | None:
    """Least-squares 2D similarity transform with an RMS residual."""
    if len(source) != len(target) or len(source) < 2:
        return None
    n = float(len(source))
    sx = sum(point[0] for point in source) / n
    sy = sum(point[1] for point in source) / n
    tx = sum(point[0] for point in target) / n
    ty = sum(point[1] for point in target) / n
    dot = cross = power = 0.0
    for (ax, ay), (bx, by) in zip(source, target):
        u, v = ax - sx, ay - sy
        p, q = bx - tx, by - ty
        dot += u * p + v * q
        cross += u * q - v * p
        power += u * u + v * v
    if power <= 1e-12:
        return None
    angle = math.atan2(cross, dot)
    cosine, sine = math.cos(angle), math.sin(angle)
    scale = (dot * cosine + cross * sine) / power
    if not math.isfinite(scale) or abs(scale) <= 1e-9:
        return None
    residuals = []
    for (ax, ay), (bx, by) in zip(source, target):
        u, v = ax - sx, ay - sy
        px = tx + scale * (cosine * u - sine * v)
        py = ty + scale * (sine * u + cosine * v)
        residuals.append(math.hypot(px - bx, py - by))
    rms = math.sqrt(sum(value * value for value in residuals) / n)
    return {
        "scale": round(scale, 6),
        "rotation_deg": round(math.degrees(angle), 4),
        "translation_px": [round(tx - scale * (cosine * sx - sine * sy), 4),
                           round(ty - scale * (sine * sx + cosine * sy), 4)],
        "rms_px": round(rms, 4),
        "residuals_px": [round(value, 4) for value in residuals],
    }


def alignment_report(views: Iterable[dict]) -> dict:
    """Align declared views by explicit transform, calibration or shared anchors."""
    items = [dict(view) for view in (views or []) if isinstance(view, dict)]
    if not items:
        raise GeometryError("at least one view is required for alignment")
    anchor_maps = [_anchors(view) for view in items]
    explicit = [index for index, view in enumerate(items)
                if view.get("transform") not in (None, "") or view.get("homography")]
    if explicit:
        anchor_index = explicit[0]
    else:
        anchor_index = max(range(len(items)), key=lambda index: len(anchor_maps[index]))
    base = items[anchor_index]
    base_projection = str(base.get("projection") or "unknown")
    rows: list[dict] = []
    for index, view in enumerate(items):
        row: dict = {
            "view_id": str(view.get("id") or view.get("reference_id")
                           or f"view_{index + 1}"),
            "reference_id": str(view.get("reference_id") or ""),
            "asset_id": str(view.get("asset_id") or ""),
            "projection": str(view.get("projection") or "unknown"),
        }
        if index == anchor_index:
            row.update({
                "status": "anchor",
                "transform_source": str(view.get("transform_source") or "declared anchor"),
                "transform": view.get("transform"),
                "residual_px": 0.0,
                "confidence": 1.0 if view.get("transform") else 0.6,
                "reason": "anchor for this alignment; not validated by other views",
            })
        else:
            transform = view.get("transform")
            homography = view.get("homography")
            if transform not in (None, ""):
                row.update({
                    "status": "declared",
                    "transform": transform,
                    "transform_source": str(view.get("transform_source") or "declared"),
                    "residual_px": None,
                    "confidence": 0.5,
                    "reason": "user-declared transform; not independently verified",
                })
            elif homography:
                row.update({
                    "status": "calibrated",
                    "homography": homography,
                    "transform_source": "calibration homography",
                    "residual_px": _finite(view.get("residual_px")),
                    "confidence": 0.7,
                    "reason": "calibration-derived mapping; projection eligibility still applies",
                })
            else:
                shared = sorted(set(anchor_maps[anchor_index]) & set(anchor_maps[index]))
                if len(shared) < 2 or base_projection != row["projection"]:
                    row.update({
                        "status": "unresolved",
                        "transform": None,
                        "residual_px": None,
                        "confidence": 0.0,
                        "reason": (
                            "fewer than two shared anchors or mismatched projections; "
                            "no transform is invented"),
                        "shared_anchors": shared,
                    })
                else:
                    fit = _similarity(
                        [anchor_maps[anchor_index][key] for key in shared],
                        [anchor_maps[index][key] for key in shared])
                    if fit is None:
                        row.update({
                            "status": "unresolved", "transform": None,
                            "residual_px": None, "confidence": 0.0,
                            "reason": "anchor geometry is degenerate",
                            "shared_anchors": shared,
                        })
                    else:
                        row.update({
                            "status": "aligned",
                            "transform": fit,
                            "transform_source": "shared anchors",
                            "residual_px": fit["rms_px"],
                            "confidence": round(
                                max(0.1, 0.85 - fit["rms_px"] / 100.0), 4),
                            "reason": "2D similarity fit from shared anchors",
                            "shared_anchors": shared,
                        })
        rows.append(row)
    resolved = [row for row in rows if row["status"] in ("anchor", "aligned")]
    return {
        "schema_version": GEOMETRY_SCHEMA_VERSION,
        "kind": "re_alignment",
        "id": new_id("align"),
        "view_count": len(items),
        "anchor_view": str(base.get("id") or f"view_{anchor_index + 1}"),
        "views": rows,
        "resolved_count": len(resolved),
        "mean_residual_px": (
            round(sum(float(row["residual_px"]) for row in resolved) / len(resolved), 4)
            if resolved else None),
        "multi_view": len(items) > 1,
        "engineering_valid": all(
            str(view.get("projection") or "unknown") == "orthographic"
            for view in items),
        "can_mutate_spec": False,
        "limitations": [
            "Alignment does not recover hidden depth or unseen surfaces.",
            "Declared transforms are recorded, not independently validated.",
            "Perspective photographs are not orthographic engineering views.",
        ],
        "created_at": round(time.time(), 3),
    }


def _component_scope(component: str, path: str) -> bool:
    key = str(component or "").strip()
    if not key:
        return True
    definition = COMPONENTS.get(key)
    if definition is None:
        return False
    if path in definition.fields:
        return True
    return any(path.startswith(prefix) for prefix in
               [str(item) + "." for item in definition.parts])


def _bounded_op(path: str, before: Any, proposed: Any, *, measurement: dict,
                component: str) -> dict | None:
    before_number, proposed_number = _finite(before), _finite(proposed)
    if before_number is None or proposed_number is None:
        return None
    if not _component_scope(component, path):
        return None
    relative = abs(proposed_number - before_number) / max(abs(before_number), 1e-9)
    if relative > MAX_RELATIVE_CHANGE:
        return None
    status = str(measurement.get("status") or "unknown")
    if status in ("unknown", "assumed"):
        return None
    evidence = [str(measurement.get("id") or "")]
    if measurement.get("reference_id"):
        evidence.append(str(measurement["reference_id"]))
    return {
        "path": path,
        "current": before_number,
        "proposed": proposed_number,
        "value": proposed_number,
        "delta": round(proposed_number - before_number, 6),
        "relative_change": round(relative, 6),
        "bounded": True,
        "reason": "reviewed measurement differs from the canonical value",
        "evidence": [item for item in evidence if item],
        "expected_effect": "changes one writable millimetre field after solve and verify",
        "accuracy_status": status,
        "confidence": _finite(measurement.get("confidence")) or 0.0,
        "measurement_id": str(measurement.get("id") or ""),
    }


def reconstruction_plan(spec, *, strategy: str = STRATEGY_PARAMETRIC,
                        evidence: dict | None = None, alignment: dict | None = None,
                        measurements: Iterable[dict] = (), component: str = "") -> dict:
    """Create an explicit, bounded, review-only reconstruction plan."""
    strategy = str(strategy or STRATEGY_PARAMETRIC).strip().lower()
    if strategy not in STRATEGY_CHOICES:
        raise GeometryError(f"unsupported reconstruction strategy {strategy!r}")
    evidence = evidence or {}
    ops: list[dict] = []
    skipped: list[dict] = []
    if strategy in (STRATEGY_PARAMETRIC, STRATEGY_HYBRID):
        for measurement in measurements or []:
            record = dict(measurement)
            try:
                item = record if isinstance(record, Measurement) \
                    else Measurement.from_dict(record)
            except (MeasurementError, ValueError, TypeError):
                continue
            if item.value is None or item.status in ("unknown", "assumed"):
                skipped.append({"target": item.target, "reason": "no defensible value"})
                continue
            field = FIELDS.get(item.target)
            if field is None or field.get("unit") != "mm" \
                    or str(item.target).startswith("derived."):
                skipped.append({"target": item.target, "reason": "not a writable mm field"})
                continue
            before = spec.get(item.target)
            op = _bounded_op(
                item.target, before, item.value, measurement=record,
                component=component)
            if op is None:
                skipped.append({
                    "target": item.target,
                    "reason": "outside component scope or bounded change limit",
                })
                continue
            if any(existing["path"] == op["path"] for existing in ops):
                skipped.append({"target": item.target, "reason": "duplicate field"})
                continue
            ops.append(op)
            if len(ops) >= MAX_PLAN_OPS:
                break
    mesh_assets = [
        asset for asset in (evidence.get("assets") or [])
        if (asset.get("metadata") or {}).get("geometry_role")
        in ("imported_mesh", "imported_assembly", "reconstructed_mesh")
    ]
    steps: list[dict] = []
    if strategy in (STRATEGY_MESH, STRATEGY_HYBRID):
        for asset in mesh_assets[:8]:
            steps.append({
                "asset_id": str(asset.get("id") or ""),
                "filename": str(asset.get("filename") or ""),
                "action": "confirm units and transform, then align and compare silhouettes",
                "parametric": False,
                "manufacturing_ready": False,
            })
    return {
        "schema_version": GEOMETRY_SCHEMA_VERSION,
        "kind": "re_geometry_plan",
        "id": new_id("plan"),
        "strategy": strategy,
        "component": str(component or ""),
        "baseline": {
            "checksum": str(spec.get("derived.checksum") or ""),
        },
        "alignment_id": str((alignment or {}).get("id") or ""),
        "ops": ops,
        "diff": [{"path": item["path"], "current": item["current"],
                  "proposed": item["proposed"], "reason": item["reason"]}
                 for item in ops],
        "skipped": skipped,
        "mesh_steps": steps,
        "limits": {
            "max_ops": MAX_PLAN_OPS,
            "max_relative_change": MAX_RELATIVE_CHANGE,
        },
        "reviewed": False,
        "approved": False,
        "requires_human_review": True,
        "can_mutate_spec": False,
        "limitations": [
            "A mesh strategy produces a non-parametric reconstruction only.",
            "Comparison is silhouette/measurement diagnostics, not certified metrology.",
            "Bounded operations never touch locked or non-millimetre fields.",
        ],
        "created_at": round(time.time(), 3),
    }


def approve_plan(plan: dict, *, reviewed: bool, approved: bool,
                 note: str, reviewer: str = "user") -> dict:
    """Record explicit human review; never infer approval from evidence."""
    if not isinstance(plan, dict) or plan.get("kind") != "re_geometry_plan":
        raise GeometryError("a geometry plan is required")
    if not reviewed or not approved:
        raise GeometryError("explicit reviewed and approved flags are required")
    if len(_text(note, 2000)) < MIN_REVIEW_NOTE:
        raise GeometryError(
            f"a review note of at least {MIN_REVIEW_NOTE} characters is required")
    record = copy.deepcopy(plan)
    record["reviewed"] = True
    record["approved"] = True
    record["review"] = {
        "reviewer": _text(reviewer, 120) or "user",
        "note": _text(note, 2000),
        "reviewed_at": round(time.time(), 3),
    }
    record["can_mutate_spec"] = False
    return record


def candidate_from_plan(spec, plan: dict) -> tuple[Any, list[dict], list[dict]]:
    """Apply reviewed bounded ops to a copy using provenance-aware spec writes."""
    if not isinstance(plan, dict) or plan.get("kind") != "re_geometry_plan":
        raise GeometryError("a geometry plan is required")
    if not plan.get("reviewed") or not plan.get("approved"):
        raise GeometryError("the plan has not been explicitly reviewed and approved")
    candidate = spec.copy()
    applied: list[dict] = []
    skipped: list[dict] = []
    for op in plan.get("ops") or []:
        path = str(op.get("path") or "")
        field = FIELDS.get(path)
        if field is None or field.get("unit") != "mm" \
                or path.startswith("derived."):
            skipped.append({"path": path, "reason": "not a writable mm field"})
            continue
        if path in candidate.locks:
            skipped.append({"path": path, "reason": "locked field"})
            continue
        value = _finite(op.get("value", op.get("proposed")))
        before = _finite(candidate.get(path))
        if value is None or before is None:
            skipped.append({"path": path, "reason": "non-finite value"})
            continue
        relative = abs(value - before) / max(abs(before), 1e-9)
        if relative > MAX_RELATIVE_CHANGE:
            skipped.append({"path": path, "reason": "change exceeds the plan bound"})
            continue
        written = candidate.set(
            path, value, tag="reviewed_reconstruction",
            source=str(op.get("measurement_id") or ""),
            note=_text((plan.get("review") or {}).get("note") or "reviewed plan", 240))
        if not written:
            skipped.append({"path": path, "reason": "write refused"})
            continue
        applied.append({
            "path": path, "from": before, "to": value,
            "measurement_id": str(op.get("measurement_id") or ""),
        })
    return candidate, applied, skipped


def diff_report(plan: dict, *, applied: list[dict], skipped: list[dict]) -> dict:
    """Keep the current/proposed diff and the explicit reasons inspectable."""
    return {
        "schema_version": GEOMETRY_SCHEMA_VERSION,
        "plan_id": str(plan.get("id") or ""),
        "strategy": str(plan.get("strategy") or ""),
        "diff": [{
            "path": item["path"], "current": item.get("from"),
            "proposed": item.get("to"), "applied": True,
        } for item in applied] + [{
            "path": item.get("path", ""), "current": None, "proposed": None,
            "applied": False, "reason": item.get("reason", "skipped"),
        } for item in skipped],
        "applied_count": len(applied),
        "skipped_count": len(skipped),
        "review": dict(plan.get("review") or {}),
    }
