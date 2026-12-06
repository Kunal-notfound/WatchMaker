"""Phase 5 validation and review aggregation for reverse engineering.

This module does not make a design manufacturable and does not declare a watch
identified.  It collects the *actual* artifacts in a session, checks that their
checksums and review states agree with the live canonical design, and reports
what is still unknown.  A final commit is only permitted when the operator has
explicitly reviewed the evidence.
"""

from __future__ import annotations

import copy
import time
from typing import Any, Iterable

from . import reverse_engineering as re_db

VALIDATION_SCHEMA_VERSION = 1

STATUS_PASS = "pass"
STATUS_PENDING = "pending"
STATUS_BLOCKED = "blocked"

REVIEW_STATUSES = (
    "needs_review", "reviewed", "user_confirmed", "validated", "rejected",
)
MIN_COMMIT_NOTE = 12


class ValidationError(ValueError):
    """Raised when a requested commit is not defensible."""


def _text(value: Any, limit: int = 600) -> str:
    return " ".join(str(value or "").split())[:limit]


def _latest(rows: Iterable[dict], kinds: tuple[str, ...]) -> dict | None:
    matches = [row for row in rows or [] if row.get("kind") in kinds]
    matches.sort(key=lambda row: float(row.get("created_at") or 0), reverse=True)
    return matches[0] if matches else None


def _status(bad: bool, pending: bool) -> str:
    if bad:
        return STATUS_BLOCKED
    if pending:
        return STATUS_PENDING
    return STATUS_PASS


def validate_re_session(*, evidence: dict | None, checksum: str,
                        revision: int, reports: Iterable[dict] = (),
                        kernel: dict | None = None) -> dict:
    """Aggregate real session evidence into an inspectable validation report."""
    evidence = evidence or {}
    rows = list(reports or evidence.get("all_reports") or [])
    measurements = list(evidence.get("measurements") or [])
    disagreements = re_db.measurement_disagreements(measurements)
    vision = _latest(rows, ("re_vision_proposal",))
    vision_reviews = [row for row in rows if row.get("kind") == "re_vision_review"]
    alignment = _latest(rows, ("re_alignment",))
    plan = _latest(rows, ("re_geometry_plan",))
    commit = _latest(rows, ("re_geometry_commit", "re_commit"))
    mechanism = _latest(rows, ("re_mechanism",))
    mechanism_reviews = [row for row in rows
                         if row.get("kind") == "re_mechanism_review"]
    jobs = list(evidence.get("job_reports") or [])
    failed_jobs = [row for row in jobs if row.get("status") == "failed"]

    proposal_conflicts = sum(
        1 for item in disagreements.get("disagreements") or []
        if item.get("selected_value") is None)
    unconfirmed_vision = bool(vision and not vision_reviews)
    stale_geometry = bool(plan and str(
        (plan.get("baseline") or {}).get("checksum") or "") != checksum)
    mechanism_stale = bool(mechanism and str(mechanism.get("checksum") or "") != checksum)
    mechanism_hypotheses = int((mechanism or {}).get("hypothesis_count") or 0)
    accepted_mechanism = bool(
        mechanism_reviews and any(row.get("approved") for row in mechanism_reviews))

    stages: list[dict] = []
    stages.append({
        "code": "evidence", "label": "Reference evidence",
        "status": _status(False, not (evidence.get("references") or [])
                          and not (evidence.get("assets") or [])),
        "criteria": ["At least one reference asset or calibrated reference exists."],
        "evidence": [{"kind": "assets", "count": len(evidence.get("assets") or [])},
                     {"kind": "references", "count": len(evidence.get("references") or [])}],
        "automated": True,
    })
    stages.append({
        "code": "metrology", "label": "Measurement coherence",
        "status": _status(proposal_conflicts > 0, not measurements),
        "criteria": ["Conflicting measurements are reported, never averaged.",
                     "Each measurement keeps value, unit, source, method, confidence and reference."],
        "evidence": [{"kind": "measurements", "count": len(measurements)},
                     {"kind": "unresolved_disagreements", "count": proposal_conflicts}],
        "automated": True,
    })
    stages.append({
        "code": "vision", "label": "Vision proposal review",
        "status": _status(projection_exact_claim(rows),
                          bool(vision) and (unconfirmed_vision or not vision)),
        "criteria": ["Proposals carry confidence and source references.",
                     "Human review is explicit.",
                     "No exact identification is claimed."],
        "evidence": [{"kind": "vision_proposals",
                      "count": int((vision or {}).get("proposal_count") or 0)},
                     {"kind": "vision_reviews", "count": len(vision_reviews)}],
        "automated": True,
    })
    stages.append({
        "code": "geometry", "label": "Geometry and canonical coherence",
        "status": _status(stale_geometry, not commit and not plan),
        "criteria": ["Plans are bounded and reviewed.",
                     "Applied commits match the current canonical checksum."],
        "evidence": [{"kind": "alignment", "present": bool(alignment)},
                     {"kind": "plan", "present": bool(plan)},
                     {"kind": "commit", "present": bool(commit)},
                     {"kind": "checksum", "value": checksum}],
        "automated": True,
    })
    stages.append({
        "code": "mechanics", "label": "Mechanism graph",
        "status": _status(mechanism_stale or mechanism_hypotheses > 0,
                          not mechanism),
        "criteria": ["Component class is explicit.",
                     "Observed and hypothesised constraints stay distinct.",
                     "No unresolved hypotheses remain for a final commit."],
        "evidence": [{"kind": "mechanism", "present": bool(mechanism)},
                     {"kind": "hypotheses", "count": mechanism_hypotheses},
                     {"kind": "approved_reviews", "count": int(accepted_mechanism)}],
        "automated": True,
    })
    stages.append({
        "code": "jobs", "label": "Background job health",
        "status": _status(bool(failed_jobs), False),
        "criteria": ["No failed reverse-engineering jobs remain unresolved."],
        "evidence": [{"kind": "jobs", "count": len(jobs)},
                     {"kind": "failed_jobs", "count": len(failed_jobs)}],
        "automated": True,
    })
    kernel_status = dict(kernel or {})
    kernel_available = bool(kernel_status.get("available")
                            or kernel_status.get("validated")
                            or str(kernel_status.get("status") or "").lower()
                            == "available")
    stages.append({
        "code": "kernel", "label": "Solid kernel / readiness",
        "status": STATUS_PASS if kernel_available else STATUS_PENDING,
        "criteria": ["A validated solid kernel is required for STEP/manufacturing claims.",
                     "Mesh-only reconstructions remain non-parametric and are disclosed."],
        "evidence": [{"kind": "kernel", "data": kernel_status}],
        "automated": True,
    })
    confirmed = sum(1 for row in rows if row.get("kind") == "re_vision_review")
    validated = sum(1 for row in rows
                    if row.get("kind") == "re_mechanism_review"
                    or row.get("kind") == "re_validation_review")
    stages.append({
        "code": "review", "label": "Human review states",
        "status": STATUS_PENDING if confirmed + validated == 0 else STATUS_PASS,
        "criteria": ["Vision proposals are human-confirmed or corrected.",
                     "Mechanism constraints are explicitly reviewed."],
        "evidence": [{"kind": "user_confirmed", "count": confirmed},
                     {"kind": "validated", "count": validated}],
        "automated": True,
    })

    blocked = [row for row in stages if row["status"] == STATUS_BLOCKED]
    pending = [row for row in stages if row["status"] == STATUS_PENDING]
    required = ("evidence", "metrology", "geometry", "mechanics", "jobs")
    ready = not blocked and not any(row["code"] in required for row in pending)
    return {
        "schema_version": VALIDATION_SCHEMA_VERSION,
        "kind": "re_validation",
        "id": "validation_" + str(int(time.time() * 1000)),
        "checksum": str(checksum or ""),
        "revision": int(revision or 0),
        "stages": stages,
        "blocked_codes": [row["code"] for row in blocked],
        "pending_codes": [row["code"] for row in pending],
        "required_pending_codes": [
            row["code"] for row in pending if row["code"] in required],
        "status": STATUS_PASS if ready else (
            STATUS_BLOCKED if blocked else STATUS_PENDING),
        "final_commit_allowed": ready,
        "accuracy_status": "validated" if ready else "estimated",
        "measurement_disagreements": disagreements,
        "limits": [
            "Validation aggregates recorded evidence; it does not inspect hidden parts.",
            "Silhouette comparison is coarse diagnostics, not certified metrology.",
            "Mesh reconstructions remain non-parametric and not manufacturing-ready.",
            "Exact identification from a photograph is never claimed.",
        ],
        "created_at": round(time.time(), 3),
    }


def projection_exact_claim(reports: Iterable[dict]) -> bool:
    """Detect a stored exact-identification claim from any stored text."""
    import re

    pattern = re.compile(
        r"\b(exact(ly)?\s+(model|id|match|identification)|definitely|"
        r"confirmed\s+(brand|model)|authentic|guaranteed|certain(ly)?\s+is)\b",
        re.IGNORECASE)
    for row in reports or []:
        if pattern.search(str(row.get("identity_claim") or "") + " "
                          + str(row.get("label") or "") + " "
                          + str(row.get("reason") or "")):
            return True
    return False


def prepare_final_commit(validation: dict, *, reviewed: bool, approved: bool,
                         note: str, reviewer: str = "user") -> dict:
    """Create an explicit, auditable commit authorization record."""
    if not isinstance(validation, dict) or validation.get("kind") != "re_validation":
        raise ValidationError("a reverse-engineering validation report is required")
    if not reviewed or not approved:
        raise ValidationError("explicit reviewed and approved flags are required")
    clean_note = _text(note, 600)
    if len(clean_note) < MIN_COMMIT_NOTE:
        raise ValidationError(
            f"a commit note of at least {MIN_COMMIT_NOTE} characters is required")
    if not validation.get("final_commit_allowed"):
        raise ValidationError(
            "validation is " + str(validation.get("status") or "unknown")
            + "; blocked: " + ", ".join(validation.get("blocked_codes") or [])
            + "; pending: " + ", ".join(validation.get("pending_codes") or []))
    record = copy.deepcopy(validation)
    record["kind"] = "re_review"
    record["review"] = {
        "reviewer": _text(reviewer, 120) or "user",
        "note": clean_note,
        "reviewed": True,
        "approved": True,
        "reviewed_at": round(time.time(), 3),
    }
    record["final_commit_authorized"] = True
    record["authorization"] = {
        "checksum": str(validation.get("checksum") or ""),
        "revision": int(validation.get("revision") or 0),
        "validated_at": validation.get("created_at"),
    }
    return record
