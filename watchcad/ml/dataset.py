"""Deterministic dataset assembly for the Mechanical Intelligence Layer.

The builder normalises supplied evidence, reviewed corrections and synthetic
CAD descriptors into hashed records with stable splits.  It never trains a
model and it never invents measurements: synthetic examples are descriptors
passed in by the caller, stored without added numeric values.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import time
import uuid
from typing import Any

from .base import IntelligenceError

DATASET_SCHEMA_VERSION = 1

SOURCES = ("evidence", "reviewed_corrections", "synthetic_cad")
_SPLIT_NAMES = ("train", "validation", "test")
_REVIEW_STATUSES = ("accepted", "accepted_with_correction", "corrected", "confirmed")
_SYNTHETIC_KINDS = ("spec", "canonical_spec", "assembly", "assembly_descriptor")
_GENERATED_KEYS = ("spec", "assembly", "descriptor", "components", "reference_id")


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise IntelligenceError(f"record is not JSON-safe: {exc}") from exc


def _source_name(record: dict) -> str:
    source = str(record.get("source") or "").strip().lower()
    review = record.get("review") if isinstance(record.get("review"), dict) else {}
    if (source in ("review", "reviewed", "reviewed_correction",
                   "reviewed_corrections")
            or str(review.get("status") or "").strip().lower() in _REVIEW_STATUSES
            or bool(record.get("reviewed")) and not bool(record.get("synthetic"))):
        return "reviewed_corrections"
    if (source == "synthetic_cad" or bool(record.get("synthetic"))
            or str(record.get("kind") or "").strip().lower() == "synthetic_cad"):
        return "synthetic_cad"
    return "evidence"


def _synthetic_examples(record: dict) -> list[dict]:
    """Derive descriptor-only examples from an explicit spec/assembly record."""
    if _source_name(record) == "synthetic_cad":
        return []
    kind = str(record.get("kind") or "").strip().lower()
    descriptor_keys = [key for key in ("spec", "assembly", "descriptor")
                       if key in record]
    if kind not in _SYNTHETIC_KINDS and not descriptor_keys:
        return []
    descriptor = {key: copy.deepcopy(record[key]) for key in _GENERATED_KEYS
                  if key in record}
    if not descriptor:
        return []
    return [{
        "kind": "synthetic_cad",
        "source": "synthetic_cad",
        "synthetic": True,
        "derived_from": str(record.get("id") or record.get("reference_id") or ""),
        **descriptor,
    }]


def _normalise_record(record: dict, split: tuple[float, float, float]) -> dict:
    if not isinstance(record, dict):
        raise IntelligenceError("each dataset record must be an object")
    data = copy.deepcopy(record)
    for key in ("id", "sha256", "split", "synthetic"):
        data.pop(key, None)
    digest = hashlib.sha256(_canonical(data).encode("utf-8")).hexdigest()
    fraction = int(digest[:16], 16) / float(0xFFFFFFFFFFFFFFFF)
    if fraction < split[0]:
        partition = "train"
    elif fraction < split[0] + split[1]:
        partition = "validation"
    else:
        partition = "test"
    source = _source_name(record)
    return {
        "id": "rec_" + digest[:16],
        "sha256": digest,
        "source_id": str(record.get("id") or record.get("reference_id") or ""),
        "source": source,
        "task": str(record.get("task") or ""),
        "split": partition,
        "synthetic": source == "synthetic_cad",
        "data": data,
    }


def build_dataset(records: list[dict], *, name: str = "watch-intelligence",
                  split: tuple[float, float, float] = (0.8, 0.1, 0.1),
                  include_synthetic: bool = True) -> dict:
    """Build a hashed, deterministically split dataset from supplied records."""
    if not isinstance(records, (list, tuple)):
        raise IntelligenceError("records must be a list")
    if not isinstance(split, (list, tuple)) or len(split) != 3:
        raise IntelligenceError("split must contain train, validation and test fractions")
    fractions = []
    for value in split:
        number = _canonical_number(value)
        if number is None or number < 0:
            raise IntelligenceError("split fractions must be finite and non-negative")
        fractions.append(number)
    if abs(sum(fractions) - 1.0) > 1e-6:
        raise IntelligenceError("split fractions must sum to 1")

    prepared: list[dict] = []
    for record in records:
        if not isinstance(record, dict):
            raise IntelligenceError("each dataset record must be an object")
        if include_synthetic:
            prepared.extend(_synthetic_examples(record))
        if not include_synthetic and _source_name(record) == "synthetic_cad":
            continue
        prepared.append(record)
    normalised = [_normalise_record(record, tuple(fractions)) for record in prepared]
    normalised.sort(key=lambda item: item["sha256"])

    counts = {key: 0 for key in _SPLIT_NAMES}
    sources = {key: 0 for key in SOURCES}
    synthetic_count = 0
    for record in normalised:
        counts[record["split"]] += 1
        sources[record["source"]] += 1
        synthetic_count += int(record["synthetic"])

    return {
        "schema_version": DATASET_SCHEMA_VERSION,
        "kind": "re_intelligence_dataset",
        "id": "ds_" + uuid.uuid4().hex[:12],
        "name": str(name or "watch-intelligence"),
        "created_at": round(time.time(), 3),
        "records": normalised,
        "count": len(normalised),
        "counts": {
            "total": len(normalised),
            **counts,
            "synthetic": synthetic_count,
        },
        "synthetic_count": synthetic_count,
        "sources": sources,
        "split": [round(value, 6) for value in fractions],
        "training_performed": False,
        "learned_model": None,
        "limitations": [
            "Splits are hash assignments, not a random or stratified sample.",
            "No model was trained; this is an evidence index only.",
            "Synthetic records contain only caller-supplied descriptors.",
        ],
    }


def _canonical_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def export_jsonl(dataset: dict) -> str:
    """Export a dataset's normalised records as canonical JSON Lines."""
    if not isinstance(dataset, dict) or not isinstance(dataset.get("records"), list):
        raise IntelligenceError("a dataset with records is required")
    lines = []
    for index, record in enumerate(dataset["records"]):
        if not isinstance(record, dict):
            raise IntelligenceError(f"record {index} must be an object")
        lines.append(_canonical(record))
    return "\n".join(lines) + ("\n" if lines else "")
