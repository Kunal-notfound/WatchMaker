"""Deterministic image-to-build pipeline.

The pipeline turns one reference photograph into a *reviewable* WatchCAD
design.  It does four things, in order, and every one of them is a pure
function of the bytes supplied:

1. **Measure.**  :func:`analyse_source` reuses the appearance analyser for
   palette/case/dial/strap evidence and adds a silhouette extraction from the
   subject mask.
2. **Author.**  :func:`spec_from_image` writes a canonical :class:`Spec`: the
   measured silhouette becomes ``case.outline``, the palette becomes material
   and dial fields, and distinct high-contrast regions inside the dial become
   ``custom.parts`` relief records (figurines, applied emblems, subdials).
3. **Solve.**  The same solver, mesh builder and verifier used by every other
   design validate the result.
4. **Package.**  :func:`build_from_image` writes the normal production package
   (spec, meshes, drawings, STEP, checks).

Honesty rules baked into this module:

* No absolute dimension is invented from an uncalibrated photograph.  The
  caller supplies ``diameter_mm`` or the default 40 mm is tagged ``inferred``.
* A single photograph cannot prove a movement, gem count, brand or hidden
  complication.  Those fields are left at safe defaults and the limitations
  travel with the returned analysis.
* Logo/trade dress is never reproduced.  Detected regions become abstract
  low-relief parts, not trademarks.

The result is deliberately a *starting point for review*, not an
identification service and not a factory replica.
"""

from __future__ import annotations

import math
import os
import re
import urllib.request
from collections import deque
from typing import Any

from . import appearance, shapes
from .schema import Spec, new_spec

IMAGE_BUILD_SCHEMA_VERSION = 1
MAX_RELIEF_PARTS = 32
OUTLINE_POINTS = 96


class ImageBuildError(ValueError):
    """The supplied image cannot be turned into a buildable design."""


# ---------------------------------------------------------------------------
# Source ingestion
# ---------------------------------------------------------------------------
def load_source(source: Any) -> tuple[bytes, str]:
    """Return ``(bytes, label)`` for bytes, a path, a data URL or an URL."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        return bytes(source), "upload"
    text = str(source or "").strip()
    if not text:
        raise ImageBuildError("an image source is required")
    if text.startswith("data:"):
        import base64
        match = re.match(r"^data:([^;,]+)?(;base64)?,(.*)$", text, re.DOTALL)
        if not match:
            raise ImageBuildError("expected a base64 data URL")
        payload = match.group(3)
        try:
            blob = (base64.b64decode(payload, validate=False) if match.group(2)
                    else payload.encode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ImageBuildError(f"could not decode the data URL: {exc}") from exc
        return blob, "data-url"
    if re.match(r"^https?://", text, re.IGNORECASE):
        try:
            with urllib.request.urlopen(text, timeout=15) as response:
                blob = response.read(20 * 1024 * 1024)
        except Exception as exc:  # noqa: BLE001 - report a clean failure
            raise ImageBuildError(f"could not download the reference: {exc}") from exc
        return blob, text
    if os.path.exists(text):
        with open(text, "rb") as handle:
            return handle.read(), os.path.basename(text)
    raise ImageBuildError("source is not bytes, a path, a data URL or an URL")


# ---------------------------------------------------------------------------
# Silhouette
# ---------------------------------------------------------------------------
def _subject_arrays(blob: bytes, max_side: int = 384):
    image = appearance.load_raster(blob)
    rgb, _, width, height = appearance._arrays(image, max_side)
    np = appearance._numpy()
    if np is None:
        raise ImageBuildError("silhouette extraction needs NumPy and Pillow")
    array = rgb[:, :, :3]
    border = np.concatenate([
        array[:max(2, height // 12)].reshape(-1, 3),
        array[-max(2, height // 12):].reshape(-1, 3),
        array[:, :max(2, width // 12)].reshape(-1, 3),
        array[:, -max(2, width // 12):].reshape(-1, 3),
    ])
    background = np.median(border, axis=0)
    distance = np.sqrt(((array - background) ** 2).sum(axis=2))
    threshold = max(18.0, float(np.percentile(distance, 65)) * 0.45)
    mask = distance > threshold
    coverage = float(mask.mean())
    if coverage < 0.012 or coverage > 0.97:
        mask = np.ones((height, width), dtype=bool)
    return rgb, mask, width, height


def _head_box(analysis: dict, width: int, height: int) -> tuple[int, int, int, int]:
    subject = analysis.get("subject") or {}
    box = subject.get("head_bbox_px") or subject.get("bbox_px")
    if not box or len(box) != 4:
        delta = max(4, min(width, height) // 20)
        box = [delta, delta, width - delta, height - delta]
    x0, y0, x1, y1 = (int(round(float(value))) for value in box)
    x0, x1 = max(0, min(x0, width - 2)), max(2, min(x1, width))
    y0, y1 = max(0, min(y0, height - 2)), max(2, min(y1, height))
    return x0, y0, x1, y1


def extract_outline(blob: bytes, analysis: dict, *,
                    count: int = OUTLINE_POINTS) -> dict:
    """Extract a normalised planar silhouette from the subject mask.

    A radial sweep measures where the subject ends on every direction from the
    head centre.  A circular median plus a percentile cap removes the crown,
    pushers and stray strap fragments; the remaining contour is the case plan.
    """
    rgb, mask, width, height = _subject_arrays(blob)
    x0, y0, x1, y1 = _head_box(analysis, width, height)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    max_r = 0.5 * math.hypot(x1 - x0, y1 - y0)
    if max_r <= 2:
        raise ImageBuildError("the reference subject is too small to measure")

    radii: list[float] = []
    step = max(1, int(max_r / 160))
    for index in range(count):
        angle = 2.0 * math.pi * index / count
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        found = 0.0
        distance = max_r
        while distance > 1.0:
            px = int(round(cx + cos_a * distance))
            py = int(round(cy + sin_a * distance))
            if (x0 <= px < x1 and y0 <= py < y1
                    and bool(mask[py][px])):
                found = distance
                break
            distance -= step
        radii.append(found)

    positive = [value for value in radii if value > 0]
    if len(positive) < count * 0.5:
        raise ImageBuildError("the reference does not contain a separable case")
    ordered = sorted(positive)
    cap = ordered[min(len(ordered) - 1, int(len(ordered) * 0.80))] * 1.30
    radii = [min(value if value > 0 else cap * 0.85, cap) for value in radii]
    # Circular moving average over five samples, twice, removes spikes without
    # destroying the flats of a cushion or octagon.
    for _ in range(2):
        window = 2
        radii = [sum(radii[(index + offset) % count]
                     for offset in range(-window, window + 1)) / (2 * window + 1)
                 for index in range(count)]

    raw = [(radius * math.cos(2.0 * math.pi * index / count),
            radius * math.sin(2.0 * math.pi * index / count))
           for index, radius in enumerate(radii)]
    width_px = max(abs(x) for x, _ in raw) or 1.0
    points = [(x / width_px, y / width_px) for x, y in raw]
    metrics = shapes.shape_metrics(points)
    return {
        "shape": _classify_outline(metrics, analysis),
        "points": [[round(x, 8), round(y, 8)] for x, y in points],
        "metrics": metrics,
        "source": "measured-from-image",
        "confidence": round(min(0.72, 0.25 + (analysis.get("confidence") or 0.3)),
                            4),
        "note": ("measured planar silhouette from the subject mask; the crown "
                 "and strap are suppressed, and it is not a licensed mould drawing"),
    }


def _classify_outline(metrics: dict, analysis: dict) -> str:
    cv = float(metrics.get("radius_cv") or 0.0)
    aspect = float(metrics.get("aspect") or 1.0)
    if aspect > 1.22:
        return "landscape"
    if aspect < 0.82:
        return "portrait"
    if cv < 0.035:
        return "round"
    if cv < 0.075:
        return "cushion"
    if cv < 0.11:
        return "octagon"
    return "tonneau"


# ---------------------------------------------------------------------------
# Relief parts
# ---------------------------------------------------------------------------
def _hex(rgb, fallback: str = "#8f959c") -> str:
    try:
        return appearance.hex_color(rgb)
    except Exception:  # noqa: BLE001 - palette helpers are best-effort
        return fallback


def _component_parts(rgb, mask, analysis: dict, diameter_mm: float,
                     *, max_parts: int = MAX_RELIEF_PARTS) -> list[dict]:
    """Turn salient dial regions into authored low-relief parts.

    This is intentionally a *region* decomposition, not semantic recognition.
    A bright figurine, an applied emblem or a raised subdial ring becomes a
    coloured relief primitive.  It cannot name the object and never creates a
    logo; the reviewer is expected to adjust or delete parts they do not want.
    """
    np = appearance._numpy()
    if np is None:
        return []
    height, width = mask.shape
    x0, y0, x1, y1 = _head_box(analysis, width, height)
    head_w, head_h = max(1, x1 - x0), max(1, y1 - y0)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    radius_px = min(head_w, head_h) * 0.39

    # Downscale the head into a small grid for a fast flood fill.
    grid = 96
    ys = (y0 + (np.arange(grid) + 0.5) * head_h / grid).astype(int)
    xs = (x0 + (np.arange(grid) + 0.5) * head_w / grid).astype(int)
    sample_mask = mask[np.clip(ys, 0, height - 1)[:, None],
                       np.clip(xs, 0, width - 1)[None, :]]
    sample_rgb = rgb[np.clip(ys, 0, height - 1)[:, None],
                     np.clip(xs, 0, width - 1)[None, :]][:, :, :3].astype(float)

    gy, gx = np.ogrid[:grid, :grid]
    grid_cx = (cx - x0) / head_w * grid
    grid_cy = (cy - y0) / head_h * grid
    radius_grid = radius_px / head_w * grid
    inside = ((gx - grid_cx) ** 2 + (gy - grid_cy) ** 2) <= radius_grid ** 2

    pixels = sample_rgb[inside & sample_mask]
    if pixels.size == 0:
        return []
    background = np.median(pixels, axis=0)
    salience = np.sqrt(((sample_rgb - background) ** 2).sum(axis=2))
    measured = salience[inside & sample_mask]
    threshold = max(42.0, 0.55 * float(np.percentile(measured, 90)))
    salient = (salience > threshold) & inside & sample_mask

    seen = np.zeros_like(salient, dtype=bool)
    components: list[dict] = []
    options = ((1, 0), (-1, 0), (0, 1), (0, -1))
    try:
        case_rgb = appearance.rgb_color(str((analysis.get("case") or {}).get("hex")))
        dial_rgb = appearance.rgb_color(str((analysis.get("dial") or {}).get("hex")))
    except Exception:  # noqa: BLE001 - classification is best-effort
        case_rgb = dial_rgb = None
    for y in range(grid):
        for x in range(grid):
            if not salient[y][x] or seen[y][x]:
                continue
            queue = deque([(y, x)])
            seen[y][x] = True
            cells = []
            while queue:
                qy, qx = queue.popleft()
                cells.append((qy, qx))
                for dy, dx in options:
                    ny, nx = qy + dy, qx + dx
                    if (0 <= ny < grid and 0 <= nx < grid
                            and salient[ny][nx] and not seen[ny][nx]):
                        seen[ny][nx] = True
                        queue.append((ny, nx))
            if len(cells) < 8:
                continue
            ys_c = [cell[0] for cell in cells]
            xs_c = [cell[1] for cell in cells]
            bx0, bx1 = min(xs_c), max(xs_c)
            by0, by1 = min(ys_c), max(ys_c)
            colours = sample_rgb[[cell[0] for cell in cells],
                                [cell[1] for cell in cells]]
            mean = colours.mean(axis=0)
            # The rehaut/bezel ring is bright steel and connected all the way
            # round; it is case architecture, not a dial object.
            box_area = max(1, (bx1 - bx0 + 1) * (by1 - by0 + 1))
            if max(bx1 - bx0, by1 - by0) > grid * 0.62 and len(cells) / box_area < 0.38:
                continue
            if case_rgb is not None and appearance.color_distance(mean, case_rgb) < 55:
                continue
            if dial_rgb is not None and appearance.color_distance(mean, dial_rgb) < 30:
                continue
            components.append({
                "area": len(cells),
                "bbox": (bx0, by0, bx1 + 1, by1 + 1),
                "rgb": (float(mean[0]), float(mean[1]), float(mean[2])),
            })

    if not components:
        return []
    components.sort(key=lambda row: row["area"], reverse=True)
    components = components[:max(0, int(max_parts))]
    mm_per_px_x = (diameter_mm * 0.82) / max(1.0, head_w)
    mm_per_px_y = (diameter_mm * 0.82) / max(1.0, head_h)
    dial_radius_mm = diameter_mm * 0.41
    parts: list[dict] = []
    for index, row in enumerate(components, 1):
        bx0, by0, bx1, by1 = row["bbox"]
        width_mm = max(0.5, (bx1 - bx0) / grid * head_w * mm_per_px_x)
        length_mm = max(0.5, (by1 - by0) / grid * head_h * mm_per_px_y)
        if min(width_mm, length_mm) < 0.5 or max(width_mm, length_mm) > dial_radius_mm * 1.2:
            continue
        px_mm = ((x0 + (bx0 + bx1) / 2.0 * head_w / grid) - cx) * mm_per_px_x
        py_mm = ((y0 + (by0 + by1) / 2.0 * head_h / grid) - cy) * mm_per_px_y
        colour = _hex(row["rgb"], "#c9a24a")
        warm = (row["rgb"][0] > row["rgb"][2] * 1.12
                and row["rgb"][0] > 90)
        material = "gold" if warm else "steel"
        corner = max(0.05, min(width_mm, length_mm) * 0.22)
        parts.append({
            "id": f"image_part_{index:02d}",
            "label": f"Detected detail {index}",
            "primitive": "rounded_slab",
            "role": "custom",
            "material": material,
            "color": colour,
            "finish": "polished" if warm else "brushed",
            "texture": "none",
            "position_mm": [round(px_mm, 3), round(-py_mm, 3), 0.0],
            "rotation_deg": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "parameters": {
                "width_mm": round(width_mm, 3),
                "length_mm": round(length_mm, 3),
                "height_mm": 0.18 if row["area"] < 60 else 0.3,
                "corner_radius_mm": round(corner, 3),
            },
            "z_anchor": "z_dial_top",
            "z_offset_mm": round(0.06 + 0.04 * (index % 3), 3),
            "provenance_tag": "visual_only",
            "note": ("colour/salience region measured on the reference dial; "
                     "abstract low-relief detail, not a logo or an identified object"),
            "schema_version": 1,
        })
    return parts


# ---------------------------------------------------------------------------
# Spec authoring
# ---------------------------------------------------------------------------
_STANDARD_LUGS = (16, 18, 19, 20, 21, 22, 24)


def _standard_lug_width(value: float) -> int:
    return min(_STANDARD_LUGS, key=lambda size: abs(size - float(value)))


def spec_from_image(source: Any, name: str | None = None, *,
                    diameter_mm: float = 40.0,
                    max_parts: int = MAX_RELIEF_PARTS,
                    spec: Spec | None = None) -> Spec:
    """Build a solved-ready :class:`Spec` from one reference image."""
    blob, label = load_source(source)
    try:
        analysis = appearance.analyse_raster(blob)
    except Exception as exc:  # noqa: BLE001 - normalise the public error
        raise ImageBuildError(str(exc)) from exc
    try:
        outline = extract_outline(blob, analysis)
    except ImageBuildError:
        outline = None

    target = spec or new_spec(name or "Image reconstruction")
    if name:
        target.set("meta.name", name, tag="user")

    source_note = f"measured from reference image: {label}"
    diameter = max(20.0, min(60.0, float(diameter_mm or 40.0)))
    target.set("case.diameter_mm", round(diameter, 2), tag="inferred",
               note=source_note + "; no absolute scale calibration in the image")
    target.set("case.lug_to_lug_mm", round(diameter * 1.16, 2), tag="inferred",
               note="case-plus-lugs envelope inferred from the head silhouette")
    target.set("case.lug_width_mm", _standard_lug_width(diameter * 0.48),
               tag="inferred",
               note="standard lug size nearest the head silhouette")
    target.set("dial.diameter_mm", round(diameter * 0.82, 2), tag="inferred",
               note="dial opening inferred from the case-to-dial ratio of the head")
    target.set("case.thickness_mm", round(diameter * 0.27, 2), tag="inferred",
               note="thickness cannot be measured from a single front view")

    case = analysis.get("case") or {}
    if case.get("material") and case["material"] != "unspecified":
        target.set("case.material", case["material"], tag="visual_only",
                   source=label, note=source_note)
    dial = analysis.get("dial") or {}
    dial_hex = str(dial.get("hex") or "")
    if re.match(r"^#[0-9a-f]{6}$", dial_hex):
        target.set("dial.color", dial_hex, tag="visual_only", source=label,
                   note=source_note)
    strap = analysis.get("strap") or {}
    if strap.get("present") and strap.get("kind") in (
            "leather", "rubber", "steel bracelet"):
        target.set("strap.material", strap["kind"], tag="visual_only",
                   source=label, note=source_note)
        strap_hex = str(strap.get("hex") or "")
        if re.match(r"^#[0-9a-f]{6}$", strap_hex):
            target.set("strap.color", strap_hex, tag="visual_only",
                       source=label, note=source_note)

    if outline:
        target.set("case.outline", {
            "shape": outline["shape"],
            "points": outline["points"],
        }, tag="visual_only", source=label, note=outline["note"])
        target.set("case.profile", "round", tag="inferred",
                   note="the authored outline owns the plan shape; the revolved "
                        "profile only supplies the side wall")
        if outline["shape"] in ("cushion", "octagon", "tonneau"):
            target.set("case.crystal_type", "domed", tag="visual_only",
                       source=label,
                       note="a non-circular case usually carries a curved/box "
                            "crystal; verify against a side view")

    rgb_array, subject_mask, _, _ = _subject_arrays(blob)
    parts = _component_parts(rgb_array, subject_mask, analysis,
                             diameter, max_parts=max_parts)
    existing = dict(target.get("custom.parts") or {})
    for part in parts:
        existing[part["id"]] = part
    if existing:
        target.set("custom.parts", existing, tag="visual_only", source=label,
                   note=("authored by the image pipeline from measured colour "
                         "regions; review or delete any part that is not real"))

    target.set("meta.notes", _image_notes(analysis, label, outline, parts),
               tag="inferred", source=label)
    return target


def _image_notes(analysis: dict, label: str, outline: dict | None,
                 parts: list[dict]) -> str:
    observations = analysis.get("observations") or []
    return (
        f"Image-built study from {label}. "
        f"Measured observations: {', '.join(observations) if observations else 'none'}. "
        f"Silhouette: {outline['shape'] if outline else 'not separable'}; "
        f"{len(parts)} relief part(s) authored from salient dial regions. "
        "Dimensions are inferred from a default case width because a single "
        "photograph has no scale bar. Relief parts are abstract low-relief "
        "regions, not identified figurines or logos. No manufacturer mark, "
        "movement identity, gem count or material certificate is claimed."
    )


def analyse_source(source: Any, *, diameter_mm: float = 40.0,
                   max_parts: int = MAX_RELIEF_PARTS) -> dict:
    """Return the complete, reviewable package description for an image."""
    blob, label = load_source(source)
    spec = spec_from_image(blob, label.rsplit(".", 1)[0] or "Image reconstruction",
                           diameter_mm=diameter_mm, max_parts=max_parts)
    analysis = appearance.analyse_raster(blob)
    try:
        outline = extract_outline(blob, analysis)
    except ImageBuildError:
        outline = None
    return {
        "schema_version": IMAGE_BUILD_SCHEMA_VERSION,
        "method": "deterministic-image-build",
        "source": label,
        "analysis": analysis,
        "outline": outline,
        "parts": list((spec.get("custom.parts") or {}).values()),
        "spec": spec.to_json(),
        "requires_review": True,
        "can_mutate_spec": False,
        "limitations": [
            "A single view cannot measure case thickness, lug curvature or a movement.",
            "Absolute scale is inferred unless the caller supplies a measured diameter.",
            "Salient regions are abstract relief parts, not identified figurines or logos.",
            "Trade dress and manufacturer marks are never reproduced.",
        ],
    }


def build_from_image(source: Any, out_dir: str, *,
                     name: str | None = None, diameter_mm: float = 40.0,
                     max_parts: int = MAX_RELIEF_PARTS,
                     quality: str = "high", force: bool = False) -> dict:
    """Solve, verify and write the production package for an image."""
    from .build import build
    from .parts import build_scene
    from .solver import solve
    from .verify import verify

    spec = spec_from_image(source, name, diameter_mm=diameter_mm,
                           max_parts=max_parts)
    solved, report = solve(spec)
    scene = build_scene(solved, quality)
    checks = verify(solved, scene)
    result = build(solved, out_dir=out_dir, force=force, scene=scene,
                   checks=checks)
    failures = [row["id"] for row in checks if row.get("verdict") == "fail"]
    return {
        "root": result.root,
        "files": list(result.files),
        "reused": result.reused,
        "spec": solved,
        "report": report,
        "scene": scene,
        "checks": checks,
        "failures": failures,
    }
