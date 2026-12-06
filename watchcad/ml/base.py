"""Mechanical Intelligence Layer: replaceable adapters and review-only results.

This module defines the small adapter boundary used by the mechanical
intelligence tasks.  It is standard-library only.  No adapter trains a model,
no adapter may change a canonical spec, and every result is capped, evidenced
and left in a needs-review state.  Adapter implementations live in
:mod:`watchcad.ml.adapters` and are registered here at import time.
"""

from __future__ import annotations

import copy
import json
import math
import re
import time
import uuid
from typing import Any

INTELLIGENCE_SCHEMA_VERSION = 1

TASKS = (
    "detection",
    "segmentation",
    "multiview",
    "depth",
    "recognition",
    "estimation",
    "video",
    "parameter",
)

ACCURACY_STATUSES = ("observed", "estimated", "inferred", "unknown")
MAX_CONFIDENCE = 0.90

# Claims of a unique identity are never accepted from an automatic adapter.
# Negated forms ("no exact model claim is made") describe a limit and are safe.
_EXACT_CLAIM_RE = re.compile(
    r"\b(?:exact(?:ly)?\s+(?:the\s+)?(?:brand|model|match|identification|"
    r"identity|replica|copy|watch|movement)|definitely|"
    r"confirmed\s+(?:brand|model|identity)|authentic|guaranteed|"
    r"certain(?:ly)?\s+(?:is|the)|identical\s+to)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(?:no|not|never|without|cannot|can't|does not|do not|isn't|"
    r"reject(?:s|ed)?|avoid(?:s|ed)?|forbid(?:den|s)?|deny|denies)\b"
    r"[^.!?]{0,48}$",
    re.IGNORECASE,
)

_RESERVED_KEYS = frozenset({
    "schema_version", "kind", "id", "task", "adapter", "created_at",
    "available", "findings", "evidence", "accuracy_status", "confidence",
    "confidence_cap", "review", "needs_review", "can_mutate_spec",
    "identification_claim", "identification_performed", "learned",
})
_SORTED_LIST_KEYS = (
    "findings", "detections", "instances", "candidates", "estimates",
    "parameters", "motion", "depth_bands",
)


class IntelligenceError(ValueError):
    """Raised when an adapter output or registration is not safe to use."""


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False)


def _json_safe(value: Any, *, path: str = "result") -> Any:
    """Copy a value into a JSON-safe shape, rejecting non-finite numbers."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise IntelligenceError(f"non-finite value at {path}")
        return float(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item, path=f"{path}.{key}")
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item, path=f"{path}[{index}]")
                for index, item in enumerate(value)]
    raise IntelligenceError(f"unsupported value at {path}: {type(value).__name__}")


def _sort_records(items: list) -> list:
    """Stable canonical ordering so deterministic adapters are reproducible."""
    def key(item: Any) -> str:
        try:
            return _canonical(item)
        except (TypeError, ValueError):
            return str(item)

    return sorted(items, key=key)


def _cap_confidences(value: Any) -> Any:
    """Apply the automatic confidence cap at every nesting level."""
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if str(key) == "confidence" and item is not None:
                result[key] = _confidence(item)
            else:
                result[key] = _cap_confidences(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_cap_confidences(item) for item in value]
    return value


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        output: list[str] = []
        for key, item in value.items():
            if isinstance(key, str):
                output.append(key)
            output.extend(_strings(item))
        return output
    if isinstance(value, (list, tuple)):
        output = []
        for item in value:
            output.extend(_strings(item))
        return output
    if isinstance(value, set):
        output = []
        for item in sorted(value, key=str):
            output.extend(_strings(item))
        return output
    return []


def _has_exact_claim(value: Any) -> bool:
    for text in _strings(value):
        for match in _EXACT_CLAIM_RE.finditer(text):
            prefix = text[max(0, match.start() - 48):match.start()]
            if not _NEGATION_RE.search(prefix):
                return True
    return False


def _as_evidence(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        for key in ("id", "reference_id", "source", "asset_id", "feature_id"):
            if value.get(key) not in (None, ""):
                return [str(value[key])]
        return [_canonical(_json_safe(value))[:240]]
    if isinstance(value, (list, tuple)):
        items: list[str] = []
        for item in value:
            items.extend(_as_evidence(item))
        return items
    if isinstance(value, set):
        items = []
        for item in sorted(value, key=str):
            items.extend(_as_evidence(item))
        return items
    text = str(value).strip()
    return [text] if text else []


def _confidence(value: Any, *, default: float = 0.0, cap: float = MAX_CONFIDENCE) -> float:
    number = _finite(default if value is None else value)
    if number is None:
        raise IntelligenceError("confidence must be a finite number")
    return round(max(0.0, min(cap, number)), 4)


class Adapter:
    """Abstract, replaceable source of task results.

    The default implementation is deliberately unavailable: a subclass must
    opt in to running and must return a dictionary through
    :func:`normalise_result`.
    """

    name = "base"
    task = ""
    description = "Abstract intelligence adapter."
    learned = False
    network_by_default = False

    def available(self) -> bool:
        return False

    def capabilities(self) -> dict:
        return {
            "name": str(self.name),
            "task": str(self.task),
            "description": str(self.description),
            "available": bool(self.available()),
            "learned": bool(self.learned),
            "can_mutate_spec": False,
            "network_by_default": bool(self.network_by_default),
        }

    def run(self, payload: dict) -> dict:
        raise IntelligenceError(f"adapter {self.name!r} cannot run")


# Name -> adapter, per task.  Insertion order is the registration order.
_ADAPTERS: dict[str, dict[str, Adapter]] = {task: {} for task in TASKS}


def register_adapter(adapter: Adapter) -> Adapter:
    """Install a replacement adapter for a task and return it."""
    if not isinstance(adapter, Adapter):
        raise IntelligenceError("adapter must be an Adapter instance")
    name = str(adapter.name or "").strip()
    task = str(adapter.task or "").strip()
    if not name:
        raise IntelligenceError("adapter must have a name")
    if task not in TASKS:
        raise IntelligenceError(f"unknown adapter task {task!r}")
    _ADAPTERS.setdefault(task, {})[name] = adapter
    return adapter


def get_adapter(task: str, name: str | None = None) -> Adapter:
    """Return a named adapter, or the first available adapter for a task."""
    task = str(task or "").strip()
    if task not in TASKS:
        raise IntelligenceError(f"unknown task {task!r}")
    candidates = _ADAPTERS.get(task) or {}
    if name is not None:
        adapter = candidates.get(str(name))
        if adapter is None:
            raise IntelligenceError(f"unknown adapter {name!r} for task {task!r}")
        return adapter
    for adapter in candidates.values():
        if adapter.available():
            return adapter
    if candidates:
        # The default adapter is still returned when its external dependency
        # is absent: run() then reports the concrete, honest failure.
        return next(iter(candidates.values()))
    raise IntelligenceError(f"no adapter registered for task {task!r}")


def adapter_catalog(task: str = "") -> list[dict]:
    """Describe registered adapters, including whether each can run."""
    selected = [str(task)] if task else list(TASKS)
    for item in selected:
        if item not in TASKS:
            raise IntelligenceError(f"unknown task {item!r}")
    rows: list[dict] = []
    for key in selected:
        for name, adapter in sorted((_ADAPTERS.get(key) or {}).items()):
            rows.append({
                "task": key,
                "name": name,
                "description": str(adapter.description),
                "available": bool(adapter.available()),
                "capabilities": adapter.capabilities(),
            })
    return rows


def normalise_result(task: str, raw: dict, *, adapter: str,
                     evidence: Any = None) -> dict:
    """Validate one adapter result without accepting any claim as fact.

    All results share the same review envelope: a confidence cap, a restricted
    accuracy status, a stable id, a needs-review state, no spec mutation and
    no identification claim.  Findings and task-specific record lists are
    canonically sorted for reproducibility.
    """
    task = str(task or "").strip()
    if task not in TASKS:
        raise IntelligenceError(f"unknown task {task!r}")
    if not isinstance(raw, dict):
        raise IntelligenceError("adapter result must be an object")
    if _has_exact_claim(raw) or _has_exact_claim(evidence):
        raise IntelligenceError("exact identification claims are not allowed")

    safe = _cap_confidences(_json_safe(raw, path="result"))
    findings = safe.get("findings") or []
    if not isinstance(findings, list):
        raise IntelligenceError("findings must be a list")
    if any(not isinstance(item, dict) for item in findings):
        raise IntelligenceError("each finding must be an object")

    status = str(safe.get("accuracy_status") or "unknown").strip().lower()
    if status not in ACCURACY_STATUSES:
        raise IntelligenceError(f"unsupported accuracy status {status!r}")
    confidence = _confidence(safe.get("confidence"))

    result: dict = {
        "schema_version": INTELLIGENCE_SCHEMA_VERSION,
        "kind": "re_intelligence_result",
        "id": "intel_" + uuid.uuid4().hex[:12],
        "task": task,
        "adapter": _text(adapter, 120),
        "created_at": round(time.time(), 3),
        "available": True,
        "findings": _sort_records(findings),
        "evidence": list(dict.fromkeys(
            _as_evidence(evidence) + _as_evidence(safe.get("evidence")))),
        "accuracy_status": status,
        "confidence": confidence,
        "confidence_cap": MAX_CONFIDENCE,
        "review": {
            "status": "needs_review",
            "decision": "",
            "reviewer": "",
            "note": "",
            "reviewed_at": None,
        },
        "needs_review": True,
        "can_mutate_spec": False,
        "identification_claim": False,
        "identification_performed": False,
        "learned": bool(safe.get("learned", False)),
        "model_type": _text(safe.get("model_type") or "rule_based", 120),
    }

    for key, value in safe.items():
        if key in _RESERVED_KEYS or key == "evidence":
            continue
        if key in _SORTED_LIST_KEYS and isinstance(value, list):
            value = _sort_records(value)
        result[key] = value

    result["findings"] = _sort_records(findings)
    supplied_limits = result.get("limitations") or []
    if not isinstance(supplied_limits, list):
        raise IntelligenceError("limitations must be a list")
    result["limitations"] = [str(item) for item in supplied_limits] + [
        "Advisory result only; a human review is required before any use.",
        "No learned model is implied unless the adapter explicitly says so.",
    ]
    return copy.deepcopy(result)


# Defaults are registered at import time; optional adapters register themselves
# only when their endpoint/configuration is present (see adapters.py).
from . import adapters as _default_adapters  # noqa: E402

for _adapter in _default_adapters.default_adapters():
    register_adapter(_adapter)
for _adapter in _default_adapters.optional_adapters():
    register_adapter(_adapter)
