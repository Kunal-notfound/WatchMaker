"""Honest STEP capability probe and export/re-import validation harness.

Importing a CAD package is not proof that this application can emit valid STEP.
``probe_step`` therefore reports ``available`` only after a real, minimal
box export/re-import round trip succeeds in-process.  Failures are reported as
unavailable with their reason; the build manifest continues to describe mesh
formats only unless this probe validates a backend.
"""

from __future__ import annotations

import importlib
import math
import tempfile
import traceback
from pathlib import Path
from typing import Any

KERNEL_SCHEMA_VERSION = 1
CANDIDATE_BACKENDS = ("build123d", "cadquery", "OCP")
MESH_FORMATS = ["STL", "OBJ", "glTF 2.0"]


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def cadquery_roundtrip(*, workdir: str | None = None) -> dict:
    """Export and re-import a known 10 x 8 x 2 mm solid with CadQuery."""
    try:
        cadquery = importlib.import_module("cadquery")
    except Exception as exc:  # noqa: BLE001 - optional dependency
        return {"validated": False, "backend": "cadquery",
                "reason": f"import failed: {type(exc).__name__}: {exc}"}
    try:
        with tempfile.TemporaryDirectory(prefix="watchcad-step-", dir=workdir) as tmp:
            path = Path(tmp) / "roundtrip.step"
            box = cadquery.Workplane("XY").box(10.0, 8.0, 2.0)
            cadquery.exporters.export(box, str(path))
            if not path.is_file() or path.stat().st_size == 0:
                return {"validated": False, "backend": "cadquery",
                        "reason": "export produced no STEP file"}
            imported = cadquery.importers.importStep(str(path))
            solids = imported.solids().vals()
            if len(solids) != 1:
                return {"validated": False, "backend": "cadquery",
                        "reason": f"re-import returned {len(solids)} solids"}
            bounds = solids[0].BoundingBox()
            volume = _finite(solids[0].Volume())
            lengths = [bounds.xlen, bounds.ylen, bounds.zlen]
            if any(_finite(value) is None for value in lengths):
                return {"validated": False, "backend": "cadquery",
                        "reason": "re-imported bounding box is not numeric"}
            expected = (10.0, 8.0, 2.0)
            dimension_error = max(abs(float(value) - want)
                                  for value, want in zip(lengths, expected))
            volume_error = abs(volume - 160.0) if volume is not None else math.inf
            if dimension_error > 1e-4 or volume_error > 1e-3:
                return {"validated": False, "backend": "cadquery",
                        "reason": "round-trip tolerance exceeded",
                        "dimensions_mm": [float(value) for value in lengths],
                        "volume_mm3": volume,
                        "dimension_error_mm": dimension_error,
                        "volume_error_mm3": volume_error}
            return {
                "validated": True,
                "backend": "cadquery",
                "step_bytes": path.stat().st_size,
                "dimensions_mm": [float(value) for value in lengths],
                "volume_mm3": volume,
                "dimension_error_mm": dimension_error,
                "volume_error_mm3": volume_error,
                "note": "validates the backend only; no WatchCAD part is exported",
            }
    except Exception as exc:  # noqa: BLE001 - an optional backend may fail anywhere
        return {
            "validated": False,
            "backend": "cadquery",
            "reason": f"round trip failed: {type(exc).__name__}: {exc}",
            "trace": traceback.format_exc(limit=4).splitlines()[-4:],
        }


def probe_step(*, workdir: str | None = None) -> dict:
    """Report STEP capability after an actual export/re-import validation."""
    backends = []
    for name in CANDIDATE_BACKENDS:
        try:
            module = importlib.import_module(name)
            backends.append({
                "name": name,
                "importable": True,
                "version": str(getattr(module, "__version__", "") or ""),
            })
        except Exception as exc:  # noqa: BLE001 - optional dependency
            backends.append({"name": name, "importable": False,
                             "reason": f"{type(exc).__name__}: {exc}"})
    roundtrip = cadquery_roundtrip(workdir=workdir) if any(
        item["name"] == "cadquery" and item["importable"] for item in backends
    ) else {
        "validated": False, "backend": "cadquery",
        "reason": "cadquery is not importable; no validated STEP harness ran",
    }
    available = bool(roundtrip.get("validated"))
    formats = list(MESH_FORMATS) + (["STEP"] if available else [])
    return {
        "schema_version": KERNEL_SCHEMA_VERSION,
        "kind": "kernel_capability",
        "status": "available" if available else "unavailable",
        "available": available,
        "backends": backends,
        "roundtrip": roundtrip,
        "formats": formats,
        "build_integration": False,
        "note": ("validated backend capability only; build.py does not emit STEP "
                 "until a WatchCAD-specific adapter is implemented"),
        "consequence": (None if available else
                        "packages contain mesh formats, not STEP B-reps"),
    }
