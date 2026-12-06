"""Honest STEP capability probe and export/re-import validation harness.

Importing a CAD package is not proof that this application can emit valid STEP.
``probe_step`` therefore reports external B-rep ``available`` only after a real,
minimal box export/re-import round trip succeeds in-process.  Separately, the
zero-dependency :mod:`watchcad.step_export` writer is always reported as a
*faceted* STEP capability: it emits planar ``FACETED_BREP`` / ``CLOSED_SHELL``
solids, but it is not a parametric B-rep and no external kernel validates it.
"""

from __future__ import annotations

import importlib
import math
import tempfile
import traceback
from pathlib import Path
from typing import Any

KERNEL_SCHEMA_VERSION = 2
CANDIDATE_BACKENDS = ("build123d", "cadquery", "OCP")
MESH_FORMATS = ["STL", "OBJ", "glTF 2.0", "STEP (faceted)"]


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
    """Report external B-rep and built-in faceted STEP capabilities.

    ``available`` refers only to the external round trip.  The built-in
    faceted writer is reported separately so a package may truthfully claim a
    STEP file while still making no parametric B-rep or external-kernel claim.
    """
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
    brep_probe: dict = {
        "validated": False,
        "validated_watchcad_part": False,
        "reason": "cadquery is not importable; no WatchCAD B-rep adapter ran",
    }
    if any(item["name"] == "cadquery" and item["importable"] for item in backends):
        try:
            from . import brep  # noqa: PLC0415 - optional heavy dependency
            brep_probe = brep.self_test(workdir=workdir)
        except Exception as exc:  # noqa: BLE001 - optional backend
            brep_probe = {
                "validated": False,
                "validated_watchcad_part": False,
                "reason": f"{type(exc).__name__}: {exc}",
            }
    build_integration = bool(
        brep_probe.get("validated") and brep_probe.get("validated_watchcad_part"))
    formats = list(MESH_FORMATS)
    if available:
        formats.append("STEP (B-rep AP214/AP242)")
    elif build_integration:
        formats.append("STEP")
    builtin_faceted = {
        "status": "available",
        "available": True,
        "writer": "watchcad.step_export.write_step",
        "reader": "watchcad.step_export.read_step_summary",
        "representation": "FACETED_BREP / CLOSED_SHELL (planar triangles)",
        "units": "mm",
        "parametric": False,
        "editable": False,
        "external_kernel_import": False,
        "validation": ("structural re-read of WatchCAD's own export; not a "
                       "third-party CAD kernel import"),
        "note": ("emits one PRODUCT per named part when the build has no external "
                 "B-rep backend; triangles are not an editable feature tree"),
    }
    return {
        "schema_version": KERNEL_SCHEMA_VERSION,
        "kind": "kernel_capability",
        "status": "available" if available else "unavailable",
        "available": available,
        "backends": backends,
        "roundtrip": roundtrip,
        "formats": formats,
        # This flag means "an external B-rep adapter is integrated and
        # validated for a real WatchCAD part", not merely "a CAD package
        # imports" or "the faceted writer exists".
        "build_integration": build_integration,
        "external_build_integration": build_integration,
        "brep": brep_probe,
        "builtin_faceted": builtin_faceted,
        "faceted_build_integration": True,
        "note": ("the B-rep self-test builds a WatchCAD part from typed features "
                 "(tube + gear + boolean pocket), exports AP214 and AP242, and "
                 "re-imports both with OpenCascade"
                 if build_integration else
                 "external B-rep capability is not validated for a WatchCAD "
                 "part; the built-in writer separately emits faceted STEP after "
                 "a structural re-read of its own bytes"),
        "consequence": (
            "editable analytic B-rep STEP is available for WatchCAD parts and "
            "was re-imported as valid solids; faceted STEP remains available as "
            "an explicit fallback"
            if build_integration else
            "faceted STEP is available, but no external kernel validated a "
            "WatchCAD part and there is no parametric B-rep/editability claim"
            if not available else
            "external B-rep capability is validated for a test box only; it is "
            "not a WatchCAD part export"
        ),
    }
