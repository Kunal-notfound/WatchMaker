"""Bounded, local ingestion of reference photographs, video and PDF documents.

The module accepts a small ``data:`` URL, validates the declared kind against
its MIME type and filename extension, and returns provenance plus bounded
derived evidence (a thumbnail, evenly spaced video frames or extracted PDF
text).  Original bytes are never modified; callers store them through the
existing reference-asset path.

No shell is used: ``ffprobe``, ``ffmpeg`` and ``pdftotext`` are invoked with an
argument list, a timeout and files under a private temporary directory.  When a
tool or a text layer is unavailable the result says so.  No frame, dimension or
text value is invented.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .calibration import CalibrationError, decode_data_url
from .vision import confidence_cap

SCHEMA_VERSION = 1

MEDIA_IMAGE = "image"
MEDIA_VIDEO = "video"
MEDIA_PDF = "pdf"
MEDIA_KINDS = (MEDIA_IMAGE, MEDIA_VIDEO, MEDIA_PDF)

DEFAULT_MAX_BYTES = 2 * 1024 * 1024
HARD_MAX_BYTES = 3 * 1024 * 1024
DEFAULT_VIDEO_FRAMES = 12
MAX_VIDEO_FRAMES = 12
MAX_IMAGE_DIMENSION = 12000
MAX_IMAGE_PIXELS = 40_000_000
MAX_VIDEO_DIMENSION = 8192
MAX_VIDEO_PIXELS = 40_000_000
MAX_VIDEO_DURATION_S = 3600.0
FRAME_MAX_WIDTH = 1280
FRAME_MAX_HEIGHT = 720
MAX_FRAME_BYTES = 4 * 1024 * 1024
THUMBNAIL_MAX = 512
MAX_PDF_PAGES = 20
MAX_PDF_TEXT_CHARS = 20_000

FFPROBE_TIMEOUT_S = 8.0
FFMPEG_TIMEOUT_S = 15.0
PDF_TOOL_TIMEOUT_S = 10.0

_IMAGE_MIME = {
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    "image/webp": (".webp",),
    "image/gif": (".gif",),
    "image/bmp": (".bmp",),
}
_VIDEO_MIME = {
    "video/mp4": (".mp4",),
    "video/quicktime": (".mov",),
    "video/webm": (".webm",),
    "video/x-matroska": (".mkv",),
    "video/mpeg": (".mpeg", ".mpg"),
    "video/x-msvideo": (".avi",),
}
_PDF_MIME = {"application/pdf": (".pdf",)}

_KIND_ALIASES = {
    MEDIA_IMAGE: MEDIA_IMAGE,
    "photo": MEDIA_IMAGE,
    "picture": MEDIA_IMAGE,
    MEDIA_VIDEO: MEDIA_VIDEO,
    "movie": MEDIA_VIDEO,
    MEDIA_PDF: MEDIA_PDF,
    "document": MEDIA_PDF,
    "doc": MEDIA_PDF,
}

_PIL = None
_PIL_ERROR = ""


def _pillow():
    global _PIL, _PIL_ERROR
    if _PIL is not None or _PIL_ERROR:
        return _PIL
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as exc:  # pragma: no cover - environment dependent
        _PIL_ERROR = f"Pillow is not installed: {exc}"
        return None
    _PIL = (Image, ImageOps, UnidentifiedImageError)
    return _PIL


class MediaIngestError(ValueError):
    """Raised when a media request is outside the bounded ingestion contract."""


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _bounded_text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").replace("\x00", " ").split())[:limit]


def _safe_stem(filename: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", Path(filename).stem)[:60].strip(".-")
    return stem or "media"


def _limit(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _max_encoded_length(max_bytes: int) -> int:
    return (max_bytes * 4 // 3) + 8


def _decode_data_url(data_url: Any, max_bytes: int) -> tuple[bytes, str]:
    text = str(data_url or "").strip()
    header, separator, payload = text.partition(",")
    if not text.startswith("data:") or not separator or ";base64" not in header:
        raise MediaIngestError("a base64 data URL is required")
    if len(payload) > _max_encoded_length(max_bytes):
        raise MediaIngestError(
            f"media exceeds the {max_bytes} byte limit")
    try:
        blob, mime = decode_data_url(text)
    except (CalibrationError, ValueError, TypeError) as exc:
        raise MediaIngestError(f"invalid data URL: {exc}") from exc
    if not blob:
        raise MediaIngestError("media is empty")
    if len(blob) > max_bytes:
        raise MediaIngestError(f"media exceeds the {max_bytes} byte limit")
    return blob, str(mime or "").lower()


def _resolve_kind(filename: str, mime: str, kind: str) -> tuple[str, str]:
    suffix = Path(filename).suffix.lower()
    requested = str(kind or "").strip().lower()
    if requested and requested not in _KIND_ALIASES:
        raise MediaIngestError(
            "kind must be one of image, video or pdf")
    expected = _KIND_ALIASES.get(requested) if requested else ""
    if not expected:
        if mime in _VIDEO_MIME:
            expected = MEDIA_VIDEO
        elif mime in _PDF_MIME:
            expected = MEDIA_PDF
        elif mime in _IMAGE_MIME:
            expected = MEDIA_IMAGE
        else:
            raise MediaIngestError(f"unsupported media MIME type {mime!r}")
    allowlist = {
        MEDIA_IMAGE: _IMAGE_MIME,
        MEDIA_VIDEO: _VIDEO_MIME,
        MEDIA_PDF: _PDF_MIME,
    }[expected]
    allowed_mimes = allowlist.get(mime)
    if allowed_mimes is None:
        raise MediaIngestError(
            f"MIME type {mime!r} is not allowed for {expected} media")
    if suffix not in allowed_mimes:
        raise MediaIngestError(
            f"extension {suffix or '(none)'!r} is not allowed for {expected} "
            f"media with MIME type {mime!r}")
    return expected, suffix


def _actual_image_mime(image_format: str) -> str:
    mapping = {
        "PNG": "image/png",
        "JPEG": "image/jpeg",
        "MPO": "image/jpeg",
        "WEBP": "image/webp",
        "GIF": "image/gif",
        "BMP": "image/bmp",
    }
    return mapping.get(str(image_format or "").upper(), "")


def _inspect_image(blob: bytes, mime: str) -> tuple[dict, dict | None]:
    pillow = _pillow()
    if pillow is None:
        raise MediaIngestError(
            f"image validation unavailable: {_PIL_ERROR or 'Pillow missing'}")
    Image, ImageOps, UnidentifiedImageError = pillow
    try:
        with Image.open(io.BytesIO(blob)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(blob)) as image:
            width, height = int(image.width), int(image.height)
            image_format = str(image.format or "")
            actual_mime = _actual_image_mime(image_format)
            if actual_mime != mime:
                raise MediaIngestError(
                    f"declared MIME type {mime!r} does not match image content "
                    f"{actual_mime or image_format or 'unknown'!r}")
            if width <= 0 or height <= 0:
                raise MediaIngestError("image has invalid dimensions")
            if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
                raise MediaIngestError(
                    f"image dimensions exceed {MAX_IMAGE_DIMENSION}px")
            if width * height > MAX_IMAGE_PIXELS:
                raise MediaIngestError(
                    f"image exceeds {MAX_IMAGE_PIXELS} pixels")
            metadata = {
                "width": width,
                "height": height,
                "pixel_count": width * height,
                "format": image_format or "unknown",
                "mode": str(image.mode or "unknown"),
                "aspect_ratio": round(width / height, 6),
                "bounded": True,
            }
            upright = ImageOps.exif_transpose(image)
            if upright.mode not in ("RGB", "RGBA"):
                upright = upright.convert("RGBA")
            upright.thumbnail((THUMBNAIL_MAX, THUMBNAIL_MAX),
                              Image.Resampling.LANCZOS)
            output = io.BytesIO()
            upright.save(output, format="PNG", optimize=True)
            thumbnail_bytes = output.getvalue()
    except MediaIngestError:
        raise
    except UnidentifiedImageError as exc:
        raise MediaIngestError("image content is not a readable raster") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise MediaIngestError(f"image validation failed: {exc}") from exc
    thumbnail = {
        "mime_type": "image/png",
        "width": int(upright.width),
        "height": int(upright.height),
        "size_bytes": len(thumbnail_bytes),
        "sha256": _sha256(thumbnail_bytes),
        "blob": thumbnail_bytes,
    }
    return metadata, thumbnail


def _probe_video(path: Path) -> dict:
    executable = shutil.which("ffprobe")
    if not executable:
        return {"available": False, "reason": "ffprobe is not installed"}
    try:
        process = subprocess.run(
            [executable, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=FFPROBE_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        raise MediaIngestError("ffprobe timed out") from None
    if process.returncode != 0:
        reason = _bounded_text(process.stderr.decode("utf-8", "replace"))
        raise MediaIngestError(
            f"video could not be probed: {reason or 'ffprobe failed'}")
    try:
        payload = json.loads(process.stdout.decode("utf-8", "replace"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaIngestError("ffprobe returned invalid metadata") from exc
    streams = payload.get("streams") if isinstance(payload, dict) else None
    if not isinstance(streams, list):
        raise MediaIngestError("ffprobe returned no streams")
    videos = [item for item in streams if isinstance(item, dict)
              and str(item.get("codec_type") or "") == "video"]
    if not videos:
        raise MediaIngestError("video has no video stream")
    stream = videos[0]
    duration = _finite((payload.get("format") or {}).get("duration"))
    if duration is None:
        duration = _finite(stream.get("duration"))
    width = _finite(stream.get("width"))
    height = _finite(stream.get("height"))
    if duration is None or duration <= 0:
        raise MediaIngestError("video duration could not be determined")
    if duration > MAX_VIDEO_DURATION_S:
        raise MediaIngestError(
            f"video duration exceeds {MAX_VIDEO_DURATION_S:g} seconds")
    if width is None or height is None or width <= 0 or height <= 0:
        raise MediaIngestError("video dimensions could not be determined")
    width, height = int(width), int(height)
    if width > MAX_VIDEO_DIMENSION or height > MAX_VIDEO_DIMENSION:
        raise MediaIngestError(
            f"video dimensions exceed {MAX_VIDEO_DIMENSION}px")
    if width * height > MAX_VIDEO_PIXELS:
        raise MediaIngestError(
            f"video exceeds {MAX_VIDEO_PIXELS} pixels per frame")
    codec = _bounded_text(stream.get("codec_name"), 80)
    rate = _bounded_text(stream.get("avg_frame_rate"), 40)
    return {
        "available": True,
        "duration_s": round(duration, 6),
        "width": width,
        "height": height,
        "codec": codec or "unknown",
        "average_frame_rate": rate or "unknown",
        "stream_count": len(streams),
        "video_stream_count": len(videos),
    }


def _frame_timestamps(duration: float, count: int) -> list[float]:
    """Deterministic, evenly spaced sampling targets inside the duration."""
    if count <= 0 or duration <= 0:
        return []
    guard = min(0.05, max(duration * 0.01, 0.000001))
    latest = max(0.0, duration - guard)
    values = []
    for index in range(count):
        target = duration * (index + 0.5) / count
        values.append(round(min(max(target, 0.0), latest), 6))
    return values


def _extract_video_frames(blob: bytes, suffix: str, filename: str,
                          source_sha: str, probe: dict,
                          max_frames: int) -> tuple[list[dict], list[dict], str]:
    executable = shutil.which("ffmpeg")
    if not executable:
        return [], [], "unavailable"
    count = _limit(max_frames, DEFAULT_VIDEO_FRAMES, 1, MAX_VIDEO_FRAMES)
    timestamps = _frame_timestamps(float(probe["duration_s"]), count)
    if not timestamps:
        return [], [], "failed"
    stem = _safe_stem(filename)
    frames: list[dict] = []
    failures: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="watchcad-media-") as directory:
        source = Path(directory) / ("source" + suffix)
        source.write_bytes(blob)
        for index, timestamp in enumerate(timestamps):
            output_path = Path(directory) / f"frame-{index:03d}.png"
            command = [
                executable, "-hide_banner", "-loglevel", "error",
                "-nostdin", "-ss", f"{timestamp:.6f}", "-i", str(source),
                "-frames:v", "1", "-an", "-sn",
                "-vf", (f"scale={FRAME_MAX_WIDTH}:{FRAME_MAX_HEIGHT}:"
                        "force_original_aspect_ratio=decrease"),
                "-f", "image2", "-vcodec", "png", str(output_path),
            ]
            try:
                process = subprocess.run(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, timeout=FFMPEG_TIMEOUT_S,
                    check=False)
            except subprocess.TimeoutExpired:
                failures.append({
                    "index": index,
                    "timestamp_s": timestamp,
                    "reason": "ffmpeg timed out",
                })
                continue
            if process.returncode != 0 or not output_path.is_file():
                reason = _bounded_text(
                    process.stderr.decode("utf-8", "replace")) or "ffmpeg failed"
                failures.append({
                    "index": index,
                    "timestamp_s": timestamp,
                    "reason": reason,
                })
                continue
            frame_bytes = output_path.read_bytes()
            if not frame_bytes or len(frame_bytes) > MAX_FRAME_BYTES:
                failures.append({
                    "index": index,
                    "timestamp_s": timestamp,
                    "reason": "frame was empty or exceeded the bounded size",
                })
                continue
            dimensions = _frame_dimensions(frame_bytes)
            if dimensions is None:
                failures.append({
                    "index": index,
                    "timestamp_s": timestamp,
                    "reason": "frame dimensions could not be validated",
                })
                continue
            width, height = dimensions
            if width > FRAME_MAX_WIDTH or height > FRAME_MAX_HEIGHT:
                failures.append({
                    "index": index,
                    "timestamp_s": timestamp,
                    "reason": "frame exceeded the bounded dimensions",
                })
                continue
            frame_id = (
                f"frame_{source_sha[:12]}_{index:03d}_"
                f"{int(round(timestamp * 1000)):08d}")
            frames.append({
                "frame_id": frame_id,
                "index": index,
                "timestamp_s": timestamp,
                "mime_type": "image/png",
                "filename": f"{stem}-frame-{index + 1:03d}.png",
                "width": width,
                "height": height,
                "size_bytes": len(frame_bytes),
                "sha256": _sha256(frame_bytes),
                "blob": frame_bytes,
            })
    status = "extracted" if frames else "failed"
    return frames, failures[:MAX_VIDEO_FRAMES], status


def _frame_dimensions(blob: bytes) -> tuple[int, int] | None:
    pillow = _pillow()
    if pillow is None:
        return None
    Image, _, UnidentifiedImageError = pillow
    try:
        with Image.open(io.BytesIO(blob)) as image:
            width, height = int(image.width), int(image.height)
            image.load()
        if width <= 0 or height <= 0:
            return None
        return width, height
    except (UnidentifiedImageError, OSError, ValueError):
        return None


def _pdf_page_count(path: Path) -> int | None:
    executable = shutil.which("pdfinfo")
    if not executable:
        return None
    try:
        process = subprocess.run(
            [executable, str(path)], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=PDF_TOOL_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        return None
    if process.returncode != 0:
        return None
    for line in process.stdout.decode("utf-8", "replace").splitlines():
        match = re.match(r"\s*Pages:\s*(\d+)\s*$", line)
        if match:
            return int(match.group(1))
    return None


def _extract_pdf_text(path: Path) -> dict:
    executable = shutil.which("pdftotext")
    if not executable:
        return {
            "status": "unavailable",
            "text": "",
            "char_count": 0,
            "truncated": False,
            "page_limit": MAX_PDF_PAGES,
            "reason": "pdftotext is not installed; no text was invented",
        }
    with tempfile.TemporaryDirectory(prefix="watchcad-pdf-") as directory:
        output_path = Path(directory) / "text.txt"
        command = [
            executable, "-layout", "-enc", "UTF-8",
            "-l", str(MAX_PDF_PAGES), str(path), str(output_path),
        ]
        try:
            process = subprocess.run(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=PDF_TOOL_TIMEOUT_S,
                check=False)
        except subprocess.TimeoutExpired:
            return {
                "status": "failed",
                "text": "",
                "char_count": 0,
                "truncated": False,
                "page_limit": MAX_PDF_PAGES,
                "reason": "pdftotext timed out",
            }
        if process.returncode != 0 or not output_path.is_file():
            reason = _bounded_text(
                process.stderr.decode("utf-8", "replace")) or "pdftotext failed"
            return {
                "status": "failed",
                "text": "",
                "char_count": 0,
                "truncated": False,
                "page_limit": MAX_PDF_PAGES,
                "reason": reason,
            }
        raw = output_path.read_bytes()[:MAX_PDF_TEXT_CHARS * 4]
    text = raw.decode("utf-8", "replace").replace("\x00", "")
    truncated = len(text) > MAX_PDF_TEXT_CHARS
    text = text[:MAX_PDF_TEXT_CHARS]
    status = "extracted" if text.strip() else "empty"
    return {
        "status": status,
        "text": text,
        "char_count": len(text),
        "truncated": truncated,
        "page_limit": MAX_PDF_PAGES,
        "reason": ("no text layer was found" if status == "empty" else ""),
    }


def _cap_for(media_kind: str, image_count: int) -> float:
    if media_kind == MEDIA_PDF:
        # A text document is evidence, not an appearance-based identification.
        return 0.60
    return round(confidence_cap(max(1, int(image_count or 1))), 4)


def ingest_media(filename: str, data_url: str, kind: str, *,
                 max_bytes: int = DEFAULT_MAX_BYTES,
                 max_frames: int = DEFAULT_VIDEO_FRAMES) -> dict:
    """Validate and derive bounded evidence from one media data URL.

    The returned record contains original ``blob`` bytes under ``blob`` and
    derived frame/thumbnail blobs under their own ``blob`` keys.  Callers must
    remove those bytes before serialising the record.
    """
    name = os.path.basename(str(filename or "").strip())
    if not name:
        raise MediaIngestError("a filename is required")
    if len(name) > 240:
        raise MediaIngestError("filename is too long")
    byte_limit = _limit(max_bytes, DEFAULT_MAX_BYTES, 1, HARD_MAX_BYTES)
    frame_limit = _limit(max_frames, DEFAULT_VIDEO_FRAMES, 1, MAX_VIDEO_FRAMES)
    blob, mime = _decode_data_url(data_url, byte_limit)
    media_kind, suffix = _resolve_kind(name, mime, kind)
    source_sha = _sha256(blob)
    started = time.time()

    frames: list[dict] = []
    failures: list[dict] = []
    thumbnail = None
    metadata: dict = {}
    text_result = None
    limitations: list[str] = []

    if media_kind == MEDIA_IMAGE:
        metadata, thumbnail = _inspect_image(blob, mime)
        image_extracted = True
        image_status = "original_image"
        status = "ok"
        limitations = [
            "The original image and a bounded PNG thumbnail are stored; no "
            "measurement, identification or canonical change is inferred.",
            "A single photograph cannot establish scale without calibration.",
        ]
    elif media_kind == MEDIA_VIDEO:
        with tempfile.TemporaryDirectory(prefix="watchcad-video-") as directory:
            source_path = Path(directory) / ("source" + suffix)
            source_path.write_bytes(blob)
            probe = _probe_video(source_path)
        if not probe.get("available"):
            metadata = {
                "duration_s": None,
                "width": None,
                "height": None,
                "probe_status": "unavailable",
                "reason": probe.get("reason") or "ffprobe is not installed",
            }
            image_extracted = False
            image_status = "unavailable"
            status = "unavailable"
            limitations = [
                "ffprobe is unavailable, so duration, dimensions and frames "
                "could not be derived.",
                "The original video bytes are preserved without inventing frames.",
            ]
        else:
            metadata = {
                key: value for key, value in probe.items() if key != "available"
            }
            frames, failures, image_status = _extract_video_frames(
                blob, suffix, name, source_sha, probe, frame_limit)
            image_extracted = bool(frames)
            metadata["frame_count"] = len(frames)
            metadata["frame_limit"] = frame_limit
            if failures:
                metadata["frame_failures"] = failures
            status = "ok" if frames else "failed"
            limitations = [
                "Frames are evenly spaced samples, not every video frame.",
                "Timestamps are sampling targets; keyframe seeking can place an "
                "image slightly away from the exact target.",
                "Video frames are appearance evidence, not calibrated geometry.",
            ]
        text_result = None
    else:
        if b"%PDF-" not in blob[:1024]:
            raise MediaIngestError("file content is not a PDF document")
        with tempfile.TemporaryDirectory(prefix="watchcad-pdf-") as directory:
            source_path = Path(directory) / "source.pdf"
            source_path.write_bytes(blob)
            page_count = _pdf_page_count(source_path)
            text_result = _extract_pdf_text(source_path)
        metadata = {
            "page_count": page_count,
            "page_limit": MAX_PDF_PAGES,
        }
        image_extracted = False
        image_status = "not_applicable"
        status = "ok" if text_result.get("status") == "extracted" else (
            "unavailable" if text_result.get("status") == "unavailable"
            else "empty" if text_result.get("status") == "empty" else "failed")
        limitations = [
            "PDF text is returned only when pdftotext is available and the "
            "document contains a text layer; empty output is never replaced.",
            "A PDF is document evidence; it is not promoted to geometry.",
        ]

    image_count = len(frames) if media_kind == MEDIA_VIDEO else (
        1 if media_kind == MEDIA_IMAGE else 0)
    cap = _cap_for(media_kind, image_count)
    elapsed = round(time.time() - started, 4)
    result = {
        "schema_version": SCHEMA_VERSION,
        "media_kind": media_kind,
        "filename": name,
        "mime_type": mime,
        "size_bytes": len(blob),
        "sha256": source_sha,
        "image_extracted": image_extracted,
        "image_extraction_status": image_status,
        "extraction_status": status,
        "frame_count": len(frames),
        "frames": frames,
        "thumbnail": thumbnail,
        "metadata": metadata,
        "text": text_result,
        "confidence_cap": cap,
        "provenance": {
            "method": {
                MEDIA_IMAGE: "Pillow image validation and PNG thumbnail",
                MEDIA_VIDEO: "ffprobe probe with bounded ffmpeg frame sampling",
                MEDIA_PDF: "bounded pdftotext text extraction",
            }[media_kind],
            "source_sha256": source_sha,
            "source_size_bytes": len(blob),
            "frame_limit": frame_limit if media_kind == MEDIA_VIDEO else 0,
            "frame_sampling": ("evenly spaced target timestamps, middle of each "
                               "band" if media_kind == MEDIA_VIDEO else "none"),
            "tool_timeouts_s": {
                "ffprobe": FFPROBE_TIMEOUT_S,
                "ffmpeg": FFMPEG_TIMEOUT_S,
                "pdftotext": PDF_TOOL_TIMEOUT_S,
            },
            "confidence_cap": cap,
            "deterministic_frame_ids": media_kind == MEDIA_VIDEO,
            "can_mutate_spec": False,
            "elapsed_s": elapsed,
        },
        "limitations": limitations,
        "can_mutate_spec": False,
        "blob": blob,
    }
    return result
