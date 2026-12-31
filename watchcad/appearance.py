"""Reference appearance extraction for external-fidelity replication.

The CAD kernel is good at *envelopes*; it cannot know what a watch looks like
from a drawing alone.  This module closes that gap with a deterministic raster
pass that extracts the things a reference photo actually proves: the subject
silhouette, the palette, the case metal family, the dial colour and the strap
family.  Those observations become reviewable proposals -- never canonical
values -- and a human has to approve them before they reach the spec.

Two rules keep the output honest:

* no absolute dimension is inferred without a scale calibration, and
* a single photograph can only support a capped confidence.

The optional vision-model pass in :func:`propose_with_llm` adds observations
that are hard to measure from pixels (for example "open-worked dial").  It is
fenced the same way: allow-listed paths only, capped confidence, explicit
review, and a visible error if no vision provider is configured.

Pillow and NumPy are optional (`watchcad[vision]`).  The deterministic core of
WatchCAD never imports them.
"""

from __future__ import annotations

import colorsys
import io
import json
import math
import re
from typing import Any, Iterable

APPEARANCE_SCHEMA_VERSION = 1

# Only these canonical paths may be written by an appearance proposal.  Keep
# the list narrow: appearance evidence must never silently author dimensions,
# movement data or provenance.
APPEARANCE_PATHS = (
    "case.material",
    "case.finish",
    "case.bezel",
    "dial.color",
    "dial.finish",
    "dial.index_style",
    "dial.index_material",
    "hands.material",
    "strap.material",
    "strap.color",
)

# Single-view evidence cannot support a stronger claim than this.  The vision
# report module uses the same rule for feature proposals.
MAX_SINGLE_VIEW_CONFIDENCE = 0.85
MAX_LLM_CONFIDENCE = 0.80

_CASE_METALS = {
    "white": "316L stainless steel",
    "titanium": "titanium",
    "rose": "18k rose gold",
    "yellow": "18k yellow gold",
    "bronze": "bronze",
    "dark": "ceramic",
}

_STRAPS = ("none", "leather", "rubber", "steel bracelet", "nato")


class AppearanceError(ValueError):
    """Raised when a reference cannot be analysed safely."""


# ---------------------------------------------------------------------------
# Optional imaging dependencies
# ---------------------------------------------------------------------------
def _pil():
    try:
        from PIL import Image, ImageOps  # noqa: PLC0415 - optional dependency
    except Exception as exc:  # pragma: no cover - exercised only without Pillow
        raise AppearanceError(
            "reference appearance analysis needs the optional vision extras; "
            "install them with `pip install watchcad[vision]`") from exc
    return Image, ImageOps


def _numpy():
    try:
        import numpy as np  # noqa: PLC0415 - optional dependency
    except Exception:  # pragma: no cover - the list fallback is exercised in tests
        return None
    return np


def vision_available() -> bool:
    try:
        _pil()
        return True
    except AppearanceError:
        return False


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
def hex_color(rgb: Iterable[float]) -> str:
    values = []
    for channel in rgb:
        try:
            number = float(channel)
        except (TypeError, ValueError):
            number = 0.0
        values.append(int(max(0, min(255, round(number)))))
    return "#{:02x}{:02x}{:02x}".format(*values[:3])


def rgb_color(text: str) -> tuple[int, int, int]:
    value = str(text or "").strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6 or re.search(r"[^0-9a-fA-F]", value):
        raise AppearanceError(f"{text!r} is not a colour")
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))


def rgb_to_hsv(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(*(channel / 255.0 for channel in rgb))


def color_distance(a: Iterable[float], b: Iterable[float]) -> float:
    """A cheap perceptual distance (redmean) in 0..~765."""
    ar, ag, ab = [float(value) for value in a][:3]
    br, bg, bb = [float(value) for value in b][:3]
    rm = (ar + br) / 2.0
    dr, dg, db = ar - br, ag - bg, ab - bb
    return math.sqrt(max(0.0, (2 + rm / 256.0) * dr * dr
                         + 4.0 * dg * dg
                         + (2 + (255 - rm) / 256.0) * db * db))


def _luma(rgb: Iterable[float]) -> float:
    r, g, b = [float(value) for value in rgb][:3]
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _clamp(value: Any, low: float = 0.0, high: float = 1.0) -> float:
    return round(max(low, min(high, _finite(value))), 4)


# ---------------------------------------------------------------------------
# Raster loading and region statistics
# ---------------------------------------------------------------------------
def load_raster(blob: bytes):
    """Decode bytes into an upright RGB Pillow image."""
    Image, ImageOps = _pil()
    if not blob:
        raise AppearanceError("the reference image is empty")
    try:
        image = Image.open(io.BytesIO(blob))
        image.load()
    except Exception as exc:
        raise AppearanceError(f"could not decode the reference image: {exc}") from exc
    try:
        image = ImageOps.exif_transpose(image)
    except Exception:
        pass
    if image.mode == "RGBA":
        canvas = Image.new("RGB", image.size, (255, 255, 255))
        canvas.paste(image, mask=image.getchannel("A"))
        image = canvas
    elif image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    if image.mode == "L":
        image = image.convert("RGB")
    return image


def _arrays(image, max_side: int):
    """Return (rgb, alpha, width, height) arrays or lists at a bounded size."""
    width, height = image.size
    scale = min(1.0, float(max_side) / max(1, max(width, height)))
    if scale < 1.0:
        image = image.resize((max(1, round(width * scale)),
                              max(1, round(height * scale))),
                             getattr(image, "Resampling", image).LANCZOS
                             if hasattr(image, "Resampling") else 1)
    width, height = image.size
    np = _numpy()
    if np is not None:
        rgb = np.asarray(image, dtype=float)
        return rgb, None, width, height
    return list(image.getdata()), None, width, height


def _palette(pixels, k: int = 8, *, seed: int = 7) -> list[dict]:
    """Deterministic median-cut palette from a list/array of RGB triples."""
    np = _numpy()
    if np is not None:
        array = np.asarray(pixels, dtype=float)
        if array.size == 0:
            return []
        if array.ndim == 1:
            array = array.reshape(-1, 3)
        if array.ndim == 2:
            array = array.reshape(-1, 3)
        if array.size == 0:
            return []
        # Deterministic binning beats a random k-means seed for repeatability.
        step = max(1, int(len(array) // 20000))
        sample = array[::step][:, :3].astype(int)
        bins: dict[tuple[int, int, int], int] = {}
        for r, g, b in sample:
            key = (int(r) >> 4, int(g) >> 4, int(b) >> 4)
            bins[key] = bins.get(key, 0) + 1
        ordered = sorted(bins.items(), key=lambda item: (-item[1], item[0]))
        total = sum(count for _, count in ordered) or 1
        out = []
        for key, count in ordered[:k]:
            # Use the bin centre, not the truncated bucket edge.
            rgb = ((key[0] << 4) + 8, (key[1] << 4) + 8, (key[2] << 4) + 8)
            out.append({"hex": hex_color(rgb), "ratio": round(count / total, 4),
                        "rgb": list(rgb)})
        return out
    # Pure-Python fallback: quantise each channel to 4 bits.
    bins: dict[tuple[int, int, int], int] = {}
    values = list(pixels)
    for r, g, b in values:
        key = (int(r) >> 4, int(g) >> 4, int(b) >> 4)
        bins[key] = bins.get(key, 0) + 1
    ordered = sorted(bins.items(), key=lambda item: (-item[1], item[0]))
    total = sum(count for _, count in ordered) or 1
    return [{"hex": hex_color(((key[0] << 4) + 8, (key[1] << 4) + 8,
                               (key[2] << 4) + 8)),
             "ratio": round(count / total, 4),
             "rgb": [(key[0] << 4) + 8, (key[1] << 4) + 8, (key[2] << 4) + 8]}
            for key, count in ordered[:k]]


def _mask_bbox(mask, width: int, height: int) -> tuple[int, int, int, int] | None:
    """Bounding box of a boolean mask, ignoring sparse border rows/columns."""
    rows = [sum(1 for value in row if value) for row in mask]
    cols = [0] * width
    for y, row in enumerate(mask):
        for x, value in enumerate(row):
            if value:
                cols[x] += 1
    min_row = max(2, int(0.008 * width))
    min_col = max(2, int(0.008 * height))
    ys = [index for index, count in enumerate(rows) if count >= min_row]
    xs = [index for index, count in enumerate(cols) if count >= min_col]
    if not xs or not ys:
        return None
    return xs[0], ys[0], xs[-1] + 1, ys[-1] + 1


def _region_pixels(rgb, mask, bbox, *, inner=None, outer=None,
                   center=None, radii=None):
    np = _numpy()
    x0, y0, x1, y1 = bbox
    cx, cy = center or ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    radius = radii or max(1.0, min(x1 - x0, y1 - y0) / 2.0)
    if np is not None:
        ys = np.arange(y0, y1)[:, None]
        xs = np.arange(x0, x1)[None, :]
        d = np.sqrt((xs - cx) ** 2 + (ys - cy) ** 2)
        inside = mask[y0:y1, x0:x1]
        if inner is not None:
            inside = inside & (d >= inner * radius)
        if outer is not None:
            inside = inside & (d < outer * radius)
        values = rgb[y0:y1, x0:x1][inside]
        return values
    values = []
    for y in range(y0, min(y1, len(rgb))):
        for x in range(x0, min(x1, len(rgb[y]))):
            if not mask[y][x]:
                continue
            d = math.hypot(x - cx, y - cy)
            if inner is not None and d < inner * radius:
                continue
            if outer is not None and d >= outer * radius:
                continue
            values.append(rgb[y][x])
    return values


def _region_palette(rgb, mask, bbox, k=4, **kwargs) -> list[dict]:
    values = _region_pixels(rgb, mask, bbox, **kwargs)
    if len(values) == 0:
        return []
    return _palette(values, k=k)


def _bright_ratio(values) -> float:
    if len(values) == 0:
        return 0.0
    np = _numpy()
    if np is not None:
        array = np.asarray(values, dtype=float)
        luma = (0.2126 * array[:, 0] + 0.7152 * array[:, 1]
                + 0.0722 * array[:, 2]) / 255.0
        return float((luma > 0.82).mean())
    return sum(1 for value in values if _luma(value) > 0.82) / len(values)


def _green_ratio(values) -> float:
    if len(values) == 0:
        return 0.0
    np = _numpy()
    if np is not None:
        array = np.asarray(values, dtype=float)[:, :3]
        maximum = array.max(axis=1)
        minimum = array.min(axis=1)
        green = array[:, 1]
        sat = (maximum - minimum) / np.maximum(maximum, 1.0)
        return float(((green >= maximum - 1.0) & (sat > 0.16) & (green > 45)).mean())
    greens = 0
    for value in values:
        hue, sat, val = rgb_to_hsv(tuple(int(v) for v in value[:3]))
        if 70 <= hue * 360 <= 175 and sat > 0.16:
            greens += 1
    return greens / len(values)


def _case_tone(hex_value: str) -> tuple[str, float]:
    """Classify a case colour into a metal family and a confidence."""
    rgb = rgb_color(hex_value)
    hue, sat, val = rgb_to_hsv(rgb)
    hue *= 360.0
    # A saturated green/blue/red case is a coating, gem setting or enamel, not
    # evidence of a bare metal.  Refuse to guess the alloy.
    if sat >= 0.34 and not (8 <= hue <= 52):
        return "colored", 0.35
    if val < 0.30:
        return "dark", 0.55
    if sat < 0.085:
        return ("titanium" if val < 0.72 else "white"), 0.55
    if 8 <= hue <= 48:
        if hue <= 24 and sat >= 0.16:
            return "rose", 0.62
        if sat < 0.24:
            return "rose", 0.45
        return ("bronze" if val < 0.55 else "yellow"), 0.58
    return "white", 0.30


def _dial_name(hex_value: str) -> str:
    rgb = rgb_color(hex_value)
    hue, sat, val = rgb_to_hsv(rgb)
    hue *= 360.0
    if sat < 0.10:
        if val < 0.18:
            return "black"
        if val > 0.86:
            return "white"
        return "silver"
    if 60 <= hue <= 175:
        return "green"
    if 175 <= hue <= 250:
        return "blue"
    if 10 <= hue < 45:
        return "brown" if val < 0.65 else "champagne"
    if 340 <= hue or hue < 10:
        return "red"
    return "black"


# ---------------------------------------------------------------------------
# Deterministic analysis
# ---------------------------------------------------------------------------
def analyse_raster(blob: bytes, *, max_side: int = 384) -> dict:
    """Extract deterministic appearance evidence from one reference image."""
    image = load_raster(blob)
    rgb, _, width, height = _arrays(image, max_side)
    np = _numpy()

    if np is not None:
        array = rgb[:, :, :3]
        # Background estimate from the image border.  A transparent PNG uses
        # its alpha mask instead, which the loader has already composited; the
        # border estimate then behaves sensibly for studio cut-outs on white.
        border = np.concatenate([
            array[:max(2, height // 12)].reshape(-1, 3),
            array[-max(2, height // 12):].reshape(-1, 3),
            array[:, :max(2, width // 12)].reshape(-1, 3),
            array[:, -max(2, width // 12):].reshape(-1, 3),
        ])
        background = np.median(border, axis=0)
        distance = np.sqrt(((array - background) ** 2).sum(axis=2))
        threshold = max(18.0, float(np.percentile(distance, 65)) * 0.45)
        mask_array = distance > threshold
        coverage = float(mask_array.mean())
        if coverage > 0.92 or coverage < 0.012:
            mask_array = np.ones((height, width), dtype=bool)
            coverage = 1.0
            background_present = False
        else:
            background_present = True
        mask = mask_array.tolist()
        mask_for_regions = mask_array
        bbox = _mask_bbox(mask, width, height)
    else:
        values = list(rgb)
        # Fallback border sample without NumPy.
        sample = []
        step = max(1, width // 24)
        for y in list(range(0, max(1, height // 12))) + list(
                range(max(0, height - max(1, height // 12)), height)):
            for x in range(0, width, step):
                sample.append(values[y * width + x])
        background = tuple(sum(channel) / len(sample) for channel in zip(*sample))
        dist = [math.sqrt(sum((pixel[i] - background[i]) ** 2 for i in range(3)))
                for pixel in values]
        ordered = sorted(dist)
        threshold = max(18.0, ordered[int(len(ordered) * 0.65)] * 0.45)
        mask = [[dist[y * width + x] > threshold for x in range(width)]
                for y in range(height)]
        coverage = sum(sum(row) for row in mask) / max(1, width * height)
        if coverage > 0.92 or coverage < 0.012:
            mask = [[True] * width for _ in range(height)]
            coverage = 1.0
            background_present = False
        else:
            background_present = True
        mask_for_regions = mask
        bbox = _mask_bbox(mask, width, height)

    if bbox is None:
        raise AppearanceError("the reference has no separable watch subject")
    x0, y0, x1, y1 = bbox
    box_w, box_h = max(1, x1 - x0), max(1, y1 - y0)
    overall_aspect = box_w / box_h

    # A watch on a strap is taller than the case.  Split off the head and
    # measure the strap strips separately; the head is the square-ish region.
    strap_present = bool(box_h > box_w * 1.22)
    if strap_present:
        head_h = min(box_h, int(round(box_w * 1.12)))
        head_y0 = y0 + (box_h - head_h) // 2
        head_box = (x0, head_y0, x1, head_y0 + head_h)
    else:
        head_box = bbox
    hx0, hy0, hx1, hy1 = head_box
    head_w, head_h = max(1, hx1 - hx0), max(1, hy1 - hy0)
    aspect = head_w / head_h
    radius = max(1.0, min(head_w, head_h) / 2.0)

    # Subject coverage inside the head gives a shape signal.  A clean circular
    # case fills about 78% of its bounding square; a cushion or rectangular
    # case fills more, a complex open-worked piece less.
    head_mask = [[mask[y][x] if y < len(mask) and x < len(mask[y]) else False
                  for x in range(hx0, hx1)] for y in range(hy0, hy1)]
    head_area = sum(sum(1 for value in row if value) for row in head_mask)
    square_area = max(1, head_w * head_h)
    fill_ratio = head_area / square_area
    if 0.86 <= aspect <= 1.18 and fill_ratio > 0.55:
        shape = "round"
    elif 0.82 <= aspect <= 1.22:
        shape = "cushion"
    elif aspect > 1.22:
        shape = "landscape"
    else:
        shape = "portrait"

    head_values = _region_pixels(rgb, mask_for_regions, head_box, outer=0.55,
                                 center=((hx0 + hx1) / 2, (hy0 + hy1) / 2),
                                 radii=radius)
    if len(head_values) == 0:
        raise AppearanceError("the watch head has no measurable pixels")
    head_palette = _palette(head_values, k=7)

    case_values = _region_pixels(rgb, mask_for_regions, head_box,
                                 inner=0.82, outer=0.99,
                                 center=((hx0 + hx1) / 2, (hy0 + hy1) / 2),
                                 radii=radius)
    case_palette = _palette(case_values, k=4) if len(case_values) else []
    dial_palette = _region_palette(rgb, mask_for_regions, head_box, k=5,
                                   inner=0.22, outer=0.70,
                                   center=((hx0 + hx1) / 2, (hy0 + hy1) / 2),
                                   radii=radius)
    if not case_palette:
        case_palette = head_palette[:2]
    if not dial_palette:
        dial_palette = head_palette[:2]

    case_hex = case_palette[0]["hex"] if case_palette else "#8f959c"
    # The dial is usually the largest dark or saturated cluster; skip near-white
    # specular pixels when a darker cluster exists.
    dial_hex = dial_palette[0]["hex"] if dial_palette else "#20242b"
    for entry in dial_palette:
        if _luma(entry["rgb"]) < 0.72:
            dial_hex = entry["hex"]
            break

    case_family, case_confidence = _case_tone(case_hex)
    strap_values = []
    if strap_present:
        top = _region_pixels(rgb, mask_for_regions, bbox, outer=0.99,
                             center=(width / 2, y0 + box_h * 0.09),
                             radii=max(1.0, box_w * 0.45))
        bottom = _region_pixels(rgb, mask_for_regions, bbox, outer=0.99,
                                center=(width / 2, y1 - box_h * 0.09),
                                radii=max(1.0, box_w * 0.45))
        strap_values = list(top) + list(bottom)
    strap_palette = _palette(strap_values, k=3) if len(strap_values) else []
    strap_hex = strap_palette[0]["hex"] if strap_palette else "#20242b"

    green = _green_ratio(head_values)
    bright = _bright_ratio(head_values)
    case_rgb = rgb_color(case_hex)
    strap_rgb = rgb_color(strap_hex)
    bracelet = (strap_present
                and color_distance(case_rgb, strap_rgb) < 70
                and _bright_ratio(strap_values) > 0.20)
    if strap_present:
        if bracelet:
            strap_kind = "steel bracelet"
        elif _luma(strap_rgb) < 0.24 and rgb_to_hsv(strap_rgb)[1] < 0.28:
            strap_kind = "rubber"
        else:
            strap_kind = "leather"
    else:
        strap_kind = "none"

    # Confidence is evidence quality, not a probability.  Clean segmentation,
    # a compact subject and a coherent palette all raise it.
    confidence = 0.30
    if background_present:
        confidence += 0.18
    if 0.10 <= coverage <= 0.70:
        confidence += 0.10
    if 0.82 <= aspect <= 1.22:
        confidence += 0.08
    if len(head_palette) >= 3:
        confidence += 0.06
    confidence = _clamp(confidence, 0.15, MAX_SINGLE_VIEW_CONFIDENCE)

    observations = []
    if green >= 0.14:
        observations.append("a green-dominant surface palette")
    if bright >= 0.12:
        observations.append("bright specular highlights or white stones")
    if strap_present:
        observations.append(f"the subject continues into a {strap_kind.replace('_', ' ')}")
    if shape == "round":
        observations.append("a round case silhouette")
    elif shape == "cushion":
        observations.append("a cushion-style case silhouette")

    return {
        "schema_version": APPEARANCE_SCHEMA_VERSION,
        "method": "deterministic-raster",
        "size_px": [width, height],
        "subject": {
            "bbox_px": [x0, y0, x1, y1],
            "head_bbox_px": list(head_box),
            "coverage": round(coverage, 4),
            "fill_ratio": round(fill_ratio, 4),
            "aspect": round(aspect, 4),
            "overall_aspect": round(overall_aspect, 4),
            "shape": shape,
            "background_separated": background_present,
        },
        "palette": head_palette,
        "case": {
            "hex": case_hex,
            "palette": case_palette,
            "family": case_family,
            "material": _CASE_METALS.get(case_family, "unspecified"),
            "bright_fraction": round(_bright_ratio(case_values), 4),
            "confidence": round(case_confidence, 4),
        },
        "dial": {
            "hex": dial_hex,
            "name": _dial_name(dial_hex),
            "palette": dial_palette,
            "green_fraction": round(green, 4),
        },
        "strap": {
            "present": strap_present,
            "hex": strap_hex,
            "kind": strap_kind,
            "palette": strap_palette,
        },
        "observations": observations,
        "confidence": confidence,
        "accuracy_status": "measured",
        "limitations": [
            "No absolute dimension is inferred without a scale calibration.",
            "Metal colour is lighting-dependent; treat the material family as evidence, not a certificate.",
            "A single view cannot prove hidden complications, gem count or movement identity.",
        ],
    }


def analyse_data_url(data_url: str, *, max_side: int = 384) -> dict:
    match = re.match(r"^data:([^;,]+)?(;base64)?,(.*)$", str(data_url or ""),
                     re.DOTALL)
    if not match:
        raise AppearanceError("expected a base64 data URL")
    import base64
    payload = match.group(3)
    try:
        blob = (base64.b64decode(payload, validate=False) if match.group(2)
                else payload.encode("utf-8"))
    except Exception as exc:
        raise AppearanceError(f"could not decode the data URL: {exc}") from exc
    return analyse_raster(blob, max_side=max_side)


# ---------------------------------------------------------------------------
# Reviewable proposals
# ---------------------------------------------------------------------------
def _op(op_id: str, path: str, value: Any, *, confidence: float,
        evidence: str, adapter: str = "deterministic") -> dict:
    if path not in APPEARANCE_PATHS:
        raise AppearanceError(f"{path!r} is not an appearance field")
    return {
        "id": op_id,
        "path": path,
        "value": value,
        "confidence": _clamp(confidence, 0.0, MAX_SINGLE_VIEW_CONFIDENCE),
        "accuracy_status": "measured" if adapter == "deterministic" else "inferred",
        "adapter": adapter,
        "evidence": evidence,
        "requires_review": True,
        "can_mutate_spec": False,
    }


def propose_appearance(analysis: dict, spec: Any = None) -> dict:
    """Turn one analysis into allow-listed, reviewable spec patches."""
    if not isinstance(analysis, dict) or "case" not in analysis:
        raise AppearanceError("an appearance analysis is required")
    case = analysis.get("case") or {}
    dial = analysis.get("dial") or {}
    strap = analysis.get("strap") or {}
    confidence = _finite(analysis.get("confidence"), 0.3)
    patches: list[dict] = []

    material = str(case.get("material") or "unspecified")
    if material != "unspecified":
        patches.append(_op(
            "case_material", "case.material", material,
            confidence=min(confidence, _finite(case.get("confidence"), 0.3)),
            evidence=f"annulus palette {case.get('hex')} classified as {case.get('family')}"))
        finish = ("polished" if _finite(case.get("bright_fraction")) > 0.16
                  else "brushed")
        patches.append(_op(
            "case_finish", "case.finish", finish,
            confidence=min(0.55, confidence),
            evidence="specular highlight fraction over the case annulus"))

    dial_hex = str(dial.get("hex") or "")
    if re.match(r"^#[0-9a-f]{6}$", dial_hex):
        patches.append(_op(
            "dial_color", "dial.color", dial_hex,
            confidence=min(confidence, 0.72),
            evidence=f"dominant dial-region cluster ({dial.get('name')})"))
        green = _finite(dial.get("green_fraction"))
        finish = "lacquered" if green > 0.22 else "sunburst"
        patches.append(_op(
            "dial_finish", "dial.finish", finish,
            confidence=min(0.48, confidence),
            evidence="surface contrast and saturation of the dial region"))

    if strap.get("present"):
        kind = str(strap.get("kind") or "leather")
        if kind in _STRAPS:
            patches.append(_op(
                "strap_material", "strap.material", kind,
                confidence=min(confidence, 0.58 if kind != "steel bracelet" else 0.68),
                evidence="subject silhouette continues beyond the case head"))
        strap_hex = str(strap.get("hex") or "")
        if re.match(r"^#[0-9a-f]{6}$", strap_hex) and kind != "steel bracelet":
            patches.append(_op(
                "strap_color", "strap.color", strap_hex,
                confidence=min(confidence, 0.55),
                evidence="dominant colour of the strap strips"))

    current = {}
    if spec is not None:
        try:
            current = {path: spec.get(path) for path in APPEARANCE_PATHS}
        except Exception:
            current = {}
    for patch in patches:
        patch["current"] = current.get(patch["path"])
        patch["changed"] = current.get(patch["path"]) != patch["value"]

    return {
        "schema_version": APPEARANCE_SCHEMA_VERSION,
        "method": "deterministic-appearance-proposal",
        "patches": patches,
        "analysis": analysis,
        "confidence": confidence,
        "requires_human_review": True,
        "can_mutate_spec": False,
        "review_note": ("Approve only the patches that match the reference. "
                        "Appearance evidence never writes dimensions, movement "
                        "data or provenance."),
    }


def select_ops(proposal: dict, accepted_ids: Iterable[str]) -> list[dict]:
    """Return the allow-listed ops the reviewer actually accepted."""
    accepted = {str(item) for item in accepted_ids or []}
    ops = []
    for patch in (proposal or {}).get("patches") or []:
        if patch.get("id") not in accepted:
            continue
        if patch.get("path") not in APPEARANCE_PATHS:
            raise AppearanceError(f"refusing non-appearance path {patch.get('path')!r}")
        ops.append({"path": patch["path"], "value": patch["value"]})
    return ops


# ---------------------------------------------------------------------------
# Optional vision-model observation pass
# ---------------------------------------------------------------------------
def propose_with_llm(blob: bytes, analysis: dict, *, config: Any = None,
                     image_data_url: str | None = None) -> dict:
    """Ask the configured vision model for extra observations, fenced.

    Returns ``{"available": bool, ...}``.  A missing provider is a normal,
    explicit result: deterministic analysis still works without a model.
    """
    from . import llm  # noqa: PLC0415 - optional runtime path

    data_url = image_data_url
    if not data_url:
        Image, _ = _pil()
        image = load_raster(blob)
        buffer = io.BytesIO()
        image.thumbnail((768, 768))
        image.save(buffer, format="JPEG", quality=86)
        import base64
        data_url = ("data:image/jpeg;base64,"
                    + base64.b64encode(buffer.getvalue()).decode("ascii"))

    system = (
        "You inspect a watch reference photo to help replicate its external "
        "appearance. Return only JSON: {\"observations\": [string], "
        "\"patches\": [{\"path\": string, \"value\": string, \"confidence\": "
        "number, \"reason\": string}]}. Allowed paths: "
        + ", ".join(APPEARANCE_PATHS)
        + ". Do not invent dimensions, movement identity, gem counts or hidden "
          "mechanisms. Use only visible evidence and express uncertainty. "
          "Confidence must be at most 0.80.")
    content = llm.user_content(
        "Analyse this reference. Deterministic palette analysis: "
        + json.dumps({"case": analysis.get("case"), "dial": analysis.get("dial"),
                      "strap": analysis.get("strap"),
                      "shape": (analysis.get("subject") or {}).get("shape")})[:2400],
        [data_url])
    try:
        raw = llm.complete_json(
            [{"role": "system", "content": system},
             {"role": "user", "content": content}],
            config=config)
    except Exception as exc:  # noqa: BLE001 - report, never fabricate
        return {"available": False, "error": str(exc), "patches": [],
                "observations": []}
    if not isinstance(raw, dict):
        return {"available": False, "error": "vision model returned a non-object",
                "patches": [], "observations": []}
    patches = []
    for item in raw.get("patches") or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        if path not in APPEARANCE_PATHS:
            continue
        value = item.get("value")
        if not isinstance(value, (str, int, float, bool)):
            continue
        patches.append(_op(
            f"llm_{len(patches) + 1}", path, value,
            confidence=min(MAX_LLM_CONFIDENCE, _finite(item.get("confidence"), 0.4)),
            evidence=str(item.get("reason") or "vision-model observation")[:400],
            adapter="llm"))
    observations = [str(item)[:240] for item in (raw.get("observations") or [])
                    if isinstance(item, (str, int, float))][:12]
    return {"available": True, "patches": patches,
            "observations": observations,
            "confidence_cap": MAX_LLM_CONFIDENCE}


# ---------------------------------------------------------------------------
# Render-vs-reference comparison
# ---------------------------------------------------------------------------
def _normalised_mask(rgb, size: int = 96):
    """Boolean silhouette mask normalised to a square canvas."""
    np = _numpy()
    if np is None:
        raise AppearanceError("comparison needs NumPy")
    width, height = rgb.shape[1], rgb.shape[0]
    border = np.concatenate([
        rgb[:max(2, height // 12)].reshape(-1, 3),
        rgb[-max(2, height // 12):].reshape(-1, 3),
        rgb[:, :max(2, width // 12)].reshape(-1, 3),
        rgb[:, -max(2, width // 12):].reshape(-1, 3),
    ])
    background = np.median(border, axis=0)
    distance = np.sqrt(((rgb - background) ** 2).sum(axis=2))
    threshold = max(18.0, float(np.percentile(distance, 65)) * 0.45)
    mask = distance > threshold
    if mask.mean() > 0.92 or mask.mean() < 0.012:
        mask = np.ones_like(mask)
    ys, xs = np.where(mask)
    if len(xs) == 0:
        raise AppearanceError("no subject in the comparison raster")
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    Image, _ = _pil()
    small = Image.fromarray((crop * 255).astype("uint8")).resize(
        (size, size), getattr(Image, "Resampling", Image).NEAREST)
    return np.asarray(small) > 127


def compare_rasters(reference: bytes, render: bytes, *,
                    max_side: int = 384) -> dict:
    """Compare one rendered view with one reference image.

    This is a visual diagnostic, not a proof of identity.  It reports
    silhouette overlap after normalisation, palette distance and per-region
    colour deltas so a reviewer can see what still differs.
    """
    np = _numpy()
    if np is None:
        raise AppearanceError("comparison needs the optional NumPy dependency")
    ref_analysis = analyse_raster(reference, max_side=max_side)
    ref_rgb, _, _, _ = _arrays(load_raster(reference), max_side)
    ren_rgb, _, _, _ = _arrays(load_raster(render), max_side)
    ref_mask = _normalised_mask(ref_rgb)
    ren_mask = _normalised_mask(ren_rgb)
    intersection = int((ref_mask & ren_mask).sum())
    union = int((ref_mask | ren_mask).sum()) or 1
    iou = intersection / union
    ren_analysis = analyse_raster(render, max_side=max_side)

    palette_distance = 0.0
    ref_palette = ref_analysis.get("palette") or []
    ren_palette = ren_analysis.get("palette") or []
    if ref_palette and ren_palette:
        distances = []
        for source in ref_palette:
            nearest = min(color_distance(source["rgb"], target["rgb"])
                          for target in ren_palette)
            distances.append(nearest * float(source.get("ratio") or 0.0))
        palette_distance = sum(distances) / max(
            1e-6, sum(float(item.get("ratio") or 0.0) for item in ref_palette))
    palette_score = math.exp(-palette_distance / 120.0)
    case_delta = color_distance(
        rgb_color(ref_analysis["case"]["hex"]),
        rgb_color(ren_analysis["case"]["hex"]))
    dial_delta = color_distance(
        rgb_color(ref_analysis["dial"]["hex"]),
        rgb_color(ren_analysis["dial"]["hex"]))
    case_score = math.exp(-case_delta / 90.0)
    dial_score = math.exp(-dial_delta / 90.0)
    score = (0.45 * iou + 0.20 * palette_score
             + 0.175 * case_score + 0.175 * dial_score)
    return {
        "schema_version": APPEARANCE_SCHEMA_VERSION,
        "method": "normalised-silhouette-and-palette",
        "score": round(score, 4),
        "metrics": {
            "silhouette_iou": round(iou, 4),
            "palette_score": round(palette_score, 4),
            "case_color_score": round(case_score, 4),
            "dial_color_score": round(dial_score, 4),
            "case_delta": round(case_delta, 2),
            "dial_delta": round(dial_delta, 2),
        },
        "reference": ref_analysis,
        "render": ren_analysis,
        "limitations": [
            "Silhouette overlap ignores internal detail and occlusion.",
            "A match score near 1.0 is not an authenticity or identity claim.",
        ],
    }
