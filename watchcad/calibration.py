"""Image calibration and deterministic feature extraction.

The implementation is standard-library only.  Real pixel decoding is available
for simple netpbm rasters without dependencies; PNG/JPEG/WebP decoding uses Pillow
only when it happens to be installed and is never a hard requirement.  Callers
can also pass an explicit grayscale raster, which is what the synthetic tests
use.

All dimensions produced here are evidence with uncertainty.  A perspective
calibration may support approximate comparison but is explicitly marked invalid
as a linear orthographic scale.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

from .measurements import (
    STATUS_IMAGE,
    from_calibration,
    make_measurement,
    new_measurement_id,
)

CALIBRATION_SCHEMA_VERSION = 1
# Asset ingestion accepts a wider set of MIME types than image analysis: raw
# meshes, models and documents are stored as evidence without being decoded.
# The specific format is validated by the ingestion route, not here.
DATA_URL_RE = re.compile(
    r"^data:([A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+);base64,([A-Za-z0-9+/=]+)$",
    re.I,
)


class CalibrationError(ValueError):
    """Raised for impossible calibrations or undecodable rasters."""


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def new_calibration_id(prefix: str = "cal") -> str:
    import uuid
    return prefix + "_" + uuid.uuid4().hex[:12]


def decode_data_url(data_url: str) -> tuple[bytes, str]:
    match = DATA_URL_RE.match(str(data_url or "").strip())
    if not match:
        raise CalibrationError("unsupported data URL")
    mime = match.group(1).lower()
    try:
        blob = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CalibrationError("invalid base64 payload") from exc
    return blob, mime


def encode_data_url(blob: bytes, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode(blob).decode("ascii")


# ---------------------------------------------------------------------------
# Small linear algebra helpers
# ---------------------------------------------------------------------------
def solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting."""
    size = len(vector)
    if len(matrix) != size or any(len(row) != size for row in matrix):
        raise CalibrationError("linear system has the wrong shape")
    augmented = [list(map(float, row)) + [float(value)]
                 for row, value in zip(matrix, vector)]
    for column in range(size):
        pivot = max(range(column, size),
                    key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-12:
            raise CalibrationError("singular linear system")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        for index in range(column, size + 1):
            augmented[column][index] /= divisor
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            if factor == 0:
                continue
            for index in range(column, size + 1):
                augmented[row][index] -= factor * augmented[column][index]
    return [augmented[row][size] for row in range(size)]


def least_squares(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Solve an overdetermined system through normal equations."""
    if len(matrix) != len(vector) or not matrix:
        raise CalibrationError("invalid least-squares system")
    columns = len(matrix[0])
    if any(len(row) != columns for row in matrix):
        raise CalibrationError("least-squares rows have inconsistent widths")
    normal = [[sum(row[i] * row[j] for row in matrix)
               for j in range(columns)] for i in range(columns)]
    projected = [sum(row[i] * value for row, value in zip(matrix, vector))
                 for i in range(columns)]
    return solve_linear(normal, projected)


def _matmul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(len(b))) for j in range(len(b[0]))]
            for i in range(len(a))]


def _invert3(matrix: list[list[float]]) -> list[list[float]]:
    if len(matrix) != 3 or any(len(row) != 3 for row in matrix):
        raise CalibrationError("3x3 matrix required")
    (a, b, c), (d, e, f), (g, h, i) = matrix
    minor_a = e * i - f * h
    minor_b = -(d * i - f * g)
    minor_c = d * h - e * g
    determinant = a * minor_a + b * minor_b + c * minor_c
    if abs(determinant) < 1e-15:
        raise CalibrationError("singular homography")
    cofactors = [
        [minor_a, -(b * i - c * h), b * f - c * e],
        [minor_b, a * i - c * g, -(a * f - c * d)],
        [minor_c, -(a * h - b * g), a * e - b * d],
    ]
    return [[cofactors[row][col] / determinant for col in range(3)]
            for row in range(3)]


def _normalise_points(points: list[tuple[float, float]]):
    if len(points) < 2:
        raise CalibrationError("at least two points are required")
    cx = sum(x for x, _ in points) / len(points)
    cy = sum(y for _, y in points) / len(points)
    mean_distance = sum(math.hypot(x - cx, y - cy) for x, y in points) / len(points)
    scale = math.sqrt(2) / mean_distance if mean_distance > 1e-12 else 1.0
    transform = [[scale, 0.0, -scale * cx],
                 [0.0, scale, -scale * cy],
                 [0.0, 0.0, 1.0]]
    moved = [(scale * (x - cx), scale * (y - cy)) for x, y in points]
    return moved, transform


# ---------------------------------------------------------------------------
# Calibration records
# ---------------------------------------------------------------------------
@dataclass
class Homography:
    """A 3x3 plane-to-image projective transform."""

    matrix: list[list[float]]
    id: str = field(default_factory=lambda: new_calibration_id("homo"))
    reference_id: str = ""
    plane_units: str = "mm"
    image_units: str = "px"
    rms_error: float | None = None
    method: str = "normalised DLT, four point correspondences"
    confidence: float = 0.0
    created_at: float = field(default_factory=lambda: round(time.time(), 3))

    def __post_init__(self) -> None:
        if len(self.matrix) != 3 or any(len(row) != 3 for row in self.matrix):
            raise CalibrationError("homography must be 3x3")
        self.confidence = max(0.0, min(1.0, float(self.confidence or 0.0)))

    def map_point(self, point: tuple[float, float]) -> tuple[float, float]:
        x, y = float(point[0]), float(point[1])
        rows = self.matrix
        denominator = rows[2][0] * x + rows[2][1] * y + rows[2][2]
        if abs(denominator) < 1e-15:
            raise CalibrationError("point maps to infinity")
        return (
            (rows[0][0] * x + rows[0][1] * y + rows[0][2]) / denominator,
            (rows[1][0] * x + rows[1][1] * y + rows[1][2]) / denominator,
        )

    def map_points(self, points: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
        return [self.map_point(point) for point in points]

    def inverse(self) -> "Homography":
        inverse = _invert3(self.matrix)
        return Homography(
            matrix=inverse, id=new_calibration_id("homo"),
            reference_id=self.reference_id, plane_units=self.image_units,
            image_units=self.plane_units, rms_error=self.rms_error,
            method=self.method + " (inverse)", confidence=self.confidence,
        )

    def to_dict(self) -> dict:
        return {
            "schema_version": CALIBRATION_SCHEMA_VERSION,
            "type": "homography",
            "id": self.id,
            "reference_id": self.reference_id,
            "matrix": [list(row) for row in self.matrix],
            "plane_units": self.plane_units,
            "image_units": self.image_units,
            "rms_error": self.rms_error,
            "method": self.method,
            "confidence": self.confidence,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Homography":
        return cls(
            matrix=data.get("matrix") or [],
            id=str(data.get("id") or new_calibration_id("homo")),
            reference_id=str(data.get("reference_id") or ""),
            plane_units=str(data.get("plane_units") or "mm"),
            image_units=str(data.get("image_units") or "px"),
            rms_error=data.get("rms_error"),
            method=str(data.get("method") or "stored homography"),
            confidence=float(data.get("confidence") or 0.0),
            created_at=float(data.get("created_at") or round(time.time(), 3)),
        )


@dataclass
class ScaleCalibration:
    """A known length measured in image pixels."""

    id: str
    reference_id: str
    known_length_mm: float
    pixel_length: float
    known_uncertainty_mm: float = 0.0
    pixel_uncertainty_px: float = 0.5
    projection: str = "unknown"
    view: str = "other"
    method: str = "known dimension over pixel span"
    confidence: float = 0.0
    notes: str = ""
    created_at: float = field(default_factory=lambda: round(time.time(), 3))

    def __post_init__(self) -> None:
        self.known_length_mm = _finite(self.known_length_mm) or 0.0
        self.pixel_length = _finite(self.pixel_length) or 0.0
        if self.known_length_mm <= 0 or self.pixel_length <= 0:
            raise CalibrationError("known length and pixel span must be positive")
        self.known_uncertainty_mm = max(0.0, _finite(self.known_uncertainty_mm) or 0.0)
        self.pixel_uncertainty_px = max(0.0, _finite(self.pixel_uncertainty_px) or 0.0)
        self.confidence = max(0.0, min(1.0, float(self.confidence or 0.0)))

    @property
    def scale_mm_per_px(self) -> float:
        return self.known_length_mm / self.pixel_length

    @property
    def uncertainty_mm_per_px(self) -> float:
        known_ratio = self.known_uncertainty_mm / self.known_length_mm
        pixel_ratio = self.pixel_uncertainty_px / self.pixel_length
        return self.scale_mm_per_px * math.hypot(known_ratio, pixel_ratio)

    @property
    def linear_scale_valid(self) -> bool:
        return self.projection == "orthographic"

    def to_dict(self) -> dict:
        return {
            "schema_version": CALIBRATION_SCHEMA_VERSION,
            "type": "scale",
            "id": self.id,
            "reference_id": self.reference_id,
            "known_length_mm": self.known_length_mm,
            "pixel_length": self.pixel_length,
            "known_uncertainty_mm": self.known_uncertainty_mm,
            "pixel_uncertainty_px": self.pixel_uncertainty_px,
            "projection": self.projection,
            "view": self.view,
            "method": self.method,
            "confidence": self.confidence,
            "scale_mm_per_px": self.scale_mm_per_px,
            "uncertainty_mm_per_px": self.uncertainty_mm_per_px,
            "linear_scale_valid": self.linear_scale_valid,
            "notes": self.notes,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ScaleCalibration":
        return cls(
            id=str(data.get("id") or new_calibration_id("cal")),
            reference_id=str(data.get("reference_id") or ""),
            known_length_mm=data.get("known_length_mm", 0),
            pixel_length=data.get("pixel_length", 0),
            known_uncertainty_mm=data.get("known_uncertainty_mm", 0),
            pixel_uncertainty_px=data.get("pixel_uncertainty_px", 0.5),
            projection=str(data.get("projection") or "unknown"),
            view=str(data.get("view") or "other"),
            method=str(data.get("method") or "known dimension over pixel span"),
            confidence=float(data.get("confidence") or 0.0),
            notes=str(data.get("notes") or ""),
            created_at=float(data.get("created_at") or round(time.time(), 3)),
        )


def calibrate_scale(known_length_mm: float, pixel_length: float, *,
                    known_uncertainty_mm: float = 0.0,
                    pixel_uncertainty_px: float = 0.5,
                    reference_id: str = "", projection: str = "unknown",
                    view: str = "other", method: str = "known dimension over pixel span",
                    notes: str = "", confidence: float | None = None,
                    calibration_id: str | None = None) -> ScaleCalibration:
    calibration = ScaleCalibration(
        id=calibration_id or new_calibration_id("cal"),
        reference_id=str(reference_id), known_length_mm=known_length_mm,
        pixel_length=pixel_length,
        known_uncertainty_mm=known_uncertainty_mm,
        pixel_uncertainty_px=pixel_uncertainty_px,
        projection=str(projection), view=str(view), method=method,
        notes=notes,
    )
    relative = (calibration.known_uncertainty_mm / calibration.known_length_mm
                + calibration.pixel_uncertainty_px / calibration.pixel_length)
    confidence = 0.95 / (1.0 + 12.0 * relative)
    if projection != "orthographic":
        confidence = min(confidence, 0.35)
        notes = (notes + "; " if notes else "") + (
            "perspective/unknown projection: linear pixel scale is approximate "
            "and not valid as orthographic engineering calibration")
    if confidence is not None:
        confidence = max(0.0, min(1.0, float(confidence)))
    calibration.confidence = max(0.0, min(0.95, confidence))
    calibration.notes = notes
    return calibration


def fit_homography(plane_points: list[tuple[float, float]],
                   image_points: list[tuple[float, float]], *,
                   reference_id: str = "", confidence: float = 0.0) -> Homography:
    """Fit plane(mm) -> image(px) from at least four correspondences."""
    if len(plane_points) != len(image_points) or len(plane_points) < 4:
        raise CalibrationError("four matching point pairs are required")
    source = [(float(x), float(y)) for x, y in plane_points]
    target = [(float(x), float(y)) for x, y in image_points]
    normal_source, transform_source = _normalise_points(source)
    normal_target, transform_target = _normalise_points(target)
    matrix: list[list[float]] = []
    vector: list[float] = []
    for (x, y), (u, v) in zip(normal_source, normal_target):
        matrix.append([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y])
        vector.append(u)
        matrix.append([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y])
        vector.append(v)
    solution = solve_linear(matrix, vector)
    normalised = [
        [solution[0], solution[1], solution[2]],
        [solution[3], solution[4], solution[5]],
        [solution[6], solution[7], 1.0],
    ]
    matrix = _matmul(_invert3(transform_target), _matmul(normalised, transform_source))
    normaliser = matrix[2][2]
    if abs(normaliser) < 1e-15:
        raise CalibrationError("degenerate homography")
    matrix = [[value / normaliser for value in row] for row in matrix]
    result = Homography(matrix=matrix, reference_id=reference_id,
                        confidence=confidence)
    errors = [math.dist(result.map_point(p), q) for p, q in zip(source, target)]
    result.rms_error = math.sqrt(sum(error * error for error in errors) / len(errors))
    return result


def orientation_from_homography(homography: Homography) -> dict:
    """Conservative orientation hint; perspective varies across the plane."""
    origin = homography.map_point((0.0, 0.0))
    x_axis = homography.map_point((1.0, 0.0))
    y_axis = homography.map_point((0.0, 1.0))
    dx = (x_axis[0] - origin[0], x_axis[1] - origin[1])
    dy = (y_axis[0] - origin[0], y_axis[1] - origin[1])
    rotation = math.degrees(math.atan2(dx[1], dx[0]))
    perpendicular_error = abs((dx[0] * dy[0] + dx[1] * dy[1])
                              / (math.hypot(*dx) * math.hypot(*dy) or 1.0))
    return {
        "method": "homography local axis directions at plane origin",
        "rotation_deg": rotation,
        "x_axis_px_per_mm": math.hypot(*dx),
        "y_axis_px_per_mm": math.hypot(*dy),
        "axis_orthogonality_error": perpendicular_error,
        "confidence": min(homography.confidence, 0.60),
        "limitation": "local hint only; perspective distortion varies by position",
    }


# ---------------------------------------------------------------------------
# Grayscale raster and deterministic feature extraction
# ---------------------------------------------------------------------------
@dataclass
class GrayImage:
    width: int
    height: int
    values: list[int]

    def __post_init__(self) -> None:
        self.width, self.height = int(self.width), int(self.height)
        if self.width <= 0 or self.height <= 0:
            raise CalibrationError("image dimensions must be positive")
        if len(self.values) != self.width * self.height:
            raise CalibrationError(
                f"expected {self.width * self.height} grayscale samples, "
                f"got {len(self.values)}")
        self.values = [max(0, min(255, int(value))) for value in self.values]

    def at(self, x: int, y: int) -> int:
        return self.values[y * self.width + x]

    @classmethod
    def from_rows(cls, rows: list[list[int]]) -> "GrayImage":
        if not rows or not rows[0]:
            raise CalibrationError("raster is empty")
        width = len(rows[0])
        if any(len(row) != width for row in rows):
            raise CalibrationError("raster rows have inconsistent widths")
        return cls(width, len(rows), [value for row in rows for value in row])

    @classmethod
    def from_data_url(cls, data_url: str) -> "GrayImage":
        blob, mime = decode_data_url(data_url)
        if mime in ("image/x-netpbm", "image/x-pgm", "image/x-ppm",
                    "image/pgm", "image/ppm"):
            return cls._from_netpbm(blob)
        if mime in ("image/x-watchcad-gray", "image/x-watchcad-grayscale"):
            header, _, payload = blob.partition(b"\n")
            parts = header.decode("ascii", "replace").split()
            if len(parts) != 2:
                raise CalibrationError("invalid explicit grayscale raster")
            return cls(int(parts[0]), int(parts[1]), list(payload))
        try:
            from PIL import Image  # type: ignore  # optional, not a dependency
        except ImportError as exc:
            raise CalibrationError(
                "decoding this image format requires an optional decoder; "
                "supply an explicit grayscale raster or a PGM/PPM data URL") from exc
        import io
        with Image.open(io.BytesIO(blob)) as image:
            gray = image.convert("L")
            return cls(gray.width, gray.height, list(gray.getdata()))

    @classmethod
    def _from_netpbm(cls, blob: bytes) -> "GrayImage":
        tokens: list[bytes] = []
        index = 0
        while len(tokens) < 4 and index < len(blob):
            if blob[index:index + 1].isspace():
                index += 1
                continue
            start = index
            while index < len(blob) and not blob[index:index + 1].isspace():
                index += 1
            tokens.append(blob[start:index])
        if len(tokens) < 4:
            raise CalibrationError("invalid netpbm raster")
        magic, width, height, maximum = (tokens[0], int(tokens[1]),
                                         int(tokens[2]), int(tokens[3]))
        if maximum <= 0:
            raise CalibrationError("invalid netpbm maximum value")
        index += 1  # one whitespace byte after the header
        if magic == b"P5":
            needed = width * height
            if len(blob) - index < needed:
                raise CalibrationError("truncated PGM raster")
            scale = 255 / maximum if maximum != 255 else 1
            values = [min(255, int(blob[index + i] * scale)) for i in range(needed)]
            return cls(width, height, values)
        if magic == b"P6":
            needed = width * height * 3
            if len(blob) - index < needed:
                raise CalibrationError("truncated PPM raster")
            values = []
            for offset in range(0, needed, 3):
                red, green, blue = blob[index + offset:index + offset + 3]
                values.append(int(0.299 * red + 0.587 * green + 0.114 * blue))
            return cls(width, height, values)
        raise CalibrationError("only binary PGM/PPM netpbm rasters are supported")


def sobel_edges(image: GrayImage) -> list[float]:
    """Deterministic Sobel magnitude, zero on the one-pixel border."""
    width, height = image.width, image.height
    magnitudes = [0.0] * (width * height)
    for y in range(1, height - 1):
        for x in range(1, width - 1):
            top_left = image.at(x - 1, y - 1)
            top = image.at(x, y - 1)
            top_right = image.at(x + 1, y - 1)
            left = image.at(x - 1, y)
            right = image.at(x + 1, y)
            bottom_left = image.at(x - 1, y + 1)
            bottom = image.at(x, y + 1)
            bottom_right = image.at(x + 1, y + 1)
            gx = (-top_left + top_right - 2 * left + 2 * right
                  - bottom_left + bottom_right)
            gy = (-top_left - 2 * top - top_right + bottom_left
                  + 2 * bottom + bottom_right)
            magnitudes[y * width + x] = math.hypot(gx, gy)
    return magnitudes


def _quantile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * max(0.0, min(1.0, fraction))
    lower = int(position)
    upper = min(len(ordered) - 1, lower + 1)
    blend = position - lower
    return ordered[lower] * (1 - blend) + ordered[upper] * blend


def edge_mask(edges: list[float], *, quantile: float = 0.86,
              minimum: float = 20.0) -> tuple[list[bool], float]:
    threshold = max(minimum, _quantile([value for value in edges if value > 0], quantile))
    return [value >= threshold for value in edges], threshold


def connected_components(mask: list[bool], width: int, height: int,
                         *, min_area: int = 4) -> list[dict]:
    """8-connected edge components with bounded point sampling."""
    seen = [False] * len(mask)
    components: list[dict] = []
    for start in range(len(mask)):
        if not mask[start] or seen[start]:
            continue
        stack = [start]
        seen[start] = True
        points: list[tuple[int, int]] = []
        while stack:
            index = stack.pop()
            x, y = index % width, index // width
            points.append((x, y))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nx, ny = x + dx, y + dy
                    if not (0 <= nx < width and 0 <= ny < height):
                        continue
                    neighbour = ny * width + nx
                    if mask[neighbour] and not seen[neighbour]:
                        seen[neighbour] = True
                        stack.append(neighbour)
        if len(points) < max(1, min_area):
            continue
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        components.append({
            "area": len(points),
            "bounds_px": [min(xs), min(ys), max(xs), max(ys)],
            "centroid_px": [sum(xs) / len(xs), sum(ys) / len(ys)],
            "points": points,
        })
    components.sort(key=lambda item: (-item["area"], item["bounds_px"][1],
                                      item["bounds_px"][0]))
    return components


def fit_line(points: list[tuple[float, float]]) -> dict:
    if len(points) < 2:
        raise CalibrationError("a line needs at least two points")
    cx = sum(x for x, _ in points) / len(points)
    cy = sum(y for _, y in points) / len(points)
    sxx = sum((x - cx) ** 2 for x, _ in points)
    syy = sum((y - cy) ** 2 for _, y in points)
    sxy = sum((x - cx) * (y - cy) for x, y in points)
    theta = 0.5 * math.atan2(2 * sxy, sxx - syy)
    direction = (math.cos(theta), math.sin(theta))
    normal = (-direction[1], direction[0])
    distances = [((x - cx) * normal[0] + (y - cy) * normal[1])
                 for x, y in points]
    rms = math.sqrt(sum(value * value for value in distances) / len(distances))
    length = max(math.hypot(x - cx, y - cy) for x, y in points) * 2
    return {
        "type": "line", "point_px": [cx, cy], "direction": list(direction),
        "angle_deg": math.degrees(theta) % 180.0,
        "length_px": length, "fit_rms_px": rms, "points": len(points),
    }


def fit_circle(points: list[tuple[float, float]]) -> dict:
    if len(points) < 3:
        raise CalibrationError("a circle needs at least three points")
    matrix: list[list[float]] = []
    vector: list[float] = []
    for x, y in points:
        matrix.append([x, y, 1.0])
        vector.append(-(x * x + y * y))
    solution = least_squares(matrix, vector)
    cx, cy, constant = -solution[0] / 2, -solution[1] / 2, solution[2]
    radius_squared = cx * cx + cy * cy - constant
    if radius_squared <= 0:
        raise CalibrationError("degenerate circle fit")
    radius = math.sqrt(radius_squared)
    errors = [abs(math.hypot(x - cx, y - cy) - radius) for x, y in points]
    return {
        "type": "circle", "centre_px": [cx, cy], "radius_px": radius,
        "fit_rms_px": math.sqrt(sum(error * error for error in errors) / len(errors)),
        "points": len(points),
    }


def fit_ellipse(points: list[tuple[float, float]]) -> dict:
    """Direct least-squares ellipse fit in mean-centred coordinates."""
    if len(points) < 5:
        raise CalibrationError("an ellipse needs at least five points")
    cx = sum(x for x, _ in points) / len(points)
    cy = sum(y for _, y in points) / len(points)
    matrix: list[list[float]] = []
    vector: list[float] = []
    for raw_x, raw_y in points:
        x, y = raw_x - cx, raw_y - cy
        # a(x^2-y^2) + bxy + dx + ey + f = -y^2, with c = 1-a.
        matrix.append([x * x - y * y, x * y, x, y, 1.0])
        vector.append(-y * y)
    a, b, d, e, f = least_squares(matrix, vector)
    c = 1.0 - a
    linear = [d / 2, e / 2]
    quadratic = [[a, b / 2], [b / 2, c]]
    determinant = quadratic[0][0] * quadratic[1][1] - quadratic[0][1] ** 2
    if abs(determinant) < 1e-12:
        raise CalibrationError("degenerate conic fit")
    inverse = [[quadratic[1][1] / determinant, -quadratic[0][1] / determinant],
               [-quadratic[1][0] / determinant, quadratic[0][0] / determinant]]
    centre_shift = [-inverse[0][0] * linear[0] - inverse[0][1] * linear[1],
                    -inverse[1][0] * linear[0] - inverse[1][1] * linear[1]]
    centre = (cx + centre_shift[0], cy + centre_shift[1])
    constant = f + linear[0] * centre_shift[0] + linear[1] * centre_shift[1]
    trace = a + c
    discriminant = math.sqrt(max(0.0, (a - c) ** 2 + b * b))
    lambda1 = (trace + discriminant) / 2
    lambda2 = (trace - discriminant) / 2
    if lambda1 <= 0 or lambda2 <= 0 or constant >= 0:
        raise CalibrationError("fitted conic is not an ellipse")
    major = math.sqrt(-constant / min(lambda1, lambda2))
    minor = math.sqrt(-constant / max(lambda1, lambda2))
    rotation = 0.5 * math.atan2(b, a - c)
    # ``rotation`` above is the eigenvector for the larger eigenvalue; the
    # major axis belongs to the smaller eigenvalue.
    if lambda1 > lambda2:
        rotation += math.pi / 2
    return {
        "type": "ellipse", "centre_px": list(centre),
        "major_radius_px": major, "minor_radius_px": minor,
        "rotation_deg": math.degrees(rotation) % 180.0,
        "points": len(points),
    }


def detect_features(image: GrayImage, *, quantile: float = 0.86,
                    minimum_edge: float = 20.0, min_area: int = 4,
                    max_features: int = 24) -> dict:
    """Extract edge components and fit simple geometric features.

    This is a deterministic raster heuristic, not a metrology algorithm.  Every
    returned feature carries its fit residual and the report states its limits.
    """
    edges = sobel_edges(image)
    mask, threshold = edge_mask(edges, quantile=quantile, minimum=minimum_edge)
    components = connected_components(mask, image.width, image.height,
                                      min_area=min_area)
    features: list[dict] = []
    for component in components[:max_features]:
        points = component["points"]
        bounds = component["bounds_px"]
        width = bounds[2] - bounds[0] + 1
        height = bounds[3] - bounds[1] + 1
        aspect = max(width, height) / max(1, min(width, height))
        fitted = None
        if len(points) >= 5 and aspect <= 2.5:
            try:
                fitted = fit_ellipse(points)
            except CalibrationError:
                fitted = None
        if fitted is None and len(points) >= 3 and aspect <= 1.6:
            try:
                fitted = fit_circle(points)
            except CalibrationError:
                fitted = None
        if fitted is None:
            try:
                fitted = fit_line(points)
            except CalibrationError:
                continue
        fitted.update({
            "id": f"feat_{len(features) + 1:03d}",
            "area_px": component["area"],
            "bounds_px": bounds,
            "centroid_px": component["centroid_px"],
        })
        features.append(fitted)
    summaries = [{key: value for key, value in component.items() if key != "points"}
                 for component in components[:max_features]]
    return {
        "schema_version": CALIBRATION_SCHEMA_VERSION,
        "width": image.width,
        "height": image.height,
        "edge_threshold": threshold,
        "edge_pixels": sum(mask),
        "components": summaries,
        "features": features,
        "limitations": [
            "Deterministic Sobel/connected-component heuristic, not sub-pixel metrology.",
            "Lighting, focus, occlusion and compression can create or merge edges.",
            "Pixel distances need a projection-appropriate calibration before interpretation.",
            "Perspective photographs are not orthographic engineering drawings.",
        ],
    }


def analyse_image(image: GrayImage, *, calibration: dict | None = None) -> dict:
    report = detect_features(image)
    if calibration:
        homography = calibration.get("homography") if isinstance(calibration, dict) else None
        if homography:
            inverse = Homography.from_dict(homography).inverse()
            calibrated = []
            for feature in report["features"]:
                point = feature.get("centre_px") or feature.get("point_px")
                if point:
                    mapped = inverse.map_point((float(point[0]), float(point[1])))
                    calibrated.append({
                        "feature_id": feature["id"],
                        "point_mm": list(mapped),
                    })
            report["calibrated_feature_points"] = calibrated
            report["orientation_hint"] = orientation_from_homography(
                Homography.from_dict(homography))
        elif calibration.get("type") == "scale":
            report["calibrated_feature_points"] = []
            report["orientation_hint"] = None
        else:
            report["calibrated_feature_points"] = []
            report["orientation_hint"] = None
    else:
        report["calibrated_feature_points"] = []
        report["orientation_hint"] = None
    return report


def measurement_from_feature(feature: dict, pixel_length: float, calibration: dict,
                             target: str, **kwargs) -> dict:
    """Build a non-exact image measurement from a fitted feature length."""
    measurement = from_calibration(
        pixel_length, calibration, target,
        pixel_uncertainty_px=float(feature.get("fit_rms_px", 0.5) or 0.5) + 0.5,
        method=f"calibrated image feature: {feature.get('type', 'unknown')}",
        **kwargs,
    )
    payload = measurement.to_dict()
    payload["feature_id"] = feature.get("id", "")
    return payload


def known_dimension_uncertainty(known_value: float, *, relative: float = 0.0,
                                absolute_mm: float = 0.0) -> dict:
    value = abs(float(known_value))
    delta = max(value * abs(float(relative)), abs(float(absolute_mm)))
    return {"plus_minus_mm": delta, "coverage": "documented tolerance"}


def documented_measurement(target: str, value: float, *, source: str,
                           uncertainty: dict | None = None, note: str = "") -> dict:
    return make_measurement(
        target, value, status="documented",
        method="manufacturer technical documentation", confidence=0.95,
        uncertainty=uncertainty or {},
        provenance={"class": "manufacturer_document", "source": source,
                    "note": note},
        note=note).to_dict()


def asset_fingerprint(blob: bytes) -> dict:
    return {
        "sha256": hashlib.sha256(blob).hexdigest(),
        "size_bytes": len(blob),
    }
