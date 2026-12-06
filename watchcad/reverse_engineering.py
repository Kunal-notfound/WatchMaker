"""Reverse-engineering project records and evidence-data helpers.

This module is the data foundation for rebuilding a physical watch from
evidence.  It deliberately does *not* implement metrology, vision, CAD or
mechanism inference.  Those belong in later phases and must remain replaceable
adapters.  What lives here is the shared, inspectable record structure that
connects existing reference assets, calibrations, measurements, analysis
reports, the component registry and the canonical design session.

Rules enforced here:

* A reverse-engineering project is bound to exactly one canonical design
  session.  It does not create a second source of truth.
* Evidence records keep their own provenance.  This module adds grouping and
  review metadata, not geometry.
* Imported meshes stay ``imported_mesh`` records.  Nothing here promotes a mesh
  to a parametric or manufacturing-ready solid.
* Disagreements between measurements are reported, never averaged away.
"""

from __future__ import annotations

import copy
import math
import time
from typing import Any, Iterable

from .measurements import Measurement, MeasurementError, normalise_interval

RE_SCHEMA_VERSION = 1

STAGE_PROJECT = "project"
STAGE_REFERENCES = "references"
STAGE_METROLOGY = "metrology"
STAGE_FEATURES = "features"
STAGE_GEOMETRY = "geometry"
STAGE_COMPONENTS = "components"
STAGE_MECHANICS = "mechanics"
STAGE_VALIDATION = "validation"
STAGE_COMMIT = "commit"
WORKFLOW_STAGES: tuple[tuple[str, str], ...] = (
    (STAGE_PROJECT, "Project"),
    (STAGE_REFERENCES, "References"),
    (STAGE_METROLOGY, "Calibration & metrology"),
    (STAGE_FEATURES, "Feature extraction"),
    (STAGE_GEOMETRY, "Geometry reconstruction"),
    (STAGE_COMPONENTS, "Components & assembly"),
    (STAGE_MECHANICS, "Mechanical inference"),
    (STAGE_VALIDATION, "Validation"),
    (STAGE_COMMIT, "Canonical commit"),
)
STAGE_IDS = tuple(stage for stage, _ in WORKFLOW_STAGES)
STAGE_LABELS = dict(WORKFLOW_STAGES)

STAGE_NOT_STARTED = "not_started"
STAGE_IN_PROGRESS = "in_progress"
STAGE_COMPLETE = "complete"
STAGE_BLOCKED = "blocked"
STAGE_STATUS_CHOICES = (STAGE_NOT_STARTED, STAGE_IN_PROGRESS,
                        STAGE_COMPLETE, STAGE_BLOCKED)

SCOPE_EXTERIOR = "exterior"
SCOPE_MOVEMENT = "movement"
SCOPE_COMBINED = "combined"
SCOPE_CHOICES = (SCOPE_EXTERIOR, SCOPE_MOVEMENT, SCOPE_COMBINED)

ASSET_IMAGE = "image"
ASSET_DOCUMENT = "document"
ASSET_DRAWING = "drawing"
ASSET_MESH = "mesh"
ASSET_POINT_CLOUD = "point_cloud"
ASSET_MODEL = "model"
ASSET_OTHER = "other"
ASSET_KIND_CHOICES = (ASSET_IMAGE, ASSET_DOCUMENT, ASSET_DRAWING, ASSET_MESH,
                      ASSET_POINT_CLOUD, ASSET_MODEL, ASSET_OTHER)

ROLE_REFERENCE_ONLY = "reference_only"
ROLE_IMPORTED_MESH = "imported_mesh"
ROLE_IMPORTED_ASSEMBLY = "imported_assembly"
ROLE_RECONSTRUCTED_MESH = "reconstructed_mesh"
ROLE_PARAMETRIC_SOURCE = "parametric_source"
ROLE_UNKNOWN = "unknown"
GEOMETRY_ROLE_CHOICES = (
    ROLE_REFERENCE_ONLY, ROLE_IMPORTED_MESH, ROLE_IMPORTED_ASSEMBLY,
    ROLE_RECONSTRUCTED_MESH, ROLE_PARAMETRIC_SOURCE, ROLE_UNKNOWN,
)

# extension -> (kind, default geometry role).  The role is a conservative
# default for ingested files; a user may correct it, but ingestion never turns
# a scanned mesh into a parametric solid.
ASSET_EXTENSIONS: dict[str, tuple[str, str]] = {
    ".png": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".jpg": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".jpeg": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".webp": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".gif": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".bmp": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".pgm": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".ppm": (ASSET_IMAGE, ROLE_REFERENCE_ONLY),
    ".pdf": (ASSET_DOCUMENT, ROLE_REFERENCE_ONLY),
    ".stl": (ASSET_MESH, ROLE_IMPORTED_MESH),
    ".obj": (ASSET_MESH, ROLE_IMPORTED_MESH),
    ".glb": (ASSET_MODEL, ROLE_IMPORTED_ASSEMBLY),
    ".gltf": (ASSET_MODEL, ROLE_IMPORTED_ASSEMBLY),
    ".ply": (ASSET_POINT_CLOUD, ROLE_IMPORTED_MESH),
    ".xyz": (ASSET_POINT_CLOUD, ROLE_IMPORTED_MESH),
    ".step": (ASSET_MODEL, ROLE_PARAMETRIC_SOURCE),
    ".stp": (ASSET_MODEL, ROLE_PARAMETRIC_SOURCE),
}


class REError(ValueError):
    """Raised when reverse-engineering metadata is internally inconsistent."""


def new_re_project_id() -> str:
    import uuid
    return "re_" + uuid.uuid4().hex[:12]


def _clean_text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def normalise_components(values: Iterable[Any]) -> list[str]:
    """Resolve component names through the one canonical component registry."""
    from .components import UnknownComponent, resolve_component

    result: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text:
            continue
        try:
            component = resolve_component(text)
        except UnknownComponent as exc:
            raise REError(str(exc)) from exc
        if component is None:
            raise REError(f"unknown component {text!r}")
        if component.id not in result:
            result.append(component.id)
    return result


def normalise_transform(value: Any) -> list | None:
    """Return a 4x4 transform, or ``None`` when the transform is unknown."""
    if value in (None, ""):
        return None
    rows = list(value or [])
    if len(rows) == 16 and all(not isinstance(row, (list, tuple)) for row in rows):
        rows = [rows[0:4], rows[4:8], rows[8:12], rows[12:16]]
    if len(rows) != 4 or any(len(list(row or [])) != 4 for row in rows):
        raise REError("transform must be a 4x4 matrix or 16 numbers")
    matrix: list[list[float]] = []
    for row in rows:
        values: list[float] = []
        for item in row:
            try:
                number = float(item)
            except (TypeError, ValueError) as exc:
                raise REError("transform values must be numeric") from exc
            if not math.isfinite(number):
                raise REError("transform values must be finite")
            values.append(number)
        matrix.append(values)
    return matrix


def create_project(session_id: str, *, title: str = "Untitled reconstruction",
                   subject_scope: str = SCOPE_COMBINED,
                   physical_subject: str = "", goal: str = "",
                   stage: str = STAGE_PROJECT, notes: str = "",
                   project_id: str | None = None) -> dict:
    """Create a project bound to an existing canonical design session."""
    sid = str(session_id or "").strip()
    if not sid:
        raise REError("a canonical design session is required")
    stamp = round(time.time(), 3)
    record = {
        "schema_version": RE_SCHEMA_VERSION,
        "id": project_id or new_re_project_id(),
        "session_id": sid,
        "title": _clean_text(title, 120) or "Untitled reconstruction",
        "subject_scope": str(subject_scope or SCOPE_COMBINED),
        "physical_subject": _clean_text(physical_subject, 240),
        "goal": _clean_text(goal, 400),
        "stage": str(stage or STAGE_PROJECT),
        # The selected starting stage is already active; later stages stay
        # unknown rather than being pre-completed.
        "stage_status": {
            str(stage or STAGE_PROJECT): STAGE_IN_PROGRESS,
        },
        "notes": str(notes or ""),
        "created_at": stamp,
        "updated_at": stamp,
    }
    validate_project(record)
    return record


def validate_project(record: dict) -> list[str]:
    errors: list[str] = []
    if not str(record.get("session_id") or "").strip():
        errors.append("a canonical design session is required")
    if record.get("subject_scope") not in SCOPE_CHOICES:
        errors.append(f"unsupported subject scope {record.get('subject_scope')!r}")
    if record.get("stage") not in STAGE_IDS:
        errors.append(f"unsupported workflow stage {record.get('stage')!r}")
    status = record.get("stage_status")
    if not isinstance(status, dict):
        errors.append("stage_status must be an object")
    else:
        for stage, value in status.items():
            if stage not in STAGE_IDS:
                errors.append(f"unknown workflow stage {stage!r}")
            if value not in STAGE_STATUS_CHOICES:
                errors.append(f"unsupported status {value!r} for stage {stage!r}")
    return errors


def update_project(project: dict, patch: dict) -> dict:
    """Apply an explicit metadata patch without mutating the input record."""
    allowed = {
        "title", "subject_scope", "physical_subject", "goal", "stage",
        "stage_status", "notes",
    }
    unknown = set(patch or {}) - allowed
    if unknown:
        raise REError("unsupported project fields: " + ", ".join(sorted(unknown)))
    record = copy.deepcopy(dict(project or {}))
    for key, value in (patch or {}).items():
        if key == "stage_status":
            if not isinstance(value, dict):
                raise REError("stage_status must be an object")
            status = dict(record.get("stage_status") or {})
            for stage, state in value.items():
                if stage not in STAGE_IDS:
                    raise REError(f"unknown workflow stage {stage!r}")
                if state not in STAGE_STATUS_CHOICES:
                    raise REError(f"unsupported status {state!r} for stage {stage!r}")
                status[stage] = state
            record["stage_status"] = status
        elif key == "title":
            record[key] = _clean_text(value, 120) or "Untitled reconstruction"
        elif key in ("physical_subject", "goal"):
            record[key] = _clean_text(value, 400 if key == "goal" else 240)
        else:
            record[key] = value
    record["schema_version"] = RE_SCHEMA_VERSION
    record["updated_at"] = round(time.time(), 3)
    errors = validate_project(record)
    if errors:
        raise REError("; ".join(errors))
    return record


def asset_metadata(filename: str, *, kind: str = ASSET_OTHER,
                   geometry_role: str = ROLE_UNKNOWN, units: str = "unknown",
                   coordinate_system: str = "unknown", transform: Any = None,
                   hierarchy: Any = None, source: str = "", source_url: str = "",
                   original_asset_reference: str = "", components: Iterable[Any] = (),
                   notes: str = "") -> dict:
    """Build provenance metadata for a stored raw asset.

    ``units`` and ``coordinate_system`` stay explicitly unknown until the user
    supplies them; a missing transform is stored as ``None`` rather than an
    invented identity matrix.
    """
    if kind not in ASSET_KIND_CHOICES:
        raise REError(f"unsupported asset kind {kind!r}")
    if geometry_role not in GEOMETRY_ROLE_CHOICES:
        raise REError(f"unsupported geometry role {geometry_role!r}")
    if kind in (ASSET_MESH, ASSET_POINT_CLOUD) \
            and geometry_role in (ROLE_REFERENCE_ONLY, ROLE_PARAMETRIC_SOURCE):
        raise REError(
            "a mesh or point-cloud asset cannot silently become reference-only "
            "evidence or a parametric source")
    if kind == ASSET_MODEL and geometry_role == ROLE_REFERENCE_ONLY:
        raise REError("a model asset cannot be demoted to reference-only evidence")
    return {
        "schema_version": RE_SCHEMA_VERSION,
        "filename": str(filename or ""),
        "kind": kind,
        "geometry_role": geometry_role,
        "parametric": False,
        "manufacturing_ready": False,
        "units": str(units or "unknown"),
        "coordinate_system": str(coordinate_system or "unknown"),
        "transform": normalise_transform(transform),
        "transform_known": transform not in (None, ""),
        "hierarchy": copy.deepcopy(hierarchy or []),
        "source": str(source or ""),
        "source_url": str(source_url or ""),
        "original_asset_reference": str(original_asset_reference or ""),
        "components": normalise_components(components),
        "notes": str(notes or ""),
    }


def update_asset_metadata(current: dict, patch: dict) -> dict:
    allowed = {
        "kind", "geometry_role", "units", "coordinate_system", "transform",
        "hierarchy", "source", "source_url", "original_asset_reference",
        "components", "notes",
    }
    unknown = set(patch or {}) - allowed
    if unknown:
        raise REError("unsupported asset metadata fields: " + ", ".join(sorted(unknown)))
    record = copy.deepcopy(dict(current or {}))
    for key, value in (patch or {}).items():
        if key == "transform":
            record["transform"] = normalise_transform(value)
            record["transform_known"] = value not in (None, "")
        elif key == "components":
            record["components"] = normalise_components(value)
        else:
            record[key] = value
    record["schema_version"] = RE_SCHEMA_VERSION
    errors = []
    if record.get("kind") not in ASSET_KIND_CHOICES:
        errors.append(f"unsupported asset kind {record.get('kind')!r}")
    if record.get("geometry_role") not in GEOMETRY_ROLE_CHOICES:
        errors.append(f"unsupported geometry role {record.get('geometry_role')!r}")
    if record.get("kind") in (ASSET_MESH, ASSET_POINT_CLOUD) \
            and record.get("geometry_role") in (
                ROLE_REFERENCE_ONLY, ROLE_PARAMETRIC_SOURCE):
        errors.append("mesh or point-cloud assets cannot be promoted to parametric solids")
    if record.get("kind") == ASSET_MODEL \
            and record.get("geometry_role") == ROLE_REFERENCE_ONLY:
        errors.append("a model asset cannot be demoted to reference-only evidence")
    if errors:
        raise REError("; ".join(errors))
    record["parametric"] = False
    if record.get("geometry_role") != ROLE_IMPORTED_ASSEMBLY:
        record["manufacturing_ready"] = False
    return record


def correct_measurement(current: dict | Measurement, patch: dict) -> Measurement:
    """Apply a human correction to an existing measurement record."""
    allowed = {
        "target", "value", "status", "method", "unit", "reference_id",
        "calibration_id", "component", "confidence", "uncertainty",
        "provenance", "note",
    }
    unknown = set(patch or {}) - allowed
    if unknown:
        raise REError("unsupported measurement fields: " + ", ".join(sorted(unknown)))
    item = current if isinstance(current, Measurement) \
        else Measurement.from_dict(current)
    data = item.to_dict()
    for key, value in (patch or {}).items():
        data[key] = value
    data["id"] = item.id
    data["created_at"] = item.created_at
    try:
        corrected = Measurement.from_dict(data)
    except MeasurementError as exc:
        raise REError(str(exc)) from exc
    return corrected


def _measurement_interval(record: dict) -> tuple[float, float] | None:
    try:
        item = Measurement.from_dict(record)
    except (MeasurementError, ValueError, TypeError):
        return None
    interval = normalise_interval(dict(record.get("uncertainty") or {}))
    lower, upper = interval.get("lower_mm"), interval.get("upper_mm")
    if item.value is None or lower is None or upper is None:
        return (item.value, item.value) if item.value is not None else None
    return (item.value + lower, item.value + upper)


def measurement_disagreements(records: Iterable[dict],
                              *, relative_tolerance: float = 0.02) -> dict:
    """Report, never resolve, conflicting measurements for the same target."""
    groups: dict[str, list[dict]] = {}
    for record in records or []:
        target = str(record.get("target") or "").strip()
        if not target:
            continue
        groups.setdefault(target.casefold(), []).append(dict(record))

    tolerance = max(0.0, float(relative_tolerance or 0.0))
    disagreements: list[dict] = []
    for rows in groups.values():
        values = [float(row["value"]) for row in rows
                  if row.get("value") is not None
                  and isinstance(row.get("value"), (int, float))]
        if len(values) < 2:
            continue
        low, high = min(values), max(values)
        spread = high - low
        scale = max(abs(low), abs(high), 1e-9)
        relative = spread / scale
        intervals = [_measurement_interval(row) for row in rows]
        bounded = [item for item in intervals if item is not None]
        common_low = max(item[0] for item in bounded) if bounded else None
        common_high = min(item[1] for item in bounded) if bounded else None
        intervals_overlap = bool(
            bounded and common_low is not None and common_high is not None
            and common_low <= common_high)
        statuses = sorted({str(row.get("status") or "unknown") for row in rows})
        reasons: list[str] = []
        if relative > tolerance:
            reasons.append("values differ beyond relative tolerance")
        if not intervals_overlap:
            reasons.append("uncertainty intervals do not overlap")
        if len(statuses) > 1:
            reasons.append("evidence classes differ")
        if not reasons:
            continue
        target = str(rows[0].get("target") or "")
        disagreements.append({
            "target": target,
            "value_count": len(values),
            "min_value": low,
            "max_value": high,
            "spread": spread,
            "relative_spread": relative,
            "uncertainty_overlap": intervals_overlap,
            "statuses": statuses,
            "reasons": reasons,
            "selected_value": None,
            "resolution": "unresolved",
            "measurements": [{
                "id": str(row.get("id") or ""),
                "value": row.get("value"),
                "unit": row.get("unit", "mm"),
                "status": row.get("status", "unknown"),
                "method": row.get("method", ""),
                "confidence": row.get("confidence", 0.0),
                "uncertainty": dict(row.get("uncertainty") or {}),
                "reference_id": str(row.get("reference_id") or ""),
                "component": str(row.get("component") or ""),
                "provenance": dict(row.get("provenance") or {}),
            } for row in rows],
        })
    disagreements.sort(key=lambda item: (-item["relative_spread"], item["target"]))
    return {
        "schema_version": RE_SCHEMA_VERSION,
        "count": len(disagreements),
        "relative_tolerance": tolerance,
        "disagreements": disagreements,
        "policy": (
            "Conflicting measurements are displayed together. No value is "
            "selected, averaged or committed automatically."),
    }


def workflow(project: dict, evidence: dict | None = None) -> dict:
    """Describe workflow stages and what evidence each stage currently has."""
    evidence = evidence or {}
    counts = {
        "references": len(evidence.get("references") or []),
        "assets": len(evidence.get("assets") or []),
        "calibrations": len(evidence.get("calibrations") or []),
        "measurements": len(evidence.get("measurements") or []),
        "features": len(evidence.get("feature_reports") or []),
        "vision_proposals": len(evidence.get("vision_proposals") or []),
        "geometry_plans": len(evidence.get("geometry_plans") or []),
        "mechanism_graphs": len(evidence.get("mechanism_graphs") or []),
        "validations": len(evidence.get("validation_reports") or []),
        "reviews": len(evidence.get("review_reports") or []),
        "jobs": len(evidence.get("job_reports") or []),
        "reconstruction": len(evidence.get("reconstruction_reports") or []),
        "engineering": len(evidence.get("engineering_reports") or []),
    }
    status = dict((project or {}).get("stage_status") or {})
    stages = []
    current = str((project or {}).get("stage") or STAGE_PROJECT)
    for stage_id, label in WORKFLOW_STAGES:
        state = status.get(stage_id, STAGE_NOT_STARTED)
        note = ""
        if stage_id == STAGE_REFERENCES and not counts["references"]:
            note = "No reference record yet."
        elif stage_id == STAGE_METROLOGY and not counts["measurements"]:
            note = "No provenance-aware measurement yet."
        elif stage_id == STAGE_FEATURES and not counts["features"]:
            note = "No deterministic feature report or reviewed vision proposal yet."
        elif stage_id == STAGE_GEOMETRY and not counts["geometry_plans"]:
            note = "No bounded reconstruction plan or alignment report yet."
        elif stage_id in (STAGE_COMPONENTS, STAGE_MECHANICS) \
                and not counts["mechanism_graphs"]:
            note = "No declared component records or constraint graph yet."
        elif stage_id == STAGE_VALIDATION and not counts["validations"]:
            note = "No validation or explicit commit authorization yet."
        elif stage_id == STAGE_COMMIT and not counts["reviews"]:
            note = "No validated authorization has been recorded yet."
        stages.append({
            "id": stage_id,
            "label": label,
            "status": state,
            "current": stage_id == current,
            "note": note,
            "implemented": True,
        })
    return {
        "schema_version": RE_SCHEMA_VERSION,
        "current": current,
        "stages": stages,
        "evidence_counts": counts,
        "implemented": [stage_id for stage_id, _ in WORKFLOW_STAGES],
    }


def evidence_index(store, session_id: str) -> dict:
    """Collect existing evidence records for a canonical design session."""
    assets = store.list_reference_assets(session_id)
    metadata = {row["asset_id"]: row for row in store.list_re_asset_metadata(session_id)}
    for asset in assets:
        asset["metadata"] = metadata.get(asset["id"], {})
    reports = store.list_reports(session_id)
    return {
        "session_id": session_id,
        "assets": assets,
        "references": store.list_references(session_id),
        "calibrations": store.list_calibrations(session_id),
        "measurements": store.list_measurements(session_id),
        "feature_reports": [
            row for row in reports
            if row.get("kind") in ("feature", "re_feature_report")
        ],
        "vision_proposals": [
            row for row in reports
            if row.get("kind") in ("re_vision_proposal", "re_vision_review")
        ],
        "geometry_plans": [
            row for row in reports
            if row.get("kind") in ("re_alignment", "re_geometry_plan",
                                   "re_geometry_approval", "re_geometry_commit",
                                   "re_rollback")
            or str(row.get("kind") or "").startswith("reconstruction")
        ],
        "mechanism_graphs": [
            row for row in reports
            if row.get("kind") in ("re_component", "re_mechanism", "re_mechanism_review")
        ],
        "validation_reports": [
            row for row in reports
            if row.get("kind") in ("re_review", "re_validation")
        ],
        "job_reports": [
            row for row in reports if row.get("kind") == "re_job"
        ],
        "reconstruction_reports": [
            row for row in reports
            if str(row.get("kind") or "").startswith("reconstruction")
            or row.get("kind") in (
                "reference_comparison", "spec_proposal", "refinement")
        ],
        "engineering_reports": [
            row for row in reports
            if str(row.get("kind") or "").startswith("engineering")
            or str(row.get("kind") or "") in (
                "tolerance", "readiness", "interference", "swept_volume",
                "calibre_geometry", "manual_approval")
        ],
        "all_reports": reports,
    }
