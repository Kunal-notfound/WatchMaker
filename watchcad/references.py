"""Reference-manager records for measurement-driven reconstruction.

A reference is evidence associated with a watch design session and, optionally,
with individual components.  It is not geometry.  Projections are typed
explicitly so a perspective photograph is never silently promoted to an
orthographic engineering drawing.
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Any

from .measurements import Measurement, make_measurement

REFERENCE_SCHEMA_VERSION = 1

VIEW_FRONT = "front"
VIEW_REAR = "rear"
VIEW_LEFT = "left"
VIEW_RIGHT = "right"
VIEW_TOP = "top"
VIEW_BOTTOM = "bottom"
VIEW_PERSPECTIVE = "perspective"
VIEW_CLOSE_UP = "close_up"
VIEW_MACRO = "macro"
VIEW_SECTION = "section"
VIEW_OTHER = "other"
# Evidence-facing aliases.  They are deliberately *not* added to the
# reconstruction projection table: a side, movement or custom view stays an
# advisory diagnostic unless the user selects a typed orthographic view that the
# deterministic projector actually understands.
VIEW_SIDE = "side"
VIEW_MOVEMENT = "movement"
VIEW_CUSTOM = "custom"
VIEW_CHOICES = (
    VIEW_FRONT, VIEW_REAR, VIEW_LEFT, VIEW_RIGHT, VIEW_TOP, VIEW_BOTTOM,
    VIEW_PERSPECTIVE, VIEW_CLOSE_UP, VIEW_MACRO, VIEW_SECTION, VIEW_OTHER,
    VIEW_SIDE, VIEW_MOVEMENT, VIEW_CUSTOM,
)

PROJECTION_ORTHOGRAPHIC = "orthographic"
PROJECTION_PERSPECTIVE = "perspective"
PROJECTION_UNKNOWN = "unknown"
PROJECTION_CHOICES = (
    PROJECTION_ORTHOGRAPHIC, PROJECTION_PERSPECTIVE, PROJECTION_UNKNOWN,
)

KIND_IMAGE = "image"
KIND_TECHNICAL_DRAWING = "technical_drawing"
KIND_PDF = "dimensioned_pdf"
KIND_SCAN = "3d_scan"
KIND_RENDER = "reference_render"
KIND_MEASUREMENT_SHEET = "measurement_sheet"
KIND_OTHER = "other"
KIND_CHOICES = (
    KIND_IMAGE, KIND_TECHNICAL_DRAWING, KIND_PDF, KIND_SCAN, KIND_RENDER,
    KIND_MEASUREMENT_SHEET, KIND_OTHER,
)


class ReferenceError(ValueError):
    """Raised when a reference record is internally inconsistent."""


def new_reference_id() -> str:
    import uuid
    return "ref_" + uuid.uuid4().hex[:12]


def new_asset_id() -> str:
    import uuid
    return "asset_" + uuid.uuid4().hex[:12]


@dataclass
class Reference:
    id: str
    session_id: str
    title: str = "Untitled reference"
    view: str = VIEW_PERSPECTIVE
    projection: str = PROJECTION_UNKNOWN
    kind: str = KIND_IMAGE
    asset_id: str = ""
    source: str = ""
    source_url: str = ""
    captured_at: str = ""
    retrieved_at: str = ""
    capture_conditions: dict = field(default_factory=dict)
    resolution: dict = field(default_factory=dict)
    known_dimensions: list[dict] = field(default_factory=list)
    components: list[str] = field(default_factory=list)
    calibration_ids: list[str] = field(default_factory=list)
    feature_ids: list[str] = field(default_factory=list)
    measurement_ids: list[str] = field(default_factory=list)
    confidence: float = 0.0
    notes: str = ""
    created_at: float = field(default_factory=lambda: round(time.time(), 3))
    updated_at: float = field(default_factory=lambda: round(time.time(), 3))

    def __post_init__(self) -> None:
        self.view = str(self.view or VIEW_OTHER)
        self.projection = str(self.projection or PROJECTION_UNKNOWN)
        self.kind = str(self.kind or KIND_OTHER)
        self.confidence = max(0.0, min(1.0, float(self.confidence or 0.0)))
        self.resolution = dict(self.resolution or {})
        self.capture_conditions = dict(self.capture_conditions or {})
        self.known_dimensions = [dict(item) for item in self.known_dimensions or []]
        self.components = [str(item) for item in self.components or [] if item]
        self.calibration_ids = [str(item) for item in self.calibration_ids or [] if item]
        self.feature_ids = [str(item) for item in self.feature_ids or [] if item]
        self.measurement_ids = [str(item) for item in self.measurement_ids or [] if item]
        errors = validate(self)
        if errors:
            raise ReferenceError("; ".join(errors))

    @property
    def is_orthographic(self) -> bool:
        return self.projection == PROJECTION_ORTHOGRAPHIC

    @property
    def may_support_linear_pixel_scale(self) -> bool:
        return self.is_orthographic and self.kind in (
            KIND_IMAGE, KIND_TECHNICAL_DRAWING, KIND_PDF,
            KIND_MEASUREMENT_SHEET, KIND_OTHER,
        )

    def engineering_confidence(self) -> float:
        """Projection-aware confidence; perspective evidence is discounted."""
        if self.projection == PROJECTION_PERSPECTIVE:
            return min(self.confidence, 0.35)
        if self.projection == PROJECTION_UNKNOWN:
            return min(self.confidence, 0.50)
        return self.confidence

    def to_dict(self) -> dict:
        data = {
            "schema_version": REFERENCE_SCHEMA_VERSION,
            "id": self.id,
            "session_id": self.session_id,
            "title": self.title,
            "view": self.view,
            "projection": self.projection,
            "kind": self.kind,
            "asset_id": self.asset_id,
            "source": self.source,
            "source_url": self.source_url,
            "captured_at": self.captured_at,
            "retrieved_at": self.retrieved_at,
            "capture_conditions": copy.deepcopy(self.capture_conditions),
            "resolution": copy.deepcopy(self.resolution),
            "known_dimensions": copy.deepcopy(self.known_dimensions),
            "components": list(self.components),
            "calibration_ids": list(self.calibration_ids),
            "feature_ids": list(self.feature_ids),
            "measurement_ids": list(self.measurement_ids),
            "confidence": self.confidence,
            "engineering_confidence": self.engineering_confidence(),
            "is_orthographic": self.is_orthographic,
            "may_support_linear_pixel_scale": self.may_support_linear_pixel_scale,
            "notes": self.notes,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Reference":
        payload = dict(data or {})
        fields = {key: payload[key] for key in cls.__dataclass_fields__
                  if key != "schema_version" and key in payload}
        return cls(**fields)


def validate(reference: Reference | dict) -> list[str]:
    data = reference.to_dict() if isinstance(reference, Reference) else dict(reference)
    errors: list[str] = []
    if data.get("view") not in VIEW_CHOICES:
        errors.append(f"unsupported view {data.get('view')!r}")
    if data.get("projection") not in PROJECTION_CHOICES:
        errors.append(f"unsupported projection {data.get('projection')!r}")
    if data.get("kind") not in KIND_CHOICES:
        errors.append(f"unsupported reference kind {data.get('kind')!r}")
    if data.get("projection") == PROJECTION_PERSPECTIVE \
            and data.get("kind") in (KIND_TECHNICAL_DRAWING, KIND_PDF):
        errors.append(
            "a perspective photograph cannot be typed as a technical drawing "
            "or dimensioned PDF")
    resolution = data.get("resolution") or {}
    if resolution:
        try:
            width, height = float(resolution.get("width", 0)), float(
                resolution.get("height", 0))
            if width <= 0 or height <= 0:
                errors.append("image resolution must be positive")
        except (TypeError, ValueError):
            errors.append("image resolution must be numeric")
    for item in data.get("known_dimensions") or []:
        if not isinstance(item, dict):
            errors.append("known_dimensions entries must be objects")
            continue
        if not str(item.get("target") or "").strip():
            errors.append("known dimensions need a target")
    try:
        confidence = float(data.get("confidence") or 0.0)
        if not 0.0 <= confidence <= 1.0:
            errors.append("confidence must be between 0 and 1")
    except (TypeError, ValueError):
        errors.append("confidence must be numeric")
    return errors


def create_reference(session_id: str, *, title: str = "Untitled reference",
                     view: str = VIEW_PERSPECTIVE, projection: str = PROJECTION_UNKNOWN,
                     kind: str = KIND_IMAGE, asset_id: str = "", **kwargs) -> Reference:
    return Reference(
        id=kwargs.pop("id", None) or new_reference_id(),
        session_id=session_id,
        title=title,
        view=view,
        projection=projection,
        kind=kind,
        asset_id=asset_id,
        **kwargs,
    )


def update_reference(reference: Reference | dict, patch: dict) -> Reference:
    """Apply an explicit metadata patch and revalidate without mutation."""
    reference = reference if isinstance(reference, Reference) \
        else Reference.from_dict(reference)
    allowed = {
        "title", "view", "projection", "kind", "asset_id", "source",
        "source_url", "captured_at", "retrieved_at", "capture_conditions",
        "resolution", "known_dimensions", "components", "calibration_ids",
        "feature_ids", "measurement_ids", "confidence", "notes",
    }
    unknown = set(patch or {}) - allowed
    if unknown:
        raise ReferenceError("unsupported reference fields: " + ", ".join(sorted(unknown)))
    data = reference.to_dict()
    data.update(copy.deepcopy(patch or {}))
    data["id"] = reference.id
    data["session_id"] = reference.session_id
    data["created_at"] = reference.created_at
    data["updated_at"] = round(time.time(), 3)
    return Reference.from_dict(data)


def link_measurement(reference: Reference | dict,
                     measurement: Measurement | str) -> Reference:
    record = reference if isinstance(reference, Reference) \
        else Reference.from_dict(reference)
    measurement_id = measurement if isinstance(measurement, str) else measurement.id
    data = record.to_dict()
    ids = list(data["measurement_ids"])
    if measurement_id not in ids:
        ids.append(measurement_id)
    return update_reference(record, {"measurement_ids": ids})


def link_calibration(reference: Reference | dict, calibration_id: str) -> Reference:
    record = reference if isinstance(reference, Reference) \
        else Reference.from_dict(reference)
    data = record.to_dict()
    ids = list(data["calibration_ids"])
    if calibration_id not in ids:
        ids.append(calibration_id)
    return update_reference(record, {"calibration_ids": ids})


def known_dimension(target: str, value: float, *, source: str = "",
                    uncertainty: dict | None = None, note: str = "") -> dict:
    """Build a documented known-dimension record for a reference."""
    measurement = make_measurement(
        target, value, status="documented", method="reference known dimension",
        confidence=0.95 if not uncertainty else 0.90,
        uncertainty=uncertainty or {},
        provenance={"class": "manufacturer_document", "source": source,
                    "note": note},
        note=note)
    return measurement.to_dict()


def validate_asset(filename: str, mime_type: str, blob: bytes,
                   max_size: int = 3 * 1024 * 1024) -> list[str]:
    errors: list[str] = []
    if not blob:
        errors.append("asset is empty")
    if len(blob) > max_size:
        errors.append(f"asset exceeds {max_size} byte limit")
    if not str(filename or "").strip():
        errors.append("asset filename is required")
    if not str(mime_type or "").strip():
        errors.append("asset MIME type is required")
    return errors
