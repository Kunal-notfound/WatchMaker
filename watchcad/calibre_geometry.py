"""Calibre-specific geometry envelopes built only from sourced movement data.

This is a report layer over the existing source-gated movement database.  It
never changes ``movement.width_mm``/``height_mm``, never generates a mesh and
never turns an unpublished value into a number.  ``verified`` and ``secondary``
provenance statuses are usable; ``estimated`` and ``unknown`` values stay
explicitly non-authoritative and are listed with their recorded reason.
"""

from __future__ import annotations

from typing import Any

from . import movements as movement_db

CALIBRE_GEOMETRY_SCHEMA_VERSION = 1
SOURCED_STATUSES = ("verified", "secondary")

GEOMETRY_FIELDS = {
    "diameter_mm": "Movement nominal diameter",
    "case_fitting_diameter_mm": "Diameter required at the case bore",
    "overall_diameter_mm": "Overall diameter including rotor where published",
    "thickness_mm": "Movement thickness",
    "stack_height_mm": "Mounted stack height",
    "stem.position_height_mm": "Stem centre height above the movement seating plane",
    "stem.diameter_mm": "Stem diameter",
    "stem.distance_from_centre_mm": "Stem offset from movement centre",
    "hand_fitting.hour_mm": "Hour-hand fitting height",
    "hand_fitting.minute_mm": "Minute-hand fitting height",
    "hand_fitting.second_mm": "Seconds-hand fitting height",
    "dial.max_diameter_mm": "Maximum compatible dial diameter",
    "dial.date_position": "Published date-window position",
    "dial.feet": "Published dial-foot arrangement",
    "mounting.method": "Published movement mounting method",
    "mounting.caseback": "Published caseback requirement",
}


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def calibre_geometry(movement_id: str, *, spec=None) -> dict:
    """Return a provenance-gated calibre envelope for reporting/drawing use."""
    record = movement_db.get_record(movement_id)
    if record is None:
        raise KeyError(f"unknown movement {movement_id!r}")
    provenance = movement_db.field_provenance(record)
    fields = []
    for path, label in GEOMETRY_FIELDS.items():
        item = provenance.get(path, {"value": None, "status": "unknown",
                                     "source": None, "note": "not published"})
        status = str(item.get("status") or "unknown")
        usable = status in SOURCED_STATUSES and item.get("value") is not None
        fields.append({
            "path": path,
            "label": label,
            "value": item.get("value") if usable else None,
            "record_value": item.get("value"),
            "status": status,
            "usable_for_geometry": usable,
            "source": item.get("source"),
            "source_name": item.get("source_name"),
            "source_url": item.get("source_url"),
            "note": item.get("note") or "",
        })
    sourced = {item["path"]: item["value"] for item in fields
               if item["usable_for_geometry"] and item["value"] is not None}
    outline = {
        "coordinate_system": "millimetres; Z is the case axis; centre at (0, 0)",
        "outer_radius_mm": _finite(sourced.get("overall_diameter_mm")
                                   or sourced.get("diameter_mm")),
        "case_fitting_radius_mm": _finite(sourced.get("case_fitting_diameter_mm")),
        "thickness_mm": _finite(sourced.get("thickness_mm")),
        "thickness_source": "sourced" if sourced.get("thickness_mm") is not None else "unknown",
        "stem_position_height_mm": _finite(sourced.get("stem.position_height_mm")),
        "note": "2D envelope only; not a solid, not a mesh and not a tolerance model",
    }
    report = {
        "schema_version": CALIBRE_GEOMETRY_SCHEMA_VERSION,
        "kind": "calibre_geometry",
        "movement_id": record.get("id"),
        "calibre": record.get("calibre"),
        "manufacturer": record.get("manufacturer"),
        "name": record.get("name"),
        "movement_type": record.get("type"),
        "fields": fields,
        "sourced_values": sourced,
        "unknown_fields": movement_db.missing_fields(record),
        "outline_2d": outline,
        "mesh_generated": False,
        "only_sourced_values": True,
        "sources": record.get("sources_full", []),
        "limitations": [
            "no calibre-specific solid is generated; the existing movement mesh remains generic",
            "unpublished hand, stem, dial and mounting geometry remains unknown, not zero",
            "estimated provenance is reported but is not usable as sourced geometry",
            "compatibility checks are geometric rules, not manufacturer approval",
        ],
    }
    if spec is not None:
        report["envelope_2d"] = movement_db.envelope(spec, record)
        report["compatibility"] = movement_db.compatibility(spec, record)
        report["checksum"] = str(spec.get("derived.checksum") or "")
    return report
