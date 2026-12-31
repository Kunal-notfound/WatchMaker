"""Generic reference-image relief meshes with embedded alpha-cutout textures.

The CAD-style kernel in :mod:`watchcad.mesh` builds clean parametric solid
features.  Some photographic details cannot be recovered as analytic solids
from one view, so this optional presentation utility turns a masked reference
crop (RGBA PNG) into a deterministic low-relief solid:

* the alpha channel is preserved as an embedded PNG ``baseColorTexture`` and
  exported with glTF ``alphaMode = MASK`` so the sprite's silhouette cuts out;
* the opaque luminance drives a small grid displacement, giving the crop real
  bas-relief thickness instead of a flat card;
* UVs are stored on the mesh and survive normal splitting and glTF export;
* every part carries ``visual_only`` provenance and never claims a measured
  sculpture, gem setting or manufacturer marking.

The PNG reader is pure standard library for 8-bit non-interlaced PNGs, with
Pillow used only as an optional fallback for other PNG variants, so the core CAD
pipeline keeps working without imaging extras installed.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import struct
import zlib
from pathlib import Path

from . import mesh as M

RELIEF_SCHEMA_VERSION = 1
DEFAULT_GRID = 24


class ReliefError(ValueError):
    """Raised when a relief source cannot be decoded or meshed."""


# ---------------------------------------------------------------------------
# Minimal PNG decoding
# ---------------------------------------------------------------------------
def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_png(raw: bytes, width: int, height: int, bpp: int) -> list[bytes]:
    stride = width * bpp
    rows: list[bytes] = []
    previous = bytearray(stride)
    offset = 0
    for _ in range(height):
        if offset >= len(raw):
            raise ReliefError("truncated PNG image data")
        filter_type = raw[offset]
        offset += 1
        row = bytearray(raw[offset:offset + stride])
        if len(row) != stride:
            raise ReliefError("truncated PNG scanline")
        offset += stride
        if filter_type == 0:
            pass
        elif filter_type == 1:
            for index in range(bpp, stride):
                row[index] = (row[index] + row[index - bpp]) & 0xFF
        elif filter_type == 2:
            for index in range(stride):
                row[index] = (row[index] + previous[index]) & 0xFF
        elif filter_type == 3:
            for index in range(stride):
                left = row[index - bpp] if index >= bpp else 0
                row[index] = (row[index] + ((left + previous[index]) >> 1)) & 0xFF
        elif filter_type == 4:
            for index in range(stride):
                left = row[index - bpp] if index >= bpp else 0
                upper = previous[index]
                upper_left = previous[index - bpp] if index >= bpp else 0
                row[index] = (row[index] + _paeth(left, upper, upper_left)) & 0xFF
        else:
            raise ReliefError(f"unsupported PNG filter {filter_type}")
        rows.append(bytes(row))
        previous = row
    return rows


def _decode_with_pillow(blob: bytes) -> tuple[int, int, bytes]:
    try:
        from PIL import Image  # noqa: PLC0415 - optional fallback
        import io  # noqa: PLC0415
    except Exception as exc:  # pragma: no cover - depends on optional extras
        raise ReliefError(
            "this PNG variant needs Pillow; install the optional vision extras"
        ) from exc
    try:
        image = Image.open(io.BytesIO(blob)).convert("RGBA")
    except Exception as exc:  # noqa: BLE001
        raise ReliefError(f"could not decode relief PNG: {exc}") from exc
    return image.width, image.height, image.tobytes()


def decode_png_rgba(blob: bytes) -> tuple[int, int, bytes]:
    """Decode an 8-bit PNG into ``(width, height, rgba_bytes)``."""
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise ReliefError("relief image must be bytes")
    raw = bytes(blob)
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ReliefError("relief source is not a PNG image")
    position = 8
    width = height = depth = color_type = interlace = 0
    palette: list[tuple[int, int, int]] = []
    transparency: bytes | None = None
    idat = bytearray()
    while position + 8 <= len(raw):
        length = struct.unpack(">I", raw[position:position + 4])[0]
        kind = raw[position + 4:position + 8]
        data = raw[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            if len(data) != 13:
                raise ReliefError("invalid PNG header")
            width, height, depth, color_type, compression, filtering, interlace = (
                struct.unpack(">IIBBBBB", data))
            if compression != 0 or filtering != 0:
                raise ReliefError("unsupported PNG compression")
        elif kind == b"PLTE":
            palette = [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]
        elif kind == b"tRNS":
            transparency = bytes(data)
        elif kind == b"IDAT":
            idat += data
        elif kind == b"IEND":
            break
    if width <= 0 or height <= 0:
        raise ReliefError("PNG header is missing dimensions")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ReliefError(f"unsupported PNG colour type {color_type}")
    if depth != 8 or interlace != 0 or (color_type == 3 and not palette):
        # Rare variants (16-bit, interlaced, tRNS on gray/RGB) go through the
        # optional imaging dependency instead of guessing at the format.
        return _decode_with_pillow(raw)
    try:
        payload = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise ReliefError(f"invalid PNG image data: {exc}") from exc
    rows = _unfilter_png(payload, width, height, channels)
    if color_type == 6:
        rgba = b"".join(rows)
    elif color_type == 2:
        out = bytearray()
        for row in rows:
            for index in range(0, len(row), 3):
                out += row[index:index + 3]
                out.append(255)
        rgba = bytes(out)
    elif color_type == 0:
        out = bytearray()
        for row in rows:
            for value in row:
                out += bytes((value, value, value, 255))
        rgba = bytes(out)
    elif color_type == 4:
        out = bytearray()
        for row in rows:
            for index in range(0, len(row), 2):
                grey = row[index]
                out += bytes((grey, grey, grey, row[index + 1]))
        rgba = bytes(out)
    else:  # palette
        transparent = transparency or b""
        out = bytearray()
        for row in rows:
            for index in row:
                red, green, blue = palette[index]
                alpha = transparent[index] if index < len(transparent) else 255
                out += bytes((red, green, blue, alpha))
        rgba = bytes(out)
    return width, height, rgba


# ---------------------------------------------------------------------------
# Image analysis cache
# ---------------------------------------------------------------------------
@functools.lru_cache(maxsize=32)
def _grey_alpha(sha: bytes, blob: bytes) -> tuple[int, int, bytes, bytes, int, int]:
    """Return cached width, height, luma bytes, alpha bytes and range."""
    width, height, rgba = decode_png_rgba(blob)
    total = width * height
    luminance = bytearray(total)
    alpha = bytearray(total)
    samples: list[int] = []
    for pixel in range(total):
        base = pixel * 4
        red, green, blue, a = rgba[base:base + 4]
        grey = int(round(0.2126 * red + 0.7152 * green + 0.0722 * blue))
        luminance[pixel] = grey
        alpha[pixel] = a
        if a >= 128 and (pixel & 7) == 0:
            samples.append(grey)
    samples.sort()
    if samples:
        low = samples[int(len(samples) * 0.05)]
        high = samples[min(len(samples) - 1, int(len(samples) * 0.95))]
    else:
        low, high = 0, 255
    if high - low < 12:
        low, high = 0, 255
    return width, height, bytes(luminance), bytes(alpha), low, high


@functools.lru_cache(maxsize=128)
def _height_grid(blob: bytes, columns: int, rows: int,
                 alpha_cutoff: float) -> tuple[float, ...]:
    width, height, luminance, alpha, low, high = _grey_alpha(
        hashlib.sha256(blob).digest(), blob)
    cutoff = int(round(max(0.0, min(1.0, alpha_cutoff)) * 255))
    span = max(1, high - low)
    # Box filter radius roughly a third of a grid cell so video noise does not
    # turn into spiky relief while broad highlights and ridges stay readable.
    rx = max(1, width // max(1, columns * 3))
    ry = max(1, height // max(1, rows * 3))
    heights: list[float] = []
    for row in range(rows + 1):
        py = min(height - 1, int(round(row * (height - 1) / rows)))
        y0, y1 = max(0, py - ry), min(height, py + ry + 1)
        for column in range(columns + 1):
            px = min(width - 1, int(round(column * (width - 1) / columns)))
            x0, x1 = max(0, px - rx), min(width, px + rx + 1)
            total_luma = total_alpha = count = 0
            for yy in range(y0, y1):
                offset = yy * width
                for xx in range(x0, x1):
                    total_luma += luminance[offset + xx]
                    total_alpha += alpha[offset + xx]
                    count += 1
            count = max(1, count)
            mean_luma = total_luma / count
            mean_alpha = total_alpha / count
            norm = max(0.0, min(1.0, (mean_luma - low) / span))
            # Transparent border vertices sit near the base; the top surface
            # still follows the visible relief anywhere alpha is opaque.
            edge = 0.12 if mean_alpha < cutoff else 1.0
            heights.append(round((0.16 + 0.84 * norm) * edge, 5))
    return tuple(heights)


# ---------------------------------------------------------------------------
# Relief mesh builder
# ---------------------------------------------------------------------------
def relief_mesh(blob: bytes, *, name: str, width_mm: float, height_mm: float,
                z: float = 0.0, thickness_mm: float = 0.18,
                depth_mm: float = 0.30, grid: int = DEFAULT_GRID,
                role: str = "custom", material: str = "dial",
                color: str = "#ffffff", finish: str = "lacquered",
                texture: str = "none", mode: str = "MASK",
                alpha_cutoff: float = 0.45, motif: str = "reference_relief",
                note: str = "", source: str = "",
                clip_disc: tuple[float, float, float] | None = None,
                meta: dict | None = None) -> M.Mesh:
    """Build a closed, deterministic bas-relief solid from RGBA PNG bytes.

    Only grid cells that overlap opaque sprite pixels are emitted, so the
    solid's footprint follows the masked silhouette instead of the rectangular
    crop (and therefore does not reach across the dial edge into the rehaut).
    ``clip_disc`` optionally intersects the footprint with a circle expressed
    as ``(centre_x_mm, centre_y_mm, radius_mm)`` in the local mesh frame.
    """
    if width_mm <= 0 or height_mm <= 0:
        raise ReliefError("relief width and height must be positive")
    if thickness_mm <= 0 or depth_mm < 0:
        raise ReliefError("relief thickness must be positive and depth non-negative")
    blob = bytes(blob)
    width, height, rgba = decode_png_rgba(blob)
    if width < 2 or height < 2:
        raise ReliefError("relief image is too small")
    grid = max(4, min(64, int(grid)))
    if width_mm >= height_mm:
        columns = grid
        rows = max(4, int(round(grid * height_mm / width_mm)))
    else:
        rows = grid
        columns = max(4, int(round(grid * width_mm / height_mm)))
    alpha_mode = str(mode or "MASK").upper()
    if alpha_mode not in ("MASK", "BLEND", "OPAQUE"):
        raise ReliefError(f"unsupported texture alpha mode {mode!r}")
    cutoff = max(0.0, min(1.0, float(alpha_cutoff)))
    heights = _height_grid(blob, columns, rows, cutoff)

    # Which grid cells carry visible sprite pixels?  Scanning the alpha band
    # per cell keeps the geometric footprint faithful to the cutout mask.
    threshold = max(1, int(round(cutoff * 255)))
    filled: list[list[bool]] = []
    for row in range(rows):
        py0 = int(row * height / rows)
        py1 = max(py0 + 1, int(math.ceil((row + 1) * height / rows)))
        py1 = min(height, py1)
        cell_row: list[bool] = []
        for column in range(columns):
            px0 = int(column * width / columns)
            px1 = max(px0 + 1, int(math.ceil((column + 1) * width / columns)))
            px1 = min(width, px1)
            opaque = False
            for yy in range(py0, py1):
                offset = yy * width
                for xx in range(px0, px1):
                    if rgba[(offset + xx) * 4 + 3] >= threshold:
                        opaque = True
                        break
                if opaque:
                    break
            if opaque and clip_disc is not None:
                cx, cy, radius = (float(value) for value in clip_disc)
                x0 = -width_mm / 2.0 + width_mm * column / columns
                x1 = -width_mm / 2.0 + width_mm * (column + 1) / columns
                y0 = height_mm / 2.0 - height_mm * row / rows
                y1 = height_mm / 2.0 - height_mm * (row + 1) / rows
                if max(math.hypot(x - cx, y - cy)
                       for x in (x0, x1) for y in (y0, y1)) > radius:
                    opaque = False
            cell_row.append(opaque)
        filled.append(cell_row)
    if not any(any(row) for row in filled):
        raise ReliefError("relief image has no opaque pixels inside the footprint")

    verts: list[M.Vec] = []
    uvs: list[tuple[float, float]] = []
    faces: list[tuple[int, int, int]] = []

    def vertex(x: float, y: float, zz: float, u: float, v: float) -> int:
        index = len(verts)
        verts.append((round(x, 6), round(y, 6), round(zz, 6)))
        uvs.append((round(u, 6), round(v, 6)))
        return index

    # Top grid, image row 0 maps to +Y and texture v=0 (glTF convention).
    top: list[int] = []
    for row in range(rows + 1):
        y = height_mm / 2.0 - height_mm * row / rows
        v = row / rows
        for column in range(columns + 1):
            x = -width_mm / 2.0 + width_mm * column / columns
            u = column / columns
            h = heights[row * (columns + 1) + column]
            top.append(vertex(x, y, z + thickness_mm + depth_mm * h, u, v))
    bottom: list[int] = []
    for row in range(rows + 1):
        y = height_mm / 2.0 - height_mm * row / rows
        v = row / rows
        for column in range(columns + 1):
            x = -width_mm / 2.0 + width_mm * column / columns
            u = column / columns
            bottom.append(vertex(x, y, z, u, v))

    index = lambda i, j: j * (columns + 1) + i  # noqa: E731
    for row in range(rows):
        for column in range(columns):
            if not filled[row][column]:
                continue
            a = top[index(column, row)]
            b = top[index(column + 1, row)]
            c = top[index(column + 1, row + 1)]
            d = top[index(column, row + 1)]
            faces.append((a, d, b))
            faces.append((d, c, b))
            ba = bottom[index(column, row)]
            bb = bottom[index(column + 1, row)]
            bc = bottom[index(column + 1, row + 1)]
            bd = bottom[index(column, row + 1)]
            faces.append((ba, bb, bd))
            faces.append((bd, bb, bc))

            # Boundary walls, outward winding: emit a side only where the
            # neighbouring grid cell is empty (or outside the grid).
            if row == 0 or not filled[row - 1][column]:
                t0, t1 = a, b
                b0, b1 = ba, bb
                faces.append((t0, t1, b0))
                faces.append((t1, b1, b0))
            if row == rows - 1 or not filled[row + 1][column]:
                t0, t1 = d, c
                b0, b1 = bd, bc
                faces.append((t0, b0, t1))
                faces.append((t1, b0, b1))
            if column == columns - 1 or not filled[row][column + 1]:
                t0, t1 = b, c
                b0, b1 = bb, bc
                faces.append((t0, t1, b0))
                faces.append((t1, b1, b0))
            if column == 0 or not filled[row][column - 1]:
                t0, t1 = a, d
                b0, b1 = ba, bd
                faces.append((t0, b0, t1))
                faces.append((t1, b0, b1))

    # Drop vertices that no emitted face references so the solid carries no
    # hidden rectangular grid cache.
    used = sorted({vertex_index for face in faces for vertex_index in face})
    remap = {old: new for new, old in enumerate(used)}
    verts = [verts[old] for old in used]
    uvs = [uvs[old] for old in used]
    faces = [(remap[a], remap[b], remap[c]) for a, b, c in faces]
    cell_count = sum(1 for row in filled for value in row if value)

    digest = hashlib.sha256(blob).hexdigest()
    mesh = M.Mesh(
        name=name,
        verts=verts,
        faces=faces,
        color=color,
        material=material,
        role=role,
        meta=dict(meta or {}),
        uvs=uvs,
        texture={
            "png": blob,
            "mime": "image/png",
            "mode": alpha_mode,
            "alpha_cutoff": cutoff,
            "name": f"{name}.png",
            "sha256": digest,
            "source_px": [width, height],
            "source": source,
        },
    )
    mesh.meta.update({
        "material_key": material,
        "finish": finish,
        "texture": texture,
        "motif": motif,
        "provenance_tag": "visual_only",
        "material_claim": False,
        "note": note or (
            "visual-only alpha-cutout bas-relief derived from a masked reference "
            "crop; not a measured sculpture, gem setting or material certificate"),
        "relief": {
            "schema_version": RELIEF_SCHEMA_VERSION,
            "projection": "alpha_cutout_bas_relief",
            "source_px": [width, height],
            "grid": [columns, rows],
            "filled_cells": cell_count,
            "footprint": "alpha_mask",
            "thickness_mm": round(float(thickness_mm), 4),
            "depth_mm": round(float(depth_mm), 4),
            "alpha_mode": alpha_mode,
            "alpha_cutoff": round(cutoff, 4),
            "texture_sha256": digest,
            "source": source,
            "provenance_tag": "visual_only",
        },
    })
    return mesh


def relief_from_source(source: bytes | str | os.PathLike, **kwargs) -> M.Mesh:
    """Convenience wrapper accepting PNG bytes or a filesystem path."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        blob = bytes(source)
    else:
        path = Path(source)
        if not path.exists():
            raise ReliefError(f"relief image not found: {source}")
        blob = path.read_bytes()
        kwargs.setdefault("source", path.name)
    return relief_mesh(blob, **kwargs)


# ---------------------------------------------------------------------------
# Reference manifest helpers
# ---------------------------------------------------------------------------
def load_reference_manifest(path: str | os.PathLike) -> dict:
    manifest_path = Path(path)
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except OSError as exc:
        raise ReliefError(f"could not read relief manifest: {exc}") from exc
    if not isinstance(manifest, dict) or not isinstance(
            manifest.get("sprites"), dict):
        raise ReliefError("relief manifest has no sprites table")
    return manifest


def reference_sprite_mesh(manifest: dict, sprite_key: str, *,
                          base_dir: str | os.PathLike | None = None,
                          manifest_path: str | os.PathLike | None = None,
                          name: str | None = None, scale: float = 1.0,
                          z: float = 0.0, extra_offset_mm: tuple[float, float] = (0.0, 0.0),
                          **kwargs) -> M.Mesh:
    """Build a relief mesh placed at the sprite's measured watch coordinates.

    ``manifest['pixel_map']`` records the top-down frame centre and px/mm
    scale.  That maps every sprite crop directly into dial millimetres so the
    assembled scene preserves the layout of the reference photograph instead
    of eyeballed primitive coordinates.
    """
    sprites = manifest.get("sprites") or {}
    if sprite_key not in sprites:
        raise ReliefError(f"manifest has no sprite {sprite_key!r}")
    info = sprites[sprite_key]
    if base_dir:
        root = Path(base_dir)
    elif manifest_path:
        root = Path(manifest_path).resolve().parent
    else:
        raise ReliefError("reference_sprite_mesh needs base_dir or manifest_path")
    blob = (root / info["file"]).read_bytes()
    pixel_map = manifest.get("pixel_map") or {}
    ppm = float(pixel_map.get("pixels_per_mm") or 1.0)
    center = pixel_map.get("center_px") or [0, 0]
    x0, y0, x1, y1 = (float(value) for value in info["crop_px"])
    width_mm = (x1 - x0) / ppm * scale
    height_mm = (y1 - y0) / ppm * scale
    cx_mm = ((x0 + x1) / 2.0 - float(center[0])) / ppm * scale
    cy_mm = (float(center[1]) - (y0 + y1) / 2.0) / ppm * scale
    kwargs.setdefault("source", info["file"])
    kwargs.setdefault("note", (
        "visual-only alpha-cutout bas-relief derived from a masked, "
        "watermark-free public reference frame; no brand wordmark or logo is "
        "reproduced and no sculpture or gem certificate is claimed"))
    # Keep every relief inside the visible dial disc so a rectangular crop can
    # never reach into the rehaut ring.
    if "clip_disc" not in kwargs:
        # Local grid coordinates are already multiplied by ``scale`` while the
        # manifest radius is recorded at the reference size, so scale the clip
        # radius too; otherwise editing the dial diameter would crop the
        # relief inside the visible dial edge.
        clip_radius = (manifest_dial_radius(manifest) - 0.18) * scale
        placed_x = cx_mm + extra_offset_mm[0]
        placed_y = cy_mm + extra_offset_mm[1]
        kwargs["clip_disc"] = (-placed_x, -placed_y, clip_radius)
    mesh = relief_mesh(blob, name=name or sprite_key, width_mm=width_mm,
                       height_mm=height_mm, z=z, **kwargs)
    mesh.translated(cx_mm + extra_offset_mm[0], cy_mm + extra_offset_mm[1], 0.0)
    mesh.meta["reference_sprite"] = sprite_key
    mesh.meta["reference_source"] = str(
        ((manifest.get("source") or {}).get("url") or ""))[:240]
    mesh.meta["reference_frame"] = str(
        ((manifest.get("source") or {}).get("frame") or ""))[:160]
    return mesh


def manifest_dial_radius(manifest: dict,
                         default: float = 18.9952) -> float:
    value = (manifest.get("pixel_map") or {}).get("display_dial_radius_mm")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) and number > 0 else default
