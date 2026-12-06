"""Deterministic evaluation of Mechanical Intelligence Layer predictions.

Evaluation is standard-library only.  Records are matched by id, detections
with boxes are scored by IoU, and all metrics are computed from supplied data.
Malformed or non-finite input fails closed with :class:`IntelligenceError`.
"""

from __future__ import annotations

import json
import math
import time
import uuid
from typing import Any

from .base import TASKS, IntelligenceError

EVALUATION_SCHEMA_VERSION = 1

_ITEM_KEYS = (
    "findings", "detections", "instances", "candidates", "estimates",
    "parameters", "motion", "depth_bands", "ground_truth", "truth",
    "annotations", "predictions", "measurements",
)
_ID_KEYS = ("id", "record_id", "feature_id", "measurement_id", "target")
_MM_PREFERRED = ("diameter_mm", "value_mm", "length_mm", "depth_mm",
                 "apparent_span_mm", "major_axis_mm", "minor_axis_mm")
_BOX_KEYS = ("bbox_px", "bbox", "bounds_px", "box")
_MIN_IOU = 0.5


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _ensure_safe(value: Any, label: str) -> None:
    try:
        json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise IntelligenceError(f"malformed {label}: {exc}") from exc


def _items(value: Any, label: str) -> list[dict]:
    if value is None or value == "":
        return []
    if isinstance(value, dict):
        for key in _ITEM_KEYS:
            if key in value and isinstance(value[key], (list, tuple, dict)):
                return _items(value[key], label)
        rows = []
        for key, item in value.items():
            if isinstance(item, dict):
                row = dict(item)
                row.setdefault("id", key)
                rows.append(row)
            else:
                rows.append({"id": str(key), "label": str(item)})
        return rows
    if isinstance(value, (list, tuple)):
        rows = []
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                raise IntelligenceError(f"{label}[{index}] must be an object")
            rows.append(dict(item))
        return rows
    raise IntelligenceError(f"{label} must be an object or a list")


def _container_items(container: dict, label: str) -> list[dict]:
    for key in _ITEM_KEYS:
        if key in container:
            return _items(container[key], label)
    return []


def _truth_items(record: dict) -> list[dict]:
    if not isinstance(record, dict):
        raise IntelligenceError("each dataset record must be an object")
    data = record.get("data")
    for container in (record, data if isinstance(data, dict) else {}):
        items = _container_items(container, "ground truth")
        if items:
            return items
    return []


def _prediction_items(prediction: dict) -> list[dict]:
    return _container_items(prediction, "prediction")


def _ids(item: dict) -> set[str]:
    result = set()
    for key in _ID_KEYS:
        value = item.get(key)
        if value not in (None, ""):
            result.add(str(value))
    return result


def _box(item: dict) -> list[float] | None:
    candidates = [item.get(key) for key in _BOX_KEYS]
    geometry = item.get("geometry")
    if isinstance(geometry, dict):
        candidates.extend(geometry.get(key) for key in _BOX_KEYS)
    for candidate in candidates:
        if candidate in (None, ""):
            continue
        if not isinstance(candidate, (list, tuple)) or len(candidate) < 4:
            continue
        numbers = [_finite(value) for value in candidate[:4]]
        if any(number is None for number in numbers):
            continue
        x0, y0, x1, y1 = numbers  # type: ignore[misc]
        return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
    return None


def _iou(first: list[float], second: list[float]) -> float:
    width = max(0.0, min(first[2], second[2]) - max(first[0], second[0]))
    height = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
    intersection = width * height
    area_a = max(0.0, first[2] - first[0]) * max(0.0, first[3] - first[1])
    area_b = max(0.0, second[2] - second[0]) * max(0.0, second[3] - second[1])
    union = area_a + area_b - intersection
    return round(intersection / union, 6) if union > 0 else 0.0


def _mm_values(item: dict) -> dict[str, float]:
    values: dict[str, float] = {}
    for key, value in item.items():
        if not str(key).endswith("_mm"):
            continue
        number = _finite(value)
        if number is not None:
            values[str(key)] = number
    return values


def _mm_difference(truth: dict, prediction: dict) -> float | None:
    truth_values = _mm_values(truth)
    predicted_values = _mm_values(prediction)
    for key in _MM_PREFERRED:
        if key in truth_values and key in predicted_values:
            return abs(truth_values[key] - predicted_values[key])
    shared = sorted(set(truth_values) & set(predicted_values))
    if not shared:
        return None
    return sum(abs(truth_values[key] - predicted_values[key])
               for key in shared) / len(shared)


def _confidence(item: dict) -> float:
    number = _finite(item.get("confidence"))
    if number is None:
        return 0.0
    return max(0.0, min(1.0, number))


def _safe_mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 6) if values else None


def _metrics(stats: dict) -> dict:
    tp, fp, fn = stats["tp"], stats["fp"], stats["fn"]
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)
          if (precision + recall) > 0 else 0.0)
    errors = [abs(value) for value in stats["mm_errors"]]
    calibration = stats["calibration"]
    return {
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "mae_mm": _safe_mean(errors),
        "calibration_error": _safe_mean(calibration),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "count": stats["count"],
    }


def _new_stats() -> dict:
    return {"tp": 0, "fp": 0, "fn": 0, "count": 0,
            "mm_errors": [], "calibration": []}


def evaluate_predictions(dataset: dict, predictions: Any, *, task: str = "detection") -> dict:
    """Score predictions against dataset records using ids and optional IoU."""
    task = str(task or "").strip()
    if task not in TASKS:
        raise IntelligenceError(f"unknown task {task!r}")
    if not isinstance(dataset, dict) or not isinstance(dataset.get("records"), list):
        raise IntelligenceError("a dataset with records is required")
    _ensure_safe(dataset, "dataset")
    if isinstance(predictions, dict):
        if isinstance(predictions.get("predictions"), list):
            items = list(predictions["predictions"])
        elif predictions.get("id") or predictions.get("record_id"):
            items = [predictions]
        else:
            # Also accept an id -> findings mapping supplied by a caller.
            items = []
            for key, value in predictions.items():
                if isinstance(value, dict):
                    row = dict(value)
                    row.setdefault("id", key)
                    items.append(row)
                elif isinstance(value, (list, tuple)):
                    items.append({"id": key, "findings": list(value)})
                else:
                    items.append({"id": key, "label": str(value)})
    elif isinstance(predictions, (list, tuple)):
        items = list(predictions)
    else:
        raise IntelligenceError("predictions must be a list or an object")
    _ensure_safe(items, "predictions")

    by_id: dict[str, dict] = {}
    for record in dataset["records"]:
        if not isinstance(record, dict):
            raise IntelligenceError("each dataset record must be an object")
        record_id = str(record.get("id") or "").strip()
        if not record_id:
            raise IntelligenceError("each dataset record needs an id")
        if record_id in by_id:
            raise IntelligenceError(f"duplicate dataset record id {record_id!r}")
        by_id[record_id] = record

    prediction_by_id: dict[str, dict] = {}
    for index, prediction in enumerate(items):
        if not isinstance(prediction, dict):
            raise IntelligenceError(f"prediction {index} must be an object")
        record_id = str(prediction.get("id")
                        or prediction.get("record_id") or "").strip()
        if not record_id:
            raise IntelligenceError(f"prediction {index} needs an id")
        if record_id not in by_id:
            raise IntelligenceError(f"unknown prediction id {record_id!r}")
        if record_id in prediction_by_id:
            raise IntelligenceError(f"duplicate prediction id {record_id!r}")
        prediction_by_id[record_id] = prediction

    overall = _new_stats()
    splits = {name: _new_stats() for name in ("train", "validation", "test")}
    matched: list[dict] = []

    for record_id, record in by_id.items():
        truth = _truth_items(record)
        predicted = _prediction_items(prediction_by_id.get(record_id, {}))
        truth_used: set[int] = set()
        predicted_used: set[int] = set()
        pairs: list[tuple[int, int, float | None]] = []

        for pi, item in enumerate(predicted):
            for identifier in _ids(item):
                match = next((ti for ti, other in enumerate(truth)
                              if ti not in truth_used and identifier in _ids(other)), None)
                if match is not None:
                    pairs.append((match, pi, None))
                    truth_used.add(match)
                    predicted_used.add(pi)
                    break

        for pi, item in enumerate(predicted):
            if pi in predicted_used:
                continue
            box = _box(item)
            if box is None:
                continue
            best_index, best_score = None, 0.0
            for ti, other in enumerate(truth):
                if ti in truth_used:
                    continue
                other_box = _box(other)
                if other_box is None:
                    continue
                score = _iou(box, other_box)
                if score >= _MIN_IOU and score > best_score:
                    best_index, best_score = ti, score
            if best_index is not None:
                pairs.append((best_index, pi, best_score))
                truth_used.add(best_index)
                predicted_used.add(pi)

        split = str(record.get("split") or "unknown")
        stats = splits.setdefault(split, _new_stats())
        for target in (overall, stats):
            target["tp"] += len(pairs)
            target["fp"] += len(predicted) - len(pairs)
            target["fn"] += len(truth) - len(pairs)
            target["count"] += 1
        for ti, pi, score in sorted(pairs):
            truth_item, prediction_item = truth[ti], predicted[pi]
            difference = _mm_difference(truth_item, prediction_item)
            confidence = _confidence(prediction_item)
            for target in (overall, stats):
                if difference is not None:
                    target["mm_errors"].append(difference)
                target["calibration"].append(abs(confidence - 1.0))
            matched.append({
                "record_id": record_id,
                "truth_id": str(truth_item.get("id") or truth_item.get("feature_id") or ""),
                "prediction_id": str(prediction_item.get("id")
                                     or prediction_item.get("feature_id") or ""),
                "iou": score,
                "confidence": confidence,
                "mae_mm": difference,
            })
        for pi, prediction_item in enumerate(predicted):
            if pi not in predicted_used:
                stats["calibration"].append(_confidence(prediction_item))
                overall["calibration"].append(_confidence(prediction_item))
        if not truth and not predicted:
            data = record.get("data") if isinstance(record.get("data"), dict) else {}
            truth_value = _finite((data.get("value_mm") if "value_mm" in data
                                   else None) or (data.get("diameter_mm")))
            prediction = prediction_by_id.get(record_id) or {}
            predicted_value = _finite(prediction.get("value_mm",
                                                     prediction.get("diameter_mm")))
            if truth_value is not None and predicted_value is not None:
                difference = abs(truth_value - predicted_value)
                overall["mm_errors"].append(difference)
                stats["mm_errors"].append(difference)

    totals = _metrics(overall)
    per_split = {name: _metrics(stats) for name, stats in sorted(splits.items())}
    return {
        "schema_version": EVALUATION_SCHEMA_VERSION,
        "kind": "re_intelligence_evaluation",
        "id": "eval_" + uuid.uuid4().hex[:12],
        "task": task,
        "dataset_id": str(dataset.get("id") or ""),
        "count": len(by_id),
        "evaluated_count": len(by_id),
        "prediction_count": len(prediction_by_id),
        **totals,
        "per_split": per_split,
        "matched": matched,
        "training_performed": False,
        "learned": False,
        "limitations": [
            "Predictions are matched by id first, then by bounding-box IoU >= 0.5.",
            "calibration_error is mean |confidence - match indicator|, not a "
            "full reliability diagram.",
            "mae_mm is only reported where both sides expose the same mm field.",
            "No metric here trains or updates a model.",
        ],
        "created_at": round(time.time(), 3),
    }
