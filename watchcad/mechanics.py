"""Inspectable mechanical component and constraint records.

This module builds an explicit, reviewable model of the parts and relationships
inferred from reverse-engineering evidence.  It does not classify a part from
its silhouette: every record must declare its class, evidence and accuracy
status.  Relations are observations or hypotheses; the graph keeps that
distinction and never upgrades a hypothesis without human review.
"""

from __future__ import annotations

import copy
import math
import time
from typing import Any, Iterable

from .components import COMPONENTS
from .schema import FIELDS

MECHANICS_SCHEMA_VERSION = 1

CLASS_STRUCTURAL = "structural"
CLASS_ROTATING = "rotating"
CLASS_FUNCTIONAL = "functional"
COMPONENT_CLASSES = (CLASS_STRUCTURAL, CLASS_ROTATING, CLASS_FUNCTIONAL)

# Relationship vocabulary required by the reverse-engineering workbench.
RELATION_CLASSES = (
    "revolute", "fixed", "slider", "gear", "shaft", "spring", "cam",
)
EVIDENCE_CLASSES = ("observed", "measured", "estimated", "inferred", "unknown")
ACCURACY_STATUSES = (
    "observed", "measured", "estimated", "inferred",
    "user_confirmed", "validated", "unknown",
)
AUTO_STATUSES = ("observed", "measured", "estimated", "inferred", "unknown")
REVIEW_DECISIONS = ("accept", "correct", "reject")

MIN_REVIEW_NOTE = 8
MAX_RECORDS = 120


class MechanicsError(ValueError):
    """Raised when a mechanical record is incomplete or internally unsafe."""


def new_id(prefix: str = "mech") -> str:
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


def _vector(value: Any, length: int = 3) -> list[float] | None:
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
        out.append(round(number, 6))
    return out


def _confidence(value: Any, *, cap: float = 0.9) -> float:
    number = _finite(value)
    if number is None:
        number = 0.4
    return round(max(0.0, min(cap, number)), 4)


def canonical_component_ids() -> list[str]:
    """Return registry ids that can be bound to a canonical component."""
    return list(COMPONENTS.keys())


def normalise_component(raw: dict, *, spec=None) -> dict:
    """Validate one component record without assigning identity by shape."""
    if not isinstance(raw, dict):
        raise MechanicsError("a component record must be an object")
    component_id = str(raw.get("component_id") or raw.get("id") or "").strip()
    if not component_id:
        raise MechanicsError("a component needs an explicit component_id")
    label = _text(raw.get("label") or raw.get("name"), 160) or component_id
    class_ = str(raw.get("class") or raw.get("component_class") or "").strip().lower()
    if class_ not in COMPONENT_CLASSES:
        raise MechanicsError(f"unsupported component class {class_!r}")
    status = str(raw.get("accuracy_status") or "inferred").strip().lower()
    if status not in AUTO_STATUSES:
        raise MechanicsError(f"accuracy status {status!r} cannot be set automatically")
    evidence = list(raw.get("evidence") or raw.get("source_references") or [])
    evidence = [str(item).strip() for item in evidence if str(item or "").strip()]
    if not evidence:
        raise MechanicsError("a component needs at least one evidence reference")
    dimensions: dict[str, float] = {}
    for path, value in (raw.get("dimensions") or {}).items():
        number = _finite(value)
        if number is None or number <= 0:
            raise MechanicsError(f"dimension {path!r} must be a positive finite number")
        dimensions[str(path)] = round(number, 6)
    mounts: list[dict] = []
    for mount in raw.get("mounts") or []:
        if not isinstance(mount, dict):
            raise MechanicsError("each mount must be an object")
        target = str(mount.get("target") or "").strip()
        kind = str(mount.get("kind") or "fixed").strip().lower()
        if kind not in RELATION_CLASSES:
            raise MechanicsError(f"unsupported mount kind {kind!r}")
        if not target:
            raise MechanicsError("a mount needs an explicit target component")
        mounts.append({
            "target": target,
            "kind": kind,
            "evidence": [str(item) for item in (mount.get("evidence") or [])
                         if str(item or "").strip()],
            "accuracy_status": str(
                mount.get("accuracy_status") or status).strip().lower(),
        })
    interfaces: list[dict] = []
    for interface in raw.get("interfaces") or []:
        if not isinstance(interface, dict):
            raise MechanicsError("each interface must be an object")
        interfaces.append({
            "id": _text(interface.get("id"), 120),
            "kind": str(interface.get("kind") or "unknown").strip().lower(),
            "target": str(interface.get("target") or "").strip(),
            "detail": _text(interface.get("detail"), 240),
        })
    canonical_id = str(raw.get("canonical_component") or "").strip()
    if canonical_id and canonical_id not in COMPONENTS:
        raise MechanicsError(f"unknown canonical component {canonical_id!r}")
    field_scope: list[str] = []
    if canonical_id:
        field_scope = list(COMPONENTS[canonical_id].fields)
    elif spec is not None:
        for path, field in FIELDS.items():
            if _text(raw.get("name") or component_id, 160).lower() in path.lower():
                field_scope.append(path)
    return {
        "schema_version": MECHANICS_SCHEMA_VERSION,
        "id": str(raw.get("record_id") or new_id("comp")),
        "component_id": component_id,
        "label": label,
        "class": class_,
        "canonical_component": canonical_id,
        "geometry": {
            "source": str(raw.get("geometry_source") or "observed_evidence"),
            "parametric": bool(raw.get("parametric", False)),
            "scene_parts": [str(item) for item in (raw.get("scene_parts") or [])
                            if str(item or "").strip()],
        },
        "dimensions": dimensions,
        "pose": {
            "position_mm": _vector(raw.get("position_mm"), 3),
            "axis": _vector(raw.get("axis"), 3),
            "rotation_deg": _finite((raw.get("pose") or {}).get("rotation_deg")
                                    if isinstance(raw.get("pose"), dict)
                                    else raw.get("rotation_deg")),
        },
        "material": _text(raw.get("material"), 160) or "unknown",
        "mounts": mounts,
        "interfaces": interfaces,
        "evidence": evidence,
        "confidence": _confidence(raw.get("confidence")),
        "accuracy_status": status,
        "field_scope": field_scope,
        "identification_claim": False,
        "can_mutate_spec": False,
        "review": {"status": "needs_review", "decision": "", "reviewer": "",
                   "note": "", "reviewed_at": None},
        "created_at": round(time.time(), 3),
    }


def normalise_relation(raw: dict, *, components: Iterable[str] = ()) -> dict:
    """Validate one constraint without claiming a measured gear ratio."""
    if not isinstance(raw, dict):
        raise MechanicsError("a constraint must be an object")
    kind = str(raw.get("type") or raw.get("kind") or "").strip().lower()
    if kind not in RELATION_CLASSES:
        raise MechanicsError(f"unsupported relation type {kind!r}")
    source = str(raw.get("source") or raw.get("from") or "").strip()
    target = str(raw.get("target") or raw.get("to") or "").strip()
    if not source or not target or source == target:
        raise MechanicsError("a constraint needs two distinct component ids")
    known = set(str(item) for item in components or [])
    if known and (source not in known or target not in known):
        raise MechanicsError("a constraint references an unknown component id")
    status = str(raw.get("accuracy_status") or "inferred").strip().lower()
    if status not in AUTO_STATUSES:
        raise MechanicsError(f"accuracy status {status!r} cannot be set automatically")
    evidence = [str(item).strip() for item in (raw.get("evidence") or [])
                if str(item or "").strip()]
    if not evidence:
        raise MechanicsError("a constraint needs at least one evidence reference")
    observed = bool(raw.get("observed", status in ("observed", "measured")))
    parameters: dict[str, Any] = {}
    if kind == "revolute":
        parameters["axis"] = _vector(raw.get("axis"), 3)
    elif kind == "slider":
        parameters["direction"] = _vector(raw.get("direction"), 3)
        travel = _finite(raw.get("travel_mm"))
        parameters["travel_mm"] = round(travel, 6) if travel is not None else None
    elif kind == "gear":
        ratio = _finite(raw.get("ratio"))
        parameters["ratio"] = round(ratio, 6) if ratio is not None else None
        parameters["ratio_source"] = _text(raw.get("ratio_source"), 160)
    elif kind == "spring":
        rate = _finite(raw.get("rate"))
        parameters["rate"] = round(rate, 6) if rate is not None else None
        parameters["unit"] = _text(raw.get("unit"), 40) or "unknown"
    elif kind == "cam":
        parameters["profile"] = _text(raw.get("profile"), 160)
    elif kind == "shaft":
        parameters["axis"] = _vector(raw.get("axis"), 3)
    return {
        "schema_version": MECHANICS_SCHEMA_VERSION,
        "id": str(raw.get("id") or new_id("rel")),
        "type": kind,
        "source": source,
        "target": target,
        "observed": observed,
        "hypothesis": not observed,
        "accuracy_status": status,
        "evidence": evidence,
        "reason": _text(raw.get("reason") or "declared from evidence", 400),
        "expected_effect": _text(raw.get("expected_effect"), 240),
        "parameters": parameters,
        "confidence": _confidence(raw.get("confidence"),
                                  cap=0.9 if observed else 0.7),
        "can_mutate_spec": False,
        "created_at": round(time.time(), 3),
    }


def _seen(items: Iterable[Any], limit: int = MAX_RECORDS) -> list[str]:
    return list(dict.fromkeys(
        str(item).strip() for item in items or [] if str(item or "").strip()))[:limit]


def build_mechanism_report(components: Iterable[dict] = (),
                           relations: Iterable[dict] = (), *,
                           spec=None, evidence=None, checksum: str = "",
                           revision: int = 0, reviewer_note: str = "") -> dict:
    """Assemble a validated, inspectable mechanism graph report."""
    evidence = evidence or {}
    normalised: list[dict] = []
    for raw in list(components or [])[:MAX_RECORDS]:
        normalised.append(normalise_component(raw, spec=spec))
    ids = _seen(item["component_id"] for item in normalised)
    if len(ids) != len(normalised):
        raise MechanicsError("duplicate component_id values are not allowed")
    links: list[dict] = []
    for raw in list(relations or [])[:MAX_RECORDS]:
        links.append(normalise_relation(raw, components=ids))
    link_ids = _seen(item["id"] for item in links)
    if len(link_ids) != len(links):
        raise MechanicsError("duplicate constraint ids are not allowed")
    adjacency: dict[str, list[dict]] = {item: [] for item in ids}
    for link in links:
        adjacency[link["source"]].append({
            "target": link["target"], "type": link["type"],
            "observed": link["observed"], "id": link["id"]})
        adjacency[link["target"]].append({
            "target": link["source"], "type": link["type"],
            "observed": link["observed"], "id": link["id"]})
    counts = {kind: 0 for kind in RELATION_CLASSES}
    for link in links:
        counts[link["type"]] += 1
    return {
        "schema_version": MECHANICS_SCHEMA_VERSION,
        "kind": "re_mechanism",
        "id": new_id("mechgraph"),
        "component_class_counts": {
            kind: sum(1 for item in normalised if item["class"] == kind)
            for kind in COMPONENT_CLASSES
        },
        "components": normalised,
        "relations": links,
        "constraint_graph": {
            "nodes": ids,
            "edges": [{"from": link["source"], "to": link["target"],
                       "type": link["type"], "id": link["id"],
                       "observed": link["observed"],
                       "hypothesis": link["hypothesis"]} for link in links],
            "adjacency": adjacency,
        },
        "relation_counts": counts,
        "observed_count": sum(1 for link in links if link["observed"]),
        "hypothesis_count": sum(1 for link in links if link["hypothesis"]),
        "evidence_source_counts": {
            "assets": len(evidence.get("assets") or []),
            "measurements": len(evidence.get("measurements") or []),
            "vision_proposals": len(evidence.get("vision_proposals") or []),
            "component_records": len(normalised),
        },
        "checksum": str(checksum or ""),
        "revision": int(revision or 0),
        "reviewer_note": _text(reviewer_note, 400),
        "reviewed": False,
        "approved": False,
        "can_mutate_spec": False,
        "identification_performed": False,
        "limitations": [
            "Component class is declared by the operator, not inferred from shape.",
            "A hypothesis is not a measured constraint and stays visibly hypothesised.",
            "Gear ratios, spring rates and cam profiles are not derived from photographs.",
            "This graph does not solve motion or validate physical feasibility.",
        ],
        "created_at": round(time.time(), 3),
    }


def review_mechanism(report: dict, patch: dict, *, components: dict | None = None,
                     relations: dict | None = None) -> dict:
    """Apply explicit review decisions to records without mutating the original.

    ``components`` maps component_id -> {decision, ...}; ``relations`` maps
    constraint id -> {decision, observed, ...}.  Only reviewed records may carry
    ``validated`` accuracy, and rejected records remain in the graph with their
    rejection visible for audit.
    """
    if not isinstance(report, dict) or report.get("kind") != "re_mechanism":
        raise MechanicsError("a mechanism graph report is required")
    patch = dict(patch or {})
    note = _text(patch.get("note"), 400)
    if len(note) < MIN_REVIEW_NOTE:
        raise MechanicsError(
            f"a review note of at least {MIN_REVIEW_NOTE} characters is required")
    record = copy.deepcopy(report)
    comp_updates = dict(components or patch.get("components") or {})
    rel_updates = dict(relations or patch.get("relations") or {})
    for item in record["components"]:
        update = dict(comp_updates.get(item["component_id"]) or {})
        decision = str(update.get("decision") or "").strip().lower()
        if not decision:
            continue
        if decision not in REVIEW_DECISIONS:
            raise MechanicsError(f"unsupported review decision {decision!r}")
        item["review"] = {
            "status": {"accept": "accepted", "correct": "corrected",
                       "reject": "rejected"}[decision],
            "decision": decision,
            "reviewer": _text(update.get("reviewer") or patch.get("reviewer") or "user", 120),
            "note": _text(update.get("note") or note, 400),
            "reviewed_at": round(time.time(), 3),
        }
        if decision == "reject":
            item["accuracy_status"] = "unknown"
        else:
            item["accuracy_status"] = "validated"
            for key in ("label", "material", "class", "canonical_component"):
                if key in update:
                    item[key] = update[key]
            if "dimensions" in update and isinstance(update["dimensions"], dict):
                item["dimensions"].update({
                    str(path): round(number, 6)
                    for path, number in update["dimensions"].items()
                    if _finite(number) is not None and float(number) > 0})
            if "confidence" in update:
                item["confidence"] = _confidence(update["confidence"], cap=0.95)
    for item in record["relations"]:
        update = dict(rel_updates.get(item["id"]) or {})
        decision = str(update.get("decision") or "").strip().lower()
        if not decision:
            continue
        if decision not in REVIEW_DECISIONS:
            raise MechanicsError(f"unsupported review decision {decision!r}")
        item["review"] = {
            "status": {"accept": "accepted", "correct": "corrected",
                       "reject": "rejected"}[decision],
            "decision": decision,
            "reviewer": _text(update.get("reviewer") or patch.get("reviewer") or "user", 120),
            "note": _text(update.get("note") or note, 400),
            "reviewed_at": round(time.time(), 3),
        }
        if decision == "reject":
            item["accuracy_status"] = "unknown"
            item["observed"] = False
            item["hypothesis"] = True
        else:
            item["accuracy_status"] = "validated"
            if "observed" in update:
                item["observed"] = bool(update["observed"])
                item["hypothesis"] = not item["observed"]
            if "reason" in update:
                item["reason"] = _text(update["reason"], 400)
            if "confidence" in update:
                item["confidence"] = _confidence(update["confidence"], cap=0.95)
    for edge in record["constraint_graph"]["edges"]:
        updated = next((item for item in record["relations"]
                        if item["id"] == edge["id"]), None)
        if updated is not None:
            edge["observed"] = updated["observed"]
            edge["hypothesis"] = updated["hypothesis"]
    for node in record["constraint_graph"]["adjacency"].values():
        for edge in node:
            updated = next((item for item in record["relations"]
                            if item["id"] == edge["id"]), None)
            if updated is not None:
                edge["observed"] = updated["observed"]
    # Recalculate the summary counts after review: an observed constraint that
    # was accepted by a human must stop appearing as an unresolved hypothesis.
    record["relation_counts"] = {
        kind: sum(1 for item in record["relations"] if item["type"] == kind)
        for kind in RELATION_CLASSES
    }
    record["observed_count"] = sum(
        1 for item in record["relations"] if item["observed"])
    record["hypothesis_count"] = sum(
        1 for item in record["relations"] if item["hypothesis"])
    record["reviewed"] = True
    record["approved"] = any(
        str((item.get("review") or {}).get("decision") or "") == "accept"
        for item in record["components"] + record["relations"])
    record["review"] = {
        "reviewer": _text(patch.get("reviewer") or "user", 120),
        "note": note,
        "reviewed_at": round(time.time(), 3),
    }
    record["updated_at"] = round(time.time(), 3)
    return record
