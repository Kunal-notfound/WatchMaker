"""Deterministic, replaceable adapters for the mechanical intelligence tasks.

Each adapter returns evidence with an explicit status.  Geometry adapters are
rule-based reads of existing calibration features; they do not train or load a
model, do not name a watch or component, and never mutate a spec.  Optional
HTTP/LLM adapters are fail-closed: without an explicit endpoint/configuration
and transport they raise :class:`IntelligenceError` instead of inventing an
answer.
"""

from __future__ import annotations

import math
import os
from importlib.util import find_spec
from typing import Any

from .base import (
    ACCURACY_STATUSES,
    Adapter,
    IntelligenceError,
    normalise_result,
)
from ..reverse_geometry import GeometryError, alignment_report

_DEG = 360.0


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _number(feature: dict, key: str) -> float | None:
    value = feature.get(key)
    if value is None or value == "":
        return None
    number = _finite(value)
    if number is None:
        raise IntelligenceError(f"non-finite {key} in feature data")
    return number


def _features(payload: dict) -> list[dict]:
    raw = payload.get("features") if isinstance(payload, dict) else None
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise IntelligenceError("features must be a list")
    result = []
    for item in raw:
        if not isinstance(item, dict):
            raise IntelligenceError("each feature must be an object")
        result.append(dict(item))
    return result


def _point(value: Any) -> list[float] | None:
    if value in (None, ""):
        return None
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    x, y = _finite(value[0]), _finite(value[1])
    if x is None or y is None:
        raise IntelligenceError("non-finite pixel coordinate")
    return [round(x, 4), round(y, 4)]


def _bbox(value: Any) -> list[float] | None:
    if value in (None, ""):
        return None
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        raise IntelligenceError("bounding box needs four coordinates")
    numbers = [_finite(item) for item in value[:4]]
    if any(number is None for number in numbers):
        raise IntelligenceError("non-finite bounding box coordinate")
    x0, y0, x1, y1 = numbers  # type: ignore[misc]
    return [round(min(x0, x1), 4), round(min(y0, y1), 4),
            round(max(x0, x1), 4), round(max(y0, y1), 4)]


def _geometry(feature: dict) -> dict:
    kind = str(feature.get("type") or "edge").strip().lower()
    if kind not in ("circle", "ellipse", "line"):
        kind = "edge"
    centre = _point(feature.get("centre_px") or feature.get("center_px")
                    or feature.get("point_px"))
    bbox = _bbox(feature.get("bounds_px") or feature.get("bbox_px")
                 or feature.get("bbox"))
    radius = _number(feature, "radius_px")
    major = _number(feature, "major_radius_px")
    minor = _number(feature, "minor_radius_px")
    rotation = _number(feature, "rotation_deg")
    angle = _number(feature, "angle_deg")
    length = _number(feature, "length_px")
    area = _number(feature, "area_px")
    if bbox is None and centre:
        if kind == "circle" and radius is not None:
            bbox = [centre[0] - radius, centre[1] - radius,
                    centre[0] + radius, centre[1] + radius]
        elif kind == "ellipse" and major is not None:
            bbox = [centre[0] - major, centre[1] - major,
                    centre[0] + major, centre[1] + major]
    return {
        "type": kind,
        "feature_id": str(feature.get("id") or ""),
        "centre_px": centre,
        "bounds_px": bbox,
        "radius_px": radius,
        "major_radius_px": major,
        "minor_radius_px": minor,
        "rotation_deg": rotation,
        "angle_deg": angle,
        "length_px": length,
        "area_px": area,
        "fit_rms_px": _number(feature, "fit_rms_px"),
    }


def _scale(value: Any) -> float | None:
    """Read a calibrated millimetres-per-pixel scale, rejecting invalid ones."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        if value.get("linear_scale_valid") is False:
            return None
        projection = str(value.get("projection")
                         or value.get("view_projection") or "").strip().lower()
        if projection and projection != "orthographic":
            return None
        value = value.get("scale_mm_per_px", value.get("scale"))
    number = _finite(value)
    if number is None or number <= 0:
        return None
    return number


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _limitations(*items: str) -> list[str]:
    return [str(item) for item in items if str(item)]


# ---------------------------------------------------------------------------
# Detection and segmentation
# ---------------------------------------------------------------------------
class DeterministicDetectionAdapter(Adapter):
    """Component-neutral detections from fitted circle/ellipse/line features."""

    name = "deterministic_detection"
    task = "detection"
    description = ("Rule-based detections from calibration features; "
                   "no brand, model or movement identification.")

    def available(self) -> bool:
        return True

    def capabilities(self) -> dict:
        result = super().capabilities()
        result["input_keys"] = ["features", "scale_mm_per_px", "reference_ids"]
        result["calibrated_dimensions"] = True
        return result

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("detection payload must be an object")
        features = _features(payload)
        scale = _scale(payload.get("scale_mm_per_px"))
        references = payload.get("reference_ids") or []
        if not isinstance(references, (list, tuple)):
            raise IntelligenceError("reference_ids must be a list")
        raw_findings: list[dict] = []
        for index, feature in enumerate(features):
            geometry = _geometry(feature)
            kind = geometry["type"]
            centre = geometry["centre_px"] or geometry["bounds_px"]
            area = geometry["area_px"] or 0.0
            if kind == "circle" and geometry["radius_px"] is not None:
                span_px = 2.0 * geometry["radius_px"]
            elif (kind == "ellipse" and geometry["major_radius_px"] is not None
                  and geometry["minor_radius_px"] is not None):
                span_px = 2.0 * math.sqrt(
                    max(0.0, geometry["major_radius_px"] * geometry["minor_radius_px"]))
            elif kind == "line" and geometry["length_px"] is not None:
                span_px = geometry["length_px"]
            else:
                span_px = None
            dimensions: dict = {
                "status": "estimated" if scale is not None and span_px is not None else "unknown",
                "diameter_mm": _round(span_px * scale) if scale is not None
                               and span_px is not None and kind != "line" else None,
                "length_mm": _round(span_px * scale) if scale is not None
                             and span_px is not None and kind == "line" else None,
                "scale_mm_per_px": scale,
                "method": "calibrated pixel span" if scale is not None
                          else "no valid scale supplied",
            }
            if scale is None:
                dimensions["reason"] = (
                    "dimensions are unknown without a valid orthographic scale")
            raw_findings.append({
                "id": f"det_{index + 1:03d}",
                "feature_id": geometry["feature_id"] or f"feat_{index + 1:03d}",
                "label": f"{kind}-like visible edge",
                "category": kind,
                "bounds_px": geometry["bounds_px"],
                "centre_px": centre,
                "geometry": geometry,
                "dimensions": dimensions,
                "accuracy_status": "estimated" if dimensions["status"] == "estimated"
                                   else "unknown",
                "confidence": round(0.40 + min(0.18, area / 4000.0), 4),
                "identification_claim": False,
            })
        status = "estimated" if any(
            item["accuracy_status"] == "estimated" for item in raw_findings) \
            else "unknown"
        confidence = max([item["confidence"] for item in raw_findings], default=0.0)
        return normalise_result(
            "detection", {
                "findings": raw_findings,
                "accuracy_status": status,
                "confidence": confidence,
                "model_type": "deterministic_feature_fit",
                "scale_mm_per_px": scale,
                "detection_count": len(raw_findings),
                "limitations": _limitations(
                    "No brand, model or movement identification is attempted.",
                    "Fitted edges are appearance evidence, not named components.",
                    "Dimensions need a projection-appropriate calibration.",
                ),
            },
            adapter=self.name, evidence=list(references))


class DeterministicSegmentationAdapter(Adapter):
    """Instance candidates with geometric masks derived from fitted features."""

    name = "deterministic_segmentation"
    task = "segmentation"
    description = ("Geometry-only instance masks; every instance is a "
                   "component candidate without a semantic identity.")

    def available(self) -> bool:
        return True

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("segmentation payload must be an object")
        features = _features(payload)
        instances: list[dict] = []
        for index, feature in enumerate(features):
            geometry = _geometry(feature)
            kind = geometry["type"]
            mask = {
                "kind": kind if kind in ("circle", "ellipse") else "bounds",
                "derived_from": "fitted feature geometry; no pixel mask was inferred",
                "bounds_px": geometry["bounds_px"],
                "centre_px": geometry["centre_px"],
                "radius_px": geometry["radius_px"],
                "major_radius_px": geometry["major_radius_px"],
                "minor_radius_px": geometry["minor_radius_px"],
                "rotation_deg": geometry["rotation_deg"],
                "line_angle_deg": geometry["angle_deg"],
                "pixel_mask_present": False,
            }
            instances.append({
                "id": f"inst_{index + 1:03d}",
                "feature_id": geometry["feature_id"] or f"feat_{index + 1:03d}",
                "label": "component_candidate",
                "semantic_identity": None,
                "bounds_px": geometry["bounds_px"],
                "mask": mask,
                "accuracy_status": "inferred",
                "confidence": 0.45,
            })
        return normalise_result(
            "segmentation", {
                "findings": instances,
                "instances": instances,
                "instance_count": len(instances),
                "accuracy_status": "inferred" if instances else "unknown",
                "confidence": 0.45 if instances else 0.0,
                "model_type": "deterministic_geometry_mask",
                "limitations": _limitations(
                    "Masks are fitted primitive geometry, not learned segmentation.",
                    "The label component_candidate carries no semantic identity.",
                    "Occlusion and merged edges can change instance counts.",
                ),
            },
            adapter=self.name, evidence=payload.get("reference_ids"))


# ---------------------------------------------------------------------------
# Multi-view alignment and depth
# ---------------------------------------------------------------------------
class SimilarityAlignmentAdapter(Adapter):
    """Wrap the existing alignment report without inventing a transform."""

    name = "similarity_alignment"
    task = "multiview"
    description = ("Shared-anchor 2D similarity alignment from "
                   "reverse_geometry.alignment_report.")

    def available(self) -> bool:
        return True

    @staticmethod
    def _valid_views(value: Any) -> list[dict]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            raise IntelligenceError("views must be a list")
        views = []
        for item in value:
            if not isinstance(item, dict):
                continue
            if any(item.get(key) for key in ("id", "reference_id", "asset_id")) \
                    or item.get("anchors") or item.get("transform") \
                    or item.get("homography"):
                views.append(dict(item))
        return views

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("alignment payload must be an object")
        views = self._valid_views(payload.get("views"))
        if len(views) < 2:
            return normalise_result(
                "multiview", {
                    "findings": [],
                    "alignment": None,
                    "residual_px": None,
                    "view_count": len(views),
                    "valid_view_count": len(views),
                    "insufficient_views": True,
                    "accuracy_status": "unknown",
                    "confidence": 0.0,
                    "model_type": "reverse_geometry_alignment",
                    "limitations": _limitations(
                        "At least two valid views are required; no transform is fabricated.",
                        "An available adapter can still return insufficient evidence.",
                    ),
                },
                adapter=self.name, evidence=[str(view.get("id") or view.get("reference_id") or "")
                                             for view in views])
        try:
            report = alignment_report(views)
        except (GeometryError, ValueError, TypeError) as exc:
            raise IntelligenceError(f"alignment failed: {exc}") from exc
        residuals = [row.get("residual_px") for row in report.get("views") or []]
        confidences = [_finite(row.get("confidence")) for row in report.get("views") or []]
        confidences = [item for item in confidences if item is not None]
        residual = report.get("mean_residual_px")
        confidence = round(min(0.60, max(confidences, default=0.0)), 4)
        status = "inferred" if int(report.get("resolved_count") or 0) >= 2 else "unknown"
        return normalise_result(
            "multiview", {
                "findings": [],
                "alignment": report,
                "residual_px": residual,
                "residuals_px": [_finite(item) for item in residuals],
                "view_count": len(views),
                "valid_view_count": len(views),
                "insufficient_views": False,
                "accuracy_status": status,
                "confidence": confidence,
                "model_type": "reverse_geometry_alignment",
                "limitations": _limitations(
                    "Declared transforms are recorded, not independently verified.",
                    "Alignment does not recover hidden depth or unseen surfaces.",
                ),
            },
            adapter=self.name,
            evidence=[str(row.get("view_id") or "") for row in report.get("views") or []])


class CalibratedDepthAdapter(Adapter):
    """Explicit depth bands only for orthographic, calibrated inputs."""

    name = "calibrated_depth"
    task = "depth"
    description = ("Apparent-size depth proxies from orthographic features; "
                   "not learned or measured depth.")

    NO_DEPTH = "No depth was inferred; this adapter does not learn depth from images."

    def available(self) -> bool:
        return True

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("depth payload must be an object")
        features = _features(payload)
        scale = _scale(payload.get("scale_mm_per_px"))
        projection = str(payload.get("view_projection") or "").strip().lower()
        eligible = scale is not None and projection == "orthographic"
        if not eligible:
            reasons = []
            if scale is None:
                reasons.append("no valid orthographic scale was supplied")
            if projection != "orthographic":
                reasons.append(f"view projection is {projection or 'unknown'!r}, "
                               "not 'orthographic'")
            return normalise_result(
                "depth", {
                    "findings": [],
                    "depth_bands": [],
                    "depth_inferred": False,
                    "scale_mm_per_px": scale,
                    "view_projection": projection or "unknown",
                    "accuracy_status": "unknown",
                    "confidence": 0.0,
                    "reason": "; ".join(reasons),
                    "model_type": "apparent_size_proxy",
                    "limitations": _limitations(
                        self.NO_DEPTH,
                        "Depth bands require an orthographic projection and a valid scale.",
                        "No depth value was fabricated for ineligible input.",
                    ),
                },
                adapter=self.name, evidence=payload.get("reference_ids"))

        spans = []
        for feature in features:
            geometry = _geometry(feature)
            bounds = geometry["bounds_px"]
            span = None
            if bounds:
                span = math.hypot(bounds[2] - bounds[0], bounds[3] - bounds[1])
            spans.append((feature, geometry, span))
        ordered = sorted(spans, key=lambda item: (-(item[2] or 0.0),
                                                  str(item[1]["feature_id"])))
        bands = []
        for index, (_, geometry, span) in enumerate(ordered):
            band = "near_proxy" if index < len(ordered) / 3 else (
                "far_proxy" if index >= 2 * len(ordered) / 3 else "mid_proxy")
            bands.append({
                "id": f"depth_{index + 1:03d}",
                "feature_id": geometry["feature_id"],
                "band": band,
                "apparent_span_px": _round(span),
                "apparent_span_mm": _round(span * scale) if span is not None else None,
                "basis": "relative apparent feature extent under an orthographic view",
                "accuracy_status": "inferred",
                "confidence": 0.35,
            })
        return normalise_result(
            "depth", {
                "findings": bands,
                "depth_bands": bands,
                "depth_inferred": True,
                "scale_mm_per_px": scale,
                "view_projection": projection,
                "accuracy_status": "inferred" if bands else "unknown",
                "confidence": 0.35 if bands else 0.0,
                "model_type": "apparent_size_proxy",
                "limitations": _limitations(
                    self.NO_DEPTH,
                    "Bands are relative apparent-size proxies, not measured z distances.",
                    "Surface tilt, occlusion and feature choice can reverse the ordering.",
                ),
            },
            adapter=self.name, evidence=payload.get("reference_ids"))


# ---------------------------------------------------------------------------
# Catalogue, estimation, motion and parameters
# ---------------------------------------------------------------------------
class CatalogueRecognitionAdapter(Adapter):
    """Answer only from an explicit model catalogue, never from appearance."""

    name = "catalogue_recognition"
    task = "recognition"
    description = ("Optional watch_research.resolve_model lookup; fails closed "
                   "when no catalogue is installed.")

    def available(self) -> bool:
        try:
            return find_spec("watchcad.watch_research") is not None
        except (ImportError, ValueError):
            return False

    def capabilities(self) -> dict:
        result = super().capabilities()
        result["requires_module"] = "watchcad.watch_research"
        result["network_by_default"] = False
        return result

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("recognition payload must be an object")
        queries = payload.get("queries")
        if queries is None:
            query = payload.get("query")
            queries = [query] if query not in (None, "") else []
        if not isinstance(queries, (list, tuple)):
            raise IntelligenceError("queries must be a list or a string")
        dimensions = payload.get("dimensions") or {}
        if not isinstance(dimensions, dict):
            raise IntelligenceError("dimensions must be an object")
        images = payload.get("images") or []
        if isinstance(images, str):
            images = [images]
        if not isinstance(images, (list, tuple)):
            raise IntelligenceError("images must be a list or a string")
        try:
            from .. import watch_research  # type: ignore  # optional, not a dependency
        except ImportError as exc:
            raise IntelligenceError("model catalogue unavailable") from exc
        resolver = getattr(watch_research, "resolve_model", None)
        if not callable(resolver):
            raise IntelligenceError("model catalogue unavailable")
        candidates: list[dict] = []
        seen: set[str] = set()
        for query in queries:
            text = str(query or "").strip()
            if not text:
                continue
            try:
                raw = resolver(text, images=list(images) or None)
            except Exception as exc:
                raise IntelligenceError(
                    f"model catalogue unavailable: {exc}") from exc
            if isinstance(raw, dict):
                found = raw.get("candidates") or []
            elif isinstance(raw, list):
                found = raw
            else:
                raise IntelligenceError(
                    "model catalogue unavailable: invalid response")
            if not isinstance(found, (list, tuple)):
                raise IntelligenceError(
                    "model catalogue unavailable: invalid candidates")
            for item in found:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("model_id") or item.get("reference")
                          or item.get("name") or item.get("label") or "")
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                candidates.append(item)
        rows = []
        for index, item in enumerate(candidates):
            score = _finite(item.get("score", item.get("confidence")))
            rows.append({
                "id": f"cand_{index + 1:03d}",
                "label": str(item.get("label") or item.get("name")
                             or "catalogue candidate"),
                "model_id": str(item.get("model_id") or ""),
                "brand": str(item.get("brand") or ""),
                "reference": str(item.get("reference") or ""),
                "matched_terms": [str(value)
                                  for value in item.get("matched_terms") or []][:12],
                "source": str(item.get("source") or "model_catalogue"),
                "confidence": round(min(0.6, max(0.0, score or 0.0)), 4),
                "accuracy_status": "inferred",
                "identification_claim": False,
            })
        return normalise_result(
            "recognition", {
                "findings": rows,
                "candidates": rows,
                "candidate_count": len(rows),
                "queries": [str(item) for item in queries],
                "dimensions": dimensions,
                "images_used": [str(item) for item in images][:12],
                "accuracy_status": "inferred" if rows else "unknown",
                "confidence": 0.6 if rows else 0.0,
                "model_type": "catalogue_lookup",
                "limitations": _limitations(
                    "Candidates are catalogue suggestions, not an identification.",
                    "Images are evidence handles only and never name a watch by "
                    "appearance.",
                ),
            },
            adapter=self.name, evidence=payload.get("reference_ids"))


class GeometricEstimationAdapter(Adapter):
    """Estimate diameters, axes and centres from fitted circle/ellipse features."""

    name = "geometric_estimation"
    task = "estimation"
    description = ("Calibrated geometry estimates; dimensions are unknown "
                   "without a valid scale.")

    def available(self) -> bool:
        return True

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("estimation payload must be an object")
        features = _features(payload)
        scale = _scale(payload.get("scale_mm_per_px"))
        targets = payload.get("targets") or []
        if not isinstance(targets, (list, tuple)):
            raise IntelligenceError("targets must be a list")
        target_keys = {str(item).strip().lower() for item in targets}
        estimates = []
        for index, feature in enumerate(features):
            geometry = _geometry(feature)
            if geometry["type"] not in ("circle", "ellipse"):
                continue
            key = geometry["feature_id"].lower()
            if target_keys and not (key in target_keys
                                    or geometry["type"] in target_keys
                                    or bool(target_keys & {"diameter", "diameter_mm",
                                                           "axis", "centre", "center"})):
                continue
            radius, major, minor = (geometry["radius_px"], geometry["major_radius_px"],
                                    geometry["minor_radius_px"])
            if geometry["type"] == "circle":
                diameter_px = 2.0 * radius if radius is not None else None
            elif major is not None and minor is not None:
                diameter_px = 2.0 * math.sqrt(max(0.0, major * minor))
            else:
                diameter_px = None
            centre = geometry["centre_px"]
            centre_mm = [round(centre[0] * scale, 4), round(centre[1] * scale, 4)] \
                if centre and scale is not None else None
            estimates.append({
                "id": f"est_{index + 1:03d}",
                "feature_id": geometry["feature_id"],
                "geometry_type": geometry["type"],
                "diameter_mm": _round(diameter_px * scale)
                if diameter_px is not None and scale is not None else None,
                "major_axis_mm": _round(2.0 * major * scale)
                if major is not None and scale is not None else None,
                "minor_axis_mm": _round(2.0 * minor * scale)
                if minor is not None and scale is not None else None,
                "centre_px": centre,
                "centre_mm": centre_mm,
                "accuracy_status": "estimated" if scale is not None else "unknown",
                "confidence": 0.55 if scale is not None else 0.0,
                "reason": None if scale is not None
                          else "no valid orthographic scale supplied",
                "note": "centre_mm is image-origin pixel coordinates times scale, "
                        "not a part datum position",
            })
        status = "estimated" if scale is not None and estimates else "unknown"
        return normalise_result(
            "estimation", {
                "findings": estimates,
                "estimates": estimates,
                "estimate_count": len(estimates),
                "scale_mm_per_px": scale,
                "accuracy_status": status,
                "confidence": 0.55 if status == "estimated" else 0.0,
                "model_type": "calibrated_geometry",
                "limitations": _limitations(
                    "Only circle and ellipse fits provide diameter or axis estimates.",
                    "Dimensions are unknown when no valid scale is supplied.",
                    "Pixel-fit residuals and projection errors remain unmodelled.",
                ),
            },
            adapter=self.name, evidence=payload.get("reference_ids"))


class PeriodicMotionAdapter(Adapter):
    """Period and rpm from circular angle unwrapping, fail-closed on NaN."""

    name = "periodic_motion"
    task = "video"
    description = ("Periodic motion from supplied angle samples; "
                   "not a learned video model.")

    def available(self) -> bool:
        return True

    @staticmethod
    def _samples(payload: dict) -> list[dict]:
        raw = payload.get("samples") if isinstance(payload, dict) else None
        if raw in (None, ""):
            return []
        if not isinstance(raw, (list, tuple)):
            raise IntelligenceError("samples must be a list")
        samples = []
        for item in raw:
            if not isinstance(item, dict):
                raise IntelligenceError("each motion sample must be an object")
            t = _finite(item.get("t"))
            angle = _finite(item.get("angle_deg"))
            if t is None or angle is None:
                raise IntelligenceError("non-finite or missing motion sample data")
            samples.append({
                "t": t,
                "angle_deg": angle,
                "component": str(item.get("component") or "default"),
            })
        return samples

    @staticmethod
    def _period(samples: list[dict]) -> tuple[float | None, str]:
        ordered = sorted(samples, key=lambda item: (item["t"], item["angle_deg"]))
        unwrapped = []
        previous = None
        for item in ordered:
            if previous is None:
                unwrapped.append(item["angle_deg"])
            else:
                delta = ((item["angle_deg"] - previous + 180.0) % _DEG) - 180.0
                unwrapped.append(unwrapped[-1] + delta)
            previous = item["angle_deg"]
        candidates: list[float] = []
        maxima: list[float] = []
        minima: list[float] = []
        crossings: list[float] = []
        for index in range(1, len(ordered) - 1):
            before = unwrapped[index] - unwrapped[index - 1]
            after = unwrapped[index + 1] - unwrapped[index]
            if before > 0 and after < 0:
                maxima.append(ordered[index]["t"])
            elif before < 0 and after > 0:
                minima.append(ordered[index]["t"])
        for group in (maxima, minima):
            candidates.extend(b - a for a, b in zip(group, group[1:])
                              if math.isfinite(b - a) and b > a)
        for index in range(1, len(ordered)):
            first = ((unwrapped[index - 1] + 180.0) % _DEG) - 180.0
            second = ((unwrapped[index] + 180.0) % _DEG) - 180.0
            if first < 0.0 <= second and unwrapped[index] > unwrapped[index - 1]:
                fraction = (-first) / (second - first) if second != first else 0.0
                crossings.append(ordered[index - 1]["t"]
                                 + fraction * (ordered[index]["t"] - ordered[index - 1]["t"]))
        candidates.extend(b - a for a, b in zip(crossings, crossings[1:])
                          if math.isfinite(b - a) and b > a)
        period = _median([value for value in candidates if value > 1e-9])
        method = "peak, trough or positive zero-crossing spacing after unwrapping"
        if period is None:
            count = len(ordered)
            mean_t = sum(item["t"] for item in ordered) / count
            mean_a = sum(unwrapped) / count
            denominator = sum((item["t"] - mean_t) ** 2 for item in ordered)
            if denominator > 1e-12:
                slope = sum((item["t"] - mean_t) * (angle - mean_a)
                            for item, angle in zip(ordered, unwrapped)) / denominator
                if math.isfinite(slope) and abs(slope) > 1e-6:
                    period = _DEG / abs(slope)
                    method = "circular unwrapping with linear angular-rate fit"
        return (round(period, 4) if period is not None and math.isfinite(period)
                and period > 0 else None, method)

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("video payload must be an object")
        samples = self._samples(payload)
        grouped: dict[str, list[dict]] = {}
        for sample in samples:
            grouped.setdefault(sample["component"], []).append(sample)
        motion = []
        for component in sorted(grouped):
            group = grouped[component]
            distinct_t = len({item["t"] for item in group})
            period, method = (None, "too few distinct samples to infer a period") \
                if distinct_t < 3 else self._period(group)
            observed = period is not None
            motion.append({
                "id": f"motion_{len(motion) + 1:03d}",
                "component": component,
                "sample_count": len(group),
                "period_seconds": period,
                "rpm": round(60.0 / period, 4) if observed else None,
                "accuracy_status": "observed" if observed else "unknown",
                "confidence": 0.65 if observed else 0.0,
                "method": method,
                "reason": None if observed else (
                    "samples were supplied but no stable period was observed"),
            })
        status = "observed" if any(item["accuracy_status"] == "observed"
                                   for item in motion) else "unknown"
        return normalise_result(
            "video", {
                "findings": motion,
                "motion": motion,
                "component_count": len(motion),
                "accuracy_status": status,
                "confidence": max([item["confidence"] for item in motion], default=0.0),
                "model_type": "periodic_statistical",
                "limitations": _limitations(
                    "No samples means no motion claim is made.",
                    "Aliasing can hide a period when sampling is too sparse.",
                    "Motion is inferred from supplied angles, not learned from video.",
                ),
            },
            adapter=self.name, evidence=payload.get("reference_ids"))


class StatisticalParameterAdapter(Adapter):
    """Deterministic combination of supplied measurements and research values."""

    name = "statistical_parameter"
    task = "parameter"
    description = ("Deterministic statistical fallback over supplied values; "
                   "learned=False and no spec mutation.")

    def available(self) -> bool:
        return True

    @staticmethod
    def _items(collection: Any, kind: str) -> list[dict]:
        if collection in (None, ""):
            return []
        if isinstance(collection, dict):
            if any(key in collection for key in ("target", "value", "value_mm")):
                values = [collection]
            else:
                values = []
                for key, item in collection.items():
                    row = dict(item) if isinstance(item, dict) else {"value": item}
                    row.setdefault("target", key)
                    values.append(row)
        elif isinstance(collection, (list, tuple)):
            values = collection
        else:
            raise IntelligenceError(f"{kind} values must be an object or a list")
        rows = []
        for item in values:
            if not isinstance(item, dict):
                raise IntelligenceError(f"each {kind} value must be an object")
            target = str(item.get("target") or item.get("parameter")
                         or item.get("name") or "").strip()
            number = _finite(item.get("value_mm", item.get("value")))
            if not target or number is None:
                raise IntelligenceError(
                    f"{kind} entries need a target and a finite value")
            status = str(item.get("status") or (
                "observed" if kind == "measurement" else "inferred")).strip().lower()
            if status not in ACCURACY_STATUSES:
                status = "unknown"
            rows.append({
                "target": target,
                "value": number,
                "status": status,
                "source": str(item.get("source") or item.get("reference_id") or kind),
                "id": str(item.get("id") or ""),
                "kind": kind,
            })
        return rows

    def run(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise IntelligenceError("parameter payload must be an object")
        rows = (self._items(payload.get("measurements"), "measurement")
                + self._items(payload.get("research") or payload.get("research_values"),
                              "research"))
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            grouped.setdefault(row["target"], []).append(row)
        parameters = []
        for target in sorted(grouped):
            items = grouped[target]
            values = [item["value"] for item in items]
            statuses = {item["status"] for item in items}
            status = ("observed" if statuses & {"observed", "measured"}
                      else "estimated" if "estimated" in statuses
                      else "inferred" if "inferred" in statuses else "unknown")
            parameters.append({
                "id": f"par_{len(parameters) + 1:03d}",
                "target": target,
                "value": round(sum(values) / len(values), 6),
                "spread": round(max(values) - min(values), 6),
                "sample_count": len(values),
                "accuracy_status": status,
                "confidence": round(min(0.6, 0.35 + 0.05 * len(values)), 4),
                "provenance": [{
                    "id": item["id"],
                    "source": item["source"],
                    "kind": item["kind"],
                    "status": item["status"],
                    "value": item["value"],
                } for item in items],
            })
        return normalise_result(
            "parameter", {
                "findings": parameters,
                "parameters": parameters,
                "parameter_count": len(parameters),
                "accuracy_status": "inferred" if parameters else "unknown",
                "confidence": max([item["confidence"] for item in parameters], default=0.0),
                "model_type": "deterministic_statistical",
                "learned": False,
                "limitations": _limitations(
                    "Values are combined deterministically, not learned.",
                    "Provenance is always returned with each estimate.",
                    "No estimated parameter changes a canonical spec automatically.",
                ),
            },
            adapter=self.name, evidence=payload.get("reference_ids"))


# ---------------------------------------------------------------------------
# Fail-closed optional adapters
# ---------------------------------------------------------------------------
def _configured_endpoint(config: Any, keys: tuple[str, ...],
                         env_names: tuple[str, ...], settings_key: str) -> str:
    if isinstance(config, dict):
        for key in keys:
            if key in config:
                return str(config.get(key) or "").strip()
    elif config is not None and any(getattr(config, key, None) for key in keys):
        for key in keys:
            value = getattr(config, key, None)
            if value:
                return str(value).strip()
    for name in env_names:
        value = os.environ.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    try:
        from .. import settings as app_settings
        value = app_settings.load_settings().get(settings_key)
    except (ImportError, ValueError, OSError):
        value = ""
    return str(value or "").strip()


class OptionalHTTPAdapter(Adapter):
    """Optional HTTP adapter; never performs a network call on its own.

    Supply a transport callable ``request(payload, *, endpoint)`` explicitly.
    Without an endpoint or transport, :meth:`run` fails closed with
    ``'unavailable'``.
    """

    name = "optional_http"
    task = "detection"
    description = "Optional injectable HTTP transport; unavailable by default."
    network_by_default = False

    def __init__(self, config: Any = None, request: Any = None):
        self._config = config
        self._request = request

    def endpoint(self) -> str:
        return _configured_endpoint(
            self._config, ("endpoint", "url"),
            ("WATCHCAD_ML_HTTP_ENDPOINT", "WATCHCAD_ML_ENDPOINT"),
            "ml_http_endpoint")

    def available(self) -> bool:
        try:
            return bool(self.endpoint())
        except (TypeError, ValueError, OSError):
            return False

    def capabilities(self) -> dict:
        result = super().capabilities()
        result["requires_transport"] = True
        return result

    def run(self, payload: dict) -> dict:
        if not self.available():
            raise IntelligenceError(
                "unavailable: optional HTTP adapter has no configured endpoint")
        if not callable(self._request):
            raise IntelligenceError(
                "unavailable: no HTTP transport was supplied")
        if not isinstance(payload, dict):
            raise IntelligenceError("adapter payload must be an object")
        raw = self._request(payload, endpoint=self.endpoint())
        if not isinstance(raw, dict):
            raise IntelligenceError("optional HTTP transport returned a non-object result")
        return normalise_result(
            self.task, raw, adapter=self.name, evidence=payload.get("evidence"))


class OptionalLLMAdapter(Adapter):
    """Optional model adapter with an injected JSON completion callable.

    An explicit endpoint/LLM configuration and a callable are both required.
    No prompt is sent by default and no answer is fabricated when unavailable.
    """

    name = "optional_llm"
    task = "recognition"
    description = "Optional injectable LLM adapter; unavailable by default."
    learned = True
    network_by_default = False

    def __init__(self, config: Any = None, call: Any = None):
        self._config = config
        self._call = call

    def endpoint(self) -> str:
        return _configured_endpoint(
            self._config, ("url", "endpoint"), ("WATCHCAD_ML_LLM_URL",),
            "ml_llm_endpoint")

    def available(self) -> bool:
        try:
            return bool(self.endpoint())
        except (TypeError, ValueError, OSError):
            return False

    def capabilities(self) -> dict:
        result = super().capabilities()
        result["requires_transport"] = True
        result["confidence_cap"] = 0.6
        return result

    def run(self, payload: dict) -> dict:
        if not self.available():
            raise IntelligenceError(
                "unavailable: optional LLM adapter has no model configuration")
        if not callable(self._call):
            raise IntelligenceError(
                "unavailable: no LLM transport was supplied")
        if not isinstance(payload, dict):
            raise IntelligenceError("adapter payload must be an object")
        raw = self._call(payload, endpoint=self.endpoint())
        if not isinstance(raw, dict):
            raise IntelligenceError("optional LLM adapter returned a non-object result")
        item = dict(raw)
        confidence = _finite(item.get("confidence"))
        item["confidence"] = round(min(0.6, max(0.0, confidence or 0.0)), 4)
        item.setdefault("accuracy_status", "inferred")
        item["learned"] = True
        item["model_type"] = "optional_llm"
        return normalise_result(
            self.task, item, adapter=self.name, evidence=payload.get("evidence"))


def default_adapters() -> list[Adapter]:
    """The eight deterministic, local-only adapters registered by default."""
    return [
        DeterministicDetectionAdapter(),
        DeterministicSegmentationAdapter(),
        SimilarityAlignmentAdapter(),
        CalibratedDepthAdapter(),
        CatalogueRecognitionAdapter(),
        GeometricEstimationAdapter(),
        PeriodicMotionAdapter(),
        StatisticalParameterAdapter(),
    ]


def optional_adapters() -> list[Adapter]:
    """Optional adapters registered only when explicitly configured."""
    candidates = [OptionalHTTPAdapter(), OptionalLLMAdapter()]
    return [adapter for adapter in candidates if adapter.available()]
