"""Structured, reviewable vision proposals for reverse engineering.

This module deliberately does not identify watches.  It turns deterministic
raster features or an optional vision-model response into a small set of
component-neutral proposals.  Every proposal carries confidence, source
references, an evidence class and an explicit review state.  Automated output
can never become a canonical component or spec value without human review.

The adapter boundary is replaceable: callers may register an object implementing
:class:`VisionAdapter` instead of changing the API or the evidence schema.
"""

from __future__ import annotations

import copy
import math
import re
import time
from typing import Any, Callable, Iterable

VISION_SCHEMA_VERSION = 1

ADAPTER_DETERMINISTIC = "deterministic"
ADAPTER_LLM = "llm"

PROPOSAL_CATEGORIES = (
    "edge", "circle", "ellipse", "line", "component_candidate",
    "alignment_anchor", "material_candidate",
)
ACCURACY_STATUSES = (
    "observed", "measured", "estimated", "inferred",
    "user_confirmed", "validated", "unknown",
)
DECISIONS = ("accept", "correct", "reject")
AUTO_STATUSES = ("observed", "estimated", "inferred", "unknown")

MAX_PROPOSALS = 16
MAX_ONE_VIEW_CONFIDENCE = 0.85
MAX_MULTI_VIEW_CONFIDENCE = 0.90
MAX_HUMAN_CONFIDENCE = 0.95

_EXACT_CLAIM_RE = re.compile(
    r"\b(exact(ly)?\s+(model|id|match|identification)|definitely|"
    r"confirmed\s+(brand|model)|authentic|guaranteed|certain(ly)?\s+is)\b",
    re.IGNORECASE,
)


class VisionError(ValueError):
    """Raised when a proposed feature is not safe to put into review."""


def new_proposal_id(prefix: str = "vp") -> str:
    import uuid
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _text(value: Any, limit: int = 240) -> str:
    return " ".join(str(value or "").split())[:limit]


def _confidence(value: Any, *, cap: float, default: float = 0.5) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if not math.isfinite(number):
        number = default
    return round(max(0.0, min(cap, number)), 4)


def confidence_cap(reference_count: int, *, automatic: bool = True) -> float:
    """A single photograph cannot support a high-confidence identification."""
    count = max(0, int(reference_count or 0))
    if not automatic:
        return MAX_HUMAN_CONFIDENCE
    if count == 0:
        return 0.30
    if count == 1:
        return MAX_ONE_VIEW_CONFIDENCE
    return MAX_MULTI_VIEW_CONFIDENCE


def normalise_proposal(raw: dict, *, adapter: str, reference_ids: Iterable[Any] = (),
                       image_ids: Iterable[Any] = ()) -> dict:
    """Validate one adapter proposal without accepting its claim as fact."""
    if not isinstance(raw, dict):
        raise VisionError("a proposal must be an object")
    label = _text(raw.get("label") or raw.get("name"), 160)
    category = str(raw.get("category") or "edge").strip().lower()
    reason = _text(raw.get("reason") or raw.get("rationale"), 400)
    if not label:
        raise VisionError("a proposal needs a non-empty label")
    if category not in PROPOSAL_CATEGORIES:
        raise VisionError(f"unsupported proposal category {category!r}")
    if _EXACT_CLAIM_RE.search(f"{label} {reason}"):
        raise VisionError(
            "exact identification claims are not allowed from visual evidence")
    status = str(raw.get("accuracy_status") or "inferred").strip().lower()
    if status not in AUTO_STATUSES:
        raise VisionError(
            f"status {status!r} cannot be assigned by a vision adapter")
    refs = list(dict.fromkeys(
        str(item).strip() for item in (reference_ids or [])
        if str(item or "").strip()))
    images = list(dict.fromkeys(
        str(item).strip() for item in (image_ids or [])
        if str(item or "").strip()))
    cap = confidence_cap(max(len(refs), len(images)))
    return {
        "schema_version": VISION_SCHEMA_VERSION,
        "id": str(raw.get("id") or new_proposal_id()),
        "label": label,
        "category": category,
        "reason": reason or "proposed from visual evidence; needs review",
        "expected_effect": _text(raw.get("expected_effect"), 240),
        "confidence": _confidence(raw.get("confidence"), cap=cap),
        "confidence_cap": cap,
        "accuracy_status": status,
        "adapter": str(adapter or ADAPTER_DETERMINISTIC),
        "source_references": refs,
        "source_images": images,
        "identification_claim": False,
        "can_become_canonical": False,
        "review": {
            "status": "needs_review",
            "decision": "",
            "reviewer": "",
            "note": "",
            "reviewed_at": None,
        },
        "created_at": round(time.time(), 3),
    }


class VisionAdapter:
    """Replaceable source of review-only visual proposals."""

    name = "base"
    description = "Abstract vision adapter."

    def propose(self, features: dict, *, images: list[str] | None = None,
                config: Any = None, progress: Callable[[float, str], None] | None = None,
                cancel: Callable[[], None] | None = None) -> list[dict]:
        raise NotImplementedError


class DeterministicVisionAdapter(VisionAdapter):
    """Turn auditable raster features into neutral, low-risk proposals."""

    name = ADAPTER_DETERMINISTIC
    description = "Deterministic edge/circle/ellipse/line features; no identification."

    def propose(self, features: dict, *, images: list[str] | None = None,
                config: Any = None, progress: Callable[[float, str], None] | None = None,
                cancel: Callable[[], None] | None = None) -> list[dict]:
        items = list((features or {}).get("features") or [])
        proposals: list[dict] = []
        for index, feature in enumerate(items[:MAX_PROPOSALS]):
            if callable(cancel):
                cancel()
            if callable(progress):
                progress((index + 1) / max(1, len(items[:MAX_PROPOSALS])),
                         f"describing feature {index + 1}")
            kind = str(feature.get("type") or "edge").lower()
            if kind not in ("circle", "ellipse", "line"):
                kind = "edge"
            label = f"{kind}-like edge"
            proposals.append({
                "label": label,
                "category": kind,
                "confidence": 0.5 + min(0.2, float(feature.get("area_px") or 0) / 5000.0),
                "accuracy_status": "inferred",
                "reason": "deterministic edge fit; appearance alone does not name a part",
                "expected_effect": "candidate annotation only; needs human review",
            })
        return proposals


class LLMVisionAdapter(VisionAdapter):
    """Optional vision-model adapter; output is structured and fenced."""

    name = ADAPTER_LLM
    description = "Optional JSON vision proposals; advisory only, never canonical."

    def __init__(self, call: Callable | None = None):
        self._call = call

    def propose(self, features: dict, *, images: list[str] | None = None,
                config: Any = None, progress: Callable[[float, str], None] | None = None,
                cancel: Callable[[], None] | None = None) -> list[dict]:
        if callable(cancel):
            cancel()
        if callable(progress):
            progress(0.35, "preparing structured vision prompt")
        call = self._call
        if call is None:
            from . import llm
            call = llm.complete_json
        messages = [
            {"role": "system", "content": (
                "You inspect physical watch references. Return only a JSON object "
                "with a 'proposals' array. Each proposal has label, category, "
                "confidence (0..1), accuracy_status, reason and expected_effect. "
                "Categories: edge, circle, ellipse, line, component_candidate, "
                "alignment_anchor, material_candidate. Never claim an exact watch, "
                "brand, model, movement or component identity from appearance. "
                "Express uncertainty and do not infer hidden mechanisms.")},
            {"role": "user", "content": (
                "Propose only visible, component-neutral observations. Feature "
                "report: " + _text(__import__("json").dumps(
                    (features or {}).get("features") or [])[:6000], 6000) + "\n"
                "Return JSON now.")},
        ]
        if images:
            from .llm import user_content
            messages[-1] = user_content(messages[-1]["content"], images)
        if callable(cancel):
            cancel()
        if callable(progress):
            progress(0.65, "awaiting vision adapter")
        raw = call(messages, config=config)
        if callable(cancel):
            cancel()
        if not isinstance(raw, dict):
            raise VisionError("vision adapter returned a non-object response")
        proposals = raw.get("proposals")
        if not isinstance(proposals, list):
            raise VisionError("vision adapter response has no proposals array")
        return [item for item in proposals[:MAX_PROPOSALS] if isinstance(item, dict)]


_ADAPTERS: dict[str, VisionAdapter] = {
    ADAPTER_DETERMINISTIC: DeterministicVisionAdapter(),
    ADAPTER_LLM: LLMVisionAdapter(),
}


def register_adapter(adapter: VisionAdapter) -> None:
    """Install a replaceable adapter for the named backend."""
    if not isinstance(adapter, VisionAdapter) or not adapter.name:
        raise VisionError("adapter must be a VisionAdapter with a name")
    _ADAPTERS[adapter.name] = adapter


def get_adapter(name: str) -> VisionAdapter:
    adapter = _ADAPTERS.get(str(name or ADAPTER_DETERMINISTIC))
    if adapter is None:
        raise VisionError(f"unknown vision adapter {name!r}")
    return adapter


def adapter_catalog() -> list[dict]:
    return [{"name": item.name, "description": item.description}
            for item in _ADAPTERS.values()]


def make_vision_report(*, adapter: str, proposals: list[dict],
                       reference_ids: Iterable[Any] = (),
                       image_ids: Iterable[Any] = (),
                       feature_report_id: str = "",
                       limitations: Iterable[Any] = ()) -> dict:
    """Wrap validated proposals in an inspectable, review-only report."""
    refs = [str(item) for item in reference_ids if str(item or "").strip()]
    images = [str(item) for item in image_ids if str(item or "").strip()]
    items = [normalise_proposal(
        item, adapter=adapter, reference_ids=refs, image_ids=images)
        for item in proposals[:MAX_PROPOSALS]]
    base_limits = [
        "Visual evidence is not an exact identification of a watch or movement.",
        "Hidden surfaces, internal parts and gear ratios cannot be seen here.",
        "Confidence is capped by the number and quality of source references.",
        "No proposal changes the canonical design until explicitly reviewed and committed.",
    ]
    return {
        "schema_version": VISION_SCHEMA_VERSION,
        "kind": "re_vision_proposal",
        "id": new_proposal_id("vis"),
        "adapter": str(adapter),
        "proposals": items,
        "proposal_count": len(items),
        "source_references": refs,
        "source_images": images,
        "feature_report_id": str(feature_report_id or ""),
        "identification_performed": False,
        "can_mutate_spec": False,
        "requires_human_review": True,
        "limitations": base_limits + [str(item) for item in limitations or []],
        "created_at": round(time.time(), 3),
    }


def review_proposal(proposal: dict, patch: dict) -> dict:
    """Apply an explicit human correction/acceptance/rejection to one proposal."""
    if not isinstance(proposal, dict):
        raise VisionError("a stored proposal is required")
    allowed = {"decision", "label", "category", "confidence", "reason",
               "reviewer", "note"}
    unknown = set(patch or {}) - allowed
    if unknown:
        raise VisionError("unsupported review fields: " + ", ".join(sorted(unknown)))
    decision = str((patch or {}).get("decision") or "accept").strip().lower()
    if decision not in DECISIONS:
        raise VisionError(f"unsupported review decision {decision!r}")
    record = copy.deepcopy(proposal)
    category = str(patch.get("category") or record.get("category") or "edge")
    if category not in PROPOSAL_CATEGORIES:
        raise VisionError(f"unsupported proposal category {category!r}")
    label = _text(patch.get("label") or record.get("label"), 160)
    reason = _text(patch.get("reason") or record.get("reason"), 400)
    if not label:
        raise VisionError("a reviewed proposal needs a label")
    if _EXACT_CLAIM_RE.search(f"{label} {reason}"):
        raise VisionError("exact identification claims are not allowed in review")
    cap = confidence_cap(
        max(len(record.get("source_references") or []),
            len(record.get("source_images") or [])), automatic=False)
    accuracy = "unknown" if decision == "reject" else "user_confirmed"
    review = dict(record.get("review") or {})
    review.update({
        "status": {"accept": "accepted", "correct": "corrected",
                   "reject": "rejected"}[decision],
        "decision": decision,
        "reviewer": _text(patch.get("reviewer") or "user", 120) or "user",
        "note": _text(patch.get("note"), 400),
        "reviewed_at": round(time.time(), 3),
    })
    record.update({
        "label": label,
        "category": category,
        "reason": reason,
        "confidence": _confidence(
            patch.get("confidence", record.get("confidence")), cap=cap),
        "accuracy_status": accuracy,
        "review": review,
        "updated_at": round(time.time(), 3),
    })
    return record
