"""Provenance-aware measurements and conservative uncertainty propagation.

This module is deliberately independent of the canonical ``Spec``.  A
measurement is evidence, not geometry: even a high-confidence image measurement
only becomes a design value after an explicit, deterministic spec/solver
commit.  Unknown values remain unknown instead of being replaced by convenient
numbers.

There are no third-party dependencies.  Intervals are conservative: an
interval is always reported as absolute lower/upper bounds in millimetres.
"""

from __future__ import annotations

import copy
import math
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

MEASUREMENT_SCHEMA_VERSION = 1
CANONICAL_UNIT = "mm"

# The six evidence classes required by the reconstruction workflow.  ``status``
# is intentionally richer than a boolean "measured" flag because a perspective
# photograph, a manufacturer drawing, and an assumption must never collapse into
# the same engineering claim.
STATUS_MEASURED = "measured"
STATUS_IMAGE = "image_extracted"
STATUS_DOCUMENTED = "documented"
STATUS_INFERRED = "inferred"
STATUS_ASSUMED = "assumed"
STATUS_UNKNOWN = "unknown"
STATUS_CHOICES = (
    STATUS_MEASURED,
    STATUS_IMAGE,
    STATUS_DOCUMENTED,
    STATUS_INFERRED,
    STATUS_ASSUMED,
    STATUS_UNKNOWN,
)

PROVENANCE_DIRECT = "direct_measurement"
PROVENANCE_IMAGE = "calibrated_image"
PROVENANCE_DOCUMENT = "manufacturer_document"
PROVENANCE_INFERENCE = "geometric_inference"
PROVENANCE_ASSUMPTION = "default_assumption"
PROVENANCE_UNKNOWN = "unknown"
PROVENANCE_CHOICES = (
    PROVENANCE_DIRECT,
    PROVENANCE_IMAGE,
    PROVENANCE_DOCUMENT,
    PROVENANCE_INFERENCE,
    PROVENANCE_ASSUMPTION,
    PROVENANCE_UNKNOWN,
)

DEFAULT_PROVENANCE = {
    STATUS_MEASURED: PROVENANCE_DIRECT,
    STATUS_IMAGE: PROVENANCE_IMAGE,
    STATUS_DOCUMENTED: PROVENANCE_DOCUMENT,
    STATUS_INFERRED: PROVENANCE_INFERENCE,
    STATUS_ASSUMED: PROVENANCE_ASSUMPTION,
    STATUS_UNKNOWN: PROVENANCE_UNKNOWN,
}

# Hard ceilings.  A caller may lower confidence but may not claim metrology-grade
# confidence for evidence that did not come from metrology.
CONFIDENCE_CAPS = {
    STATUS_MEASURED: 0.98,
    STATUS_IMAGE: 0.85,
    STATUS_DOCUMENTED: 0.95,
    STATUS_INFERRED: 0.70,
    STATUS_ASSUMED: 0.30,
    STATUS_UNKNOWN: 0.0,
}


class MeasurementError(ValueError):
    """Raised when a measurement record is internally inconsistent."""


def clamp_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return max(0.0, min(1.0, number))


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def new_measurement_id() -> str:
    import uuid
    return "meas_" + uuid.uuid4().hex[:12]


def normalise_interval(interval: dict | None) -> dict:
    """Return a canonical absolute interval, or an empty unknown interval."""
    raw = interval if isinstance(interval, dict) else {}
    lower = _finite(raw.get("lower_mm", raw.get("lower")))
    upper = _finite(raw.get("upper_mm", raw.get("upper")))
    plus_minus = _finite(raw.get("plus_minus_mm", raw.get("plus_minus")))
    relative = _finite(raw.get("relative"))
    value = _finite(raw.get("value"))
    if plus_minus is not None and plus_minus >= 0:
        lower = -plus_minus if lower is None else lower
        upper = plus_minus if upper is None else upper
    if relative is not None and relative >= 0 and value is not None:
        delta = abs(value) * relative
        lower = -delta if lower is None else lower
        upper = delta if upper is None else upper
    if lower is None and upper is None:
        return {"lower_mm": None, "upper_mm": None, "coverage": raw.get("coverage", "")}
    if lower is None:
        lower = upper
    if upper is None:
        upper = lower
    if lower is None or upper is None or lower > upper:
        raise MeasurementError("invalid uncertainty interval")
    return {
        "lower_mm": float(lower),
        "upper_mm": float(upper),
        "coverage": str(raw.get("coverage") or "stated"),
    }


def interval_for(value: float, uncertainty: dict | None) -> tuple[float, float]:
    """Absolute [low, high] bounds for a value, or ``None`` bounds if unknown."""
    interval = normalise_interval(uncertainty)
    lower, upper = interval["lower_mm"], interval["upper_mm"]
    if lower is None or upper is None:
        return (value, value)
    return (value + lower, value + upper)


@dataclass
class Measurement:
    """One engineering-relevant observation with explicit evidence quality."""

    id: str
    target: str
    value: float | None
    status: str
    method: str = ""
    unit: str = CANONICAL_UNIT
    reference_id: str = ""
    calibration_id: str = ""
    component: str = ""
    confidence: float = 0.0
    uncertainty: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    note: str = ""
    created_at: float = field(default_factory=lambda: round(time.time(), 3))

    def __post_init__(self) -> None:
        raw_value = self.value
        self.status = str(self.status)
        if self.status not in STATUS_CHOICES:
            raise MeasurementError(f"unknown measurement status {self.status!r}")
        self.target = str(self.target or "").strip()
        if not self.target:
            raise MeasurementError("measurement target is required")
        self.unit = str(self.unit or CANONICAL_UNIT)
        if self.unit != CANONICAL_UNIT:
            raise MeasurementError(
                f"only {CANONICAL_UNIT!r} is canonical; convert before storing "
                f"({self.unit!r} supplied)"
            )
        self.confidence = clamp_confidence(self.confidence)
        self.uncertainty = normalise_interval(self.uncertainty)
        self.provenance = dict(self.provenance or {})
        self.provenance.setdefault("class", DEFAULT_PROVENANCE[self.status])
        if self.provenance["class"] not in PROVENANCE_CHOICES:
            raise MeasurementError(
                f"unknown provenance class {self.provenance['class']!r}")
        if self.status == STATUS_UNKNOWN:
            if raw_value is not None:
                raise MeasurementError("unknown measurement must not have a value")
            self.value = None
            self.confidence = 0.0
            self.uncertainty = normalise_interval(None)
        else:
            value = _finite(self.value)
            if value is None:
                raise MeasurementError(
                    f"{self.status} measurement {self.id!r} needs a finite value; "
                    "use status='unknown' when information is insufficient")
            self.value = value
        self.confidence = min(self.confidence, CONFIDENCE_CAPS[self.status])
        errors = validate(self)
        if errors:
            raise MeasurementError("; ".join(errors))

    def interval(self) -> tuple[float, float] | None:
        if self.value is None:
            return None
        return interval_for(self.value, self.uncertainty)

    def to_dict(self) -> dict:
        return {
            "schema_version": MEASUREMENT_SCHEMA_VERSION,
            "id": self.id,
            "target": self.target,
            "value": self.value,
            "unit": self.unit,
            "status": self.status,
            "method": self.method,
            "reference_id": self.reference_id,
            "calibration_id": self.calibration_id,
            "component": self.component,
            "confidence": self.confidence,
            "uncertainty": copy.deepcopy(self.uncertainty),
            "provenance": copy.deepcopy(self.provenance),
            "note": self.note,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Measurement":
        payload = dict(data or {})
        payload.setdefault("id", new_measurement_id())
        payload.setdefault("created_at", round(time.time(), 3))
        payload.setdefault("value", payload.get("value_mm"))
        payload.setdefault("uncertainty", {
            "lower_mm": payload.get("lower_mm"),
            "upper_mm": payload.get("upper_mm"),
            "plus_minus_mm": payload.get("plus_minus_mm"),
            "relative": payload.get("relative"),
            "coverage": payload.get("coverage"),
        })
        return cls(**{key: payload.get(key) for key in cls.__dataclass_fields__
                      if key != "schema_version"})

    def spec_proposal(self) -> dict:
        """Describe, but never apply, a possible spec change.

        Image-derived and assumed values always require explicit human review.
        A direct or documented value also requires review when its uncertainty
        is material or its confidence is weak.
        """
        if self.value is None:
            eligible, reason = False, "unknown value cannot become a spec value"
        elif self.status == STATUS_IMAGE:
            eligible, reason = False, (
                "image-extracted evidence is never silently converted to an "
                "exact engineering dimension")
        elif self.status in (STATUS_ASSUMED, STATUS_INFERRED):
            eligible, reason = False, (
                "assumptions and inferences require explicit review before "
                "entering the canonical spec")
        elif self.confidence < 0.80:
            eligible, reason = False, "confidence below 0.80"
        elif self.relative_uncertainty() is not None \
                and self.relative_uncertainty() > 0.02:
            eligible, reason = False, "relative uncertainty above 2%"
        else:
            eligible, reason = True, "direct/documented evidence passed basic gates"
        return {
            "measurement_id": self.id,
            "target": self.target,
            "value": self.value,
            "unit": self.unit,
            "eligible_for_spec_review": eligible,
            "requires_human_review": True,
            "reason": reason,
            "status": self.status,
            "confidence": self.confidence,
        }

    def relative_uncertainty(self) -> float | None:
        if self.value in (None, 0):
            return None
        interval = self.uncertainty
        lower, upper = interval.get("lower_mm"), interval.get("upper_mm")
        if lower is None or upper is None:
            return None
        return max(abs(lower), abs(upper)) / abs(self.value)


def validate(measurement: Measurement) -> list[str]:
    errors: list[str] = []
    if measurement.status not in STATUS_CHOICES:
        errors.append(f"unsupported status {measurement.status!r}")
    if measurement.status == STATUS_UNKNOWN:
        if measurement.value is not None:
            errors.append("unknown measurement must not have a value")
        return errors
    value = _finite(measurement.value)
    if value is None:
        errors.append("measurement value must be finite")
    if measurement.confidence > CONFIDENCE_CAPS.get(measurement.status, 0.0) + 1e-12:
        errors.append("confidence exceeds the cap for its evidence class")
    interval = measurement.uncertainty
    lower, upper = interval.get("lower_mm"), interval.get("upper_mm")
    if (lower is None) != (upper is None):
        errors.append("uncertainty interval must have both bounds")
    if measurement.status == STATUS_IMAGE and lower is None:
        errors.append("image-extracted dimensions require an uncertainty interval")
    if measurement.status == STATUS_INFERRED and lower is None:
        errors.append("inferred dimensions require an uncertainty interval")
    return errors


def make_measurement(target: str, value: float | None, *, status: str,
                     method: str = "", reference_id: str = "",
                     calibration_id: str = "", component: str = "",
                     confidence: float = 0.0, uncertainty: dict | None = None,
                     provenance: dict | None = None, note: str = "",
                     measurement_id: str | None = None) -> Measurement:
    return Measurement(
        id=measurement_id or new_measurement_id(),
        target=target,
        value=value,
        status=status,
        method=method,
        reference_id=reference_id,
        calibration_id=calibration_id,
        component=component,
        confidence=confidence,
        uncertainty=uncertainty or {},
        provenance=provenance or {},
        note=note,
    )


def unknown(target: str, *, note: str = "", component: str = "",
            reference_id: str = "") -> Measurement:
    return make_measurement(
        target, None, status=STATUS_UNKNOWN, component=component,
        reference_id=reference_id, note=note or "insufficient information",
        provenance={"class": PROVENANCE_UNKNOWN,
                    "note": note or "insufficient information"})


def from_calibration(pixel_distance: float, calibration: dict, target: str, *,
                     pixel_uncertainty_px: float = 0.5,
                     method: str = "calibrated image distance",
                     reference_id: str = "", component: str = "",
                     note: str = "") -> Measurement:
    """Convert a pixel distance into a deliberately non-exact measurement."""
    calibration = dict(calibration or {})
    scale = _finite(calibration.get("scale_mm_per_px"))
    distance = _finite(pixel_distance)
    if scale is None or distance is None or scale <= 0 or distance <= 0:
        return unknown(target, note="calibration or pixel distance is invalid",
                       component=component, reference_id=reference_id)
    pixel_error = abs(_finite(pixel_uncertainty_px) or 0.0)
    scale_error = abs(_finite(calibration.get("uncertainty_mm_per_px")) or 0.0)
    # Conservative rectangle propagation rather than a statistical confidence
    # interval: image evidence is a bound, not a metrology result.
    low = (distance - pixel_error) * (scale - scale_error)
    high = (distance + pixel_error) * (scale + scale_error)
    value = distance * scale
    confidence = clamp_confidence(calibration.get("confidence"))
    # A perspective photograph cannot become an orthographic engineering value.
    if not calibration.get("linear_scale_valid", True):
        confidence = min(confidence, 0.35)
        note = (note + ";" if note else "") + (
            "perspective calibration: approximate only, not an orthographic "
            "engineering dimension")
    return make_measurement(
        target, value, status=STATUS_IMAGE, method=method,
        reference_id=reference_id or str(calibration.get("reference_id") or ""),
        calibration_id=str(calibration.get("id") or ""), component=component,
        confidence=min(confidence, CONFIDENCE_CAPS[STATUS_IMAGE]),
        uncertainty={"lower_mm": low - value, "upper_mm": high - value,
                     "coverage": "conservative image bound"},
        provenance={"class": PROVENANCE_IMAGE,
                    "calibration_id": str(calibration.get("id") or ""),
                    "projection": calibration.get("projection", "unknown"),
                    "note": note},
        note=note)


def _operation_interval(operation: str, left: Measurement,
                        right: Measurement | float) -> tuple[float, float] | None:
    li = left.interval()
    if li is None:
        return None
    if isinstance(right, Measurement):
        ri = right.interval()
        if ri is None:
            return None
        lo2, hi2 = ri
    else:
        constant = _finite(right)
        if constant is None:
            return None
        lo2 = hi2 = constant
    lo1, hi1 = li
    if operation == "add":
        return (lo1 + lo2, hi1 + hi2)
    if operation == "subtract":
        return (lo1 - hi2, hi1 - lo2)
    if operation == "multiply":
        products = (lo1 * lo2, lo1 * hi2, hi1 * lo2, hi1 * hi2)
        return (min(products), max(products))
    if operation == "divide":
        if lo2 <= 0 <= hi2:
            return None
        quotients = (lo1 / lo2, lo1 / hi2, hi1 / lo2, hi1 / hi2)
        return (min(quotients), max(quotients))
    raise MeasurementError(f"unsupported operation {operation!r}")


def derive(target: str, operation: str, operands: Iterable[Measurement | float],
           *, method: str = "uncertainty propagation", component: str = "",
           note: str = "") -> Measurement:
    """Derive a dimension without upgrading its evidence class."""
    items = list(operands)
    if len(items) != 2:
        raise MeasurementError("derive() needs exactly two operands")
    left, right = items
    inputs = [item.id for item in items if isinstance(item, Measurement)]
    interval = _operation_interval(operation, left, right)
    right_value = right.value if isinstance(right, Measurement) else right
    if isinstance(left, Measurement) and left.value is not None \
            and right_value is not None:
        if operation == "add":
            value = left.value + right_value
        elif operation == "subtract":
            value = left.value - right_value
        elif operation == "multiply":
            value = left.value * right_value
        elif operation == "divide":
            if right_value == 0:
                value = None
            else:
                value = left.value / right_value
        else:
            raise MeasurementError(f"unsupported operation {operation!r}")
    else:
        value = None
    if value is None or interval is None:
        return unknown(target, note=note or "derived value is indeterminate",
                       component=component)
    confidence = 0.0
    for item in items:
        if isinstance(item, Measurement):
            confidence = min(confidence or 1.0, item.confidence)
        else:
            confidence = min(confidence or 1.0, 0.99)
    confidence = min(confidence * 0.95, CONFIDENCE_CAPS[STATUS_INFERRED])
    return make_measurement(
        target, value, status=STATUS_INFERRED, method=method,
        component=component, confidence=confidence,
        uncertainty={"lower_mm": interval[0] - value,
                     "upper_mm": interval[1] - value,
                     "coverage": "conservative propagated bound"},
        provenance={"class": PROVENANCE_INFERENCE, "inputs": inputs,
                    "operation": operation, "note": note},
        note=note)


def summary(measurements: Iterable[Measurement | dict]) -> dict:
    items = [Measurement.from_dict(item) if isinstance(item, dict) else item
             for item in measurements]
    counts = {status: 0 for status in STATUS_CHOICES}
    for item in items:
        counts[item.status] += 1
    return {
        "schema_version": MEASUREMENT_SCHEMA_VERSION,
        "count": len(items),
        "counts": counts,
        "proposals": [item.spec_proposal() for item in items],
        "unknown_targets": [item.target for item in items
                            if item.status == STATUS_UNKNOWN],
    }
