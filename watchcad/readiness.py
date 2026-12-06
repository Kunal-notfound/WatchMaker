"""Evidence-based engineering readiness.

Readiness is derived from artefacts that already exist: the solved canonical
specification, verification checks, the current mesh scene, stored engineering
reports, explicit tolerance entries and manual approvals.  It never infers a
passed check from a visually complete watch, and it never marks physical
prototype testing complete automatically.
"""

from __future__ import annotations

from typing import Any, Iterable

from .schema import FIELDS, Spec

SCHEMA_VERSION = 1

# The verifier currently models a seven-interface stack with a fixed +/-0.04 mm
# allowance per interface (``verify._tolerance_checks``).  Only these nominal
# dimensions are used for the derived limits shown in the UI; no other stack
# calculation is claimed.
CRITICAL_TOLERANCE_PATHS = (
    "case.thickness_mm",
    "case.crystal_thickness_mm",
    "dial.thickness_mm",
    "hands.stack_height_mm",
    "movement.height_mm",
)

DIMENSION_PATHS = (
    "case.diameter_mm",
    "case.thickness_mm",
    "case.lug_to_lug_mm",
    "case.lug_width_mm",
    "dial.diameter_mm",
    "movement.width_mm",
    "movement.height_mm",
)

STAGE_LABELS = (
    ("L0", "Visual concept"),
    ("L1", "Dimensioned specification"),
    ("L2", "Parametric geometry"),
    ("L3", "Assembly and interference checked"),
    ("L4", "Manufacturing and tolerance analysis"),
    ("L5", "Physical prototype tested and approved"),
)


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _latest(kind: str, reports: Iterable[dict]) -> dict | None:
    rows = [row for row in reports if str(row.get("kind") or "") == kind]
    if not rows:
        return None
    return sorted(rows, key=lambda row: float(row.get("created_at") or 0))[-1]


def validate_tolerance_entries(entries: Any, spec: Spec) -> list[dict]:
    """Return normalised tolerance entries or raise ``ValueError``."""
    if not isinstance(entries, list):
        raise ValueError("entries must be a list")
    seen: set[str] = set()
    result: list[dict] = []
    for raw in entries:
        if not isinstance(raw, dict):
            raise ValueError("each tolerance entry must be an object")
        path = str(raw.get("path") or "").strip()
        field = FIELDS.get(path)
        if not field or field.get("unit") != "mm" or field.get("kind") not in ("num", "int"):
            raise ValueError(f"unsupported tolerance field {path!r}")
        if path in seen:
            raise ValueError(f"duplicate tolerance field {path!r}")
        seen.add(path)
        nominal = _number(spec.get(path))
        if nominal is None:
            raise ValueError(f"{path} is not set in the canonical specification")
        plus = _number(raw.get("plus_mm", 0))
        minus = _number(raw.get("minus_mm", 0))
        if plus is None or minus is None or plus < 0 or minus < 0:
            raise ValueError(f"{path} tolerances must be non-negative numbers")
        result.append({
            "path": path,
            "nominal_mm": nominal,
            "plus_mm": plus,
            "minus_mm": minus,
            "upper_mm": nominal + plus,
            "lower_mm": nominal - minus,
            "note": str(raw.get("note") or "")[:500],
        })
    return result


def tolerance_payload(entries: list[dict], spec: Spec) -> dict:
    checksum = str(spec.get("derived.checksum") or "")
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "tolerance",
        "entries": entries,
        "checksum": checksum,
        "critical_paths": list(CRITICAL_TOLERANCE_PATHS),
        "note": "Limits are nominal +/- declared tolerance. No solid-kernel "
                "stack or mating-feature analysis is performed.",
    }


def _stage(code: str, label: str, status: str, criteria: list[str],
           evidence: list[dict], *, automated: bool,
           manual_required: bool = False) -> dict:
    return {
        "code": code, "label": label, "status": status,
        "criteria": criteria, "evidence": evidence,
        "automated": automated, "manual_required": manual_required,
    }


def derive_readiness(*, spec: Spec, checks: Iterable[dict] = (),
                     scene: dict | None = None, reports: Iterable[dict] = (),
                     kernel: dict | None = None) -> dict:
    """Derive L0-L5 status from real evidence in the current session."""
    checksum = str(spec.get("derived.checksum") or "")
    reports = list(reports or [])
    scene = scene or {}
    checks = list(checks or [])
    interference = _latest("interference", reports)
    swept = _latest("swept_volume", reports)
    tolerance = _latest("tolerance", reports)
    approvals = [row for row in reports if row.get("kind") == "manual_approval"]
    approval_levels = sorted({
        int(row.get("level")) for row in approvals
        if _number(row.get("level")) is not None
    }, reverse=True)

    dimensions = [{"path": path, "value": spec.get(path)}
                  for path in DIMENSION_PATHS]
    dimensioned = all(_number(item["value"]) is not None for item in dimensions)
    parts = list(scene.get("parts", []) or [])
    geometry_ok = bool(parts) and int(scene.get("triangles") or 0) > 0

    interference_ok = bool(
        interference
        and str(interference.get("checksum") or "") == checksum
        and (interference.get("summary") or {}).get("status") == "pass"
        and not (interference.get("summary") or {}).get("truncated"))
    swept_ok = bool(
        swept
        and str(swept.get("checksum") or "") == checksum
        and (swept.get("summary") or {}).get("status") == "pass"
        and not (swept.get("summary") or {}).get("truncated"))
    if interference_ok and swept_ok:
        assembly_status = "met"
    elif interference is None and swept is None:
        assembly_status = "pending"
    else:
        assembly_status = "blocked"

    entries = list((tolerance or {}).get("entries") or [])
    covered = {row.get("path") for row in entries}
    missing = [path for path in CRITICAL_TOLERANCE_PATHS if path not in covered]
    stack_check = next((row for row in checks
                        if row.get("id") == "tolerance.stackup"), None)
    failing = [row for row in checks if row.get("status") is False
               and row.get("level") == "error"]
    tolerance_evidence = {
        "report_id": (tolerance or {}).get("id", ""),
        "checksum_matches": bool(tolerance
                                 and str(tolerance.get("checksum") or "") == checksum),
        "covered": sorted(covered), "missing": missing,
        "stack_check": {
            "status": stack_check.get("status") if stack_check else None,
            "detail": stack_check.get("detail") if stack_check else "",
        } if stack_check else None,
        "failing_checks": [row.get("id") for row in failing],
    }
    tolerance_automated = (
        not missing and tolerance_evidence["checksum_matches"]
        and bool(stack_check and stack_check.get("status") is True)
        and not failing)
    if assembly_status != "met":
        manufacturing_status = "blocked"
    elif tolerance_automated and 4 in approval_levels:
        manufacturing_status = "met"
    elif tolerance_automated:
        manufacturing_status = "manual_pending"
    elif missing or not tolerance_evidence["checksum_matches"]:
        manufacturing_status = "pending"
    else:
        manufacturing_status = "blocked"

    # A manual approval cannot jump the sequence: L5 is only meaningful once the
    # automated assembly, interference and manufacturing evidence is complete.
    if manufacturing_status != "met":
        prototype_status = "blocked" if 5 in approval_levels else "pending"
    else:
        prototype_status = "met" if 5 in approval_levels else "manual_pending"

    stages = [
        _stage("L0", STAGE_LABELS[0][1],
               "met" if checksum else "pending",
               ["A solved canonical specification with a checksum."],
               [{"kind": "spec", "checksum": checksum,
                 "name": str(spec.get("meta.name") or "")}],
               automated=True),
        _stage("L1", STAGE_LABELS[1][1],
               "met" if dimensioned else "pending",
               ["Core case, dial and movement dimensions are present."],
               dimensions, automated=True),
        _stage("L2", STAGE_LABELS[2][1],
               "met" if geometry_ok else "pending",
               ["The solver produced a parametric mesh from the specification."],
               [{"kind": "scene", "parts": len(parts),
                 "triangles": int(scene.get("triangles") or 0)}], automated=True),
        _stage("L3", STAGE_LABELS[3][1], assembly_status,
               ["Interference report for the current checksum has status pass.",
                "Swept-volume report for the current checksum has status pass."],
               [{"kind": "interference", "id": (interference or {}).get("id", ""),
                 "checksum": (interference or {}).get("checksum", ""),
                 "status": (interference or {}).get("summary", {}).get("status") if interference else None,
                 "truncated": (interference or {}).get("summary", {}).get("truncated") if interference else None},
                {"kind": "swept_volume", "id": (swept or {}).get("id", ""),
                 "checksum": (swept or {}).get("checksum", ""),
                 "status": (swept or {}).get("summary", {}).get("status") if swept else None,
                 "truncated": (swept or {}).get("summary", {}).get("truncated") if swept else None}],
               automated=True),
        _stage("L4", STAGE_LABELS[4][1], manufacturing_status,
               ["Declared tolerances cover every critical stack dimension.",
                "The verifier's tolerance.stackup check passes on this checksum.",
                "A human records manufacturing approval after review."],
               [{"kind": "tolerances", **tolerance_evidence},
                {"kind": "approval", "levels": approval_levels}],
               automated=True, manual_required=True),
        _stage("L5", STAGE_LABELS[5][1], prototype_status,
               ["A human explicitly records physical prototype testing and approval."],
               [{"kind": "manual_approvals",
                 "records": [{"id": row.get("id"), "level": row.get("level"),
                              "note": row.get("note", ""),
                              "approver": row.get("approver", "")}
                             for row in approvals]}],
               automated=False, manual_required=True),
    ]

    current = 0
    for index, stage in enumerate(stages):
        if stage["status"] == "met":
            current = index
        else:
            break
    next_stage = stages[min(current + 1, len(stages) - 1)]
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "readiness",
        "current_level": current,
        "current_code": STAGE_LABELS[current][0],
        "stages": stages,
        "next_requirements": next_stage["criteria"],
        "manual_approvals": [{
            "id": row.get("id"), "level": row.get("level"),
            "note": row.get("note", ""), "approver": row.get("approver", ""),
            "created_at": row.get("created_at"),
        } for row in approvals],
        "unsupported": _unsupported(kernel),
        "kernel_step": bool((kernel or {}).get("available")),
        "checksum": checksum,
        "revision": int(spec.get("revision") or 0),
    }


def _unsupported(kernel: dict | None) -> list[str]:
    """Honest capability text derived from the real solid kernel probe."""
    if bool((kernel or {}).get("available")):
        return [
            "B-rep booleans are geometric checks, not a certified clearance "
            "or manufacturing sign-off.",
            "Tolerance stack uses the verifier's fixed seven-interface allowance, "
            "not a per-feature stack solver.",
            "Physical prototype testing can only be recorded by a human.",
            "STEP/B-rep export is available from the installed solid kernel; "
            "see /api/engineering/kernel for its validated scope.",
        ]
    return [
        "No solid-kernel boolean or certified clearance claim.",
        "Tolerance stack uses the verifier's fixed seven-interface allowance, "
        "not a per-feature stack solver.",
        "Physical prototype testing can only be recorded by a human.",
        "STEP/B-rep export is not available from this kernel; see /api/engineering/kernel.",
    ]
