"""Build orchestrator.

One call turns a spec into a complete package directory:

    spec.json / spec.md          source of truth and a readable copy
    model.stl/.obj/.gltf/.glb    assembly meshes (glTF 2.0 with normals)
    model.step                   genuine B-rep STEP when CadQuery/OCP is available
    model.faceted.step           faceted triangle STEP fallback (AP214, mm)
    parts/<part>.stl             individual parts
    parts/<part>.step            per-part B-rep STEP (faceted fallback)
    drawings/*.svg .dxf .pdf     front, section, train, notes
    bom.csv / bom.md             bill of materials
    assembly.md, test_plan.md    shop documents
    dfm.md, verification.md      honest engineering reports
    manifest.json                sha256 of every file

The build is deterministic: the output depends only on the solved spec.  A
matching checksum in an existing manifest short-circuits the rebuild.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field

from . import brep, exporters, mesh as M, step_export
from .drawing import write_drawings
from .parts import build_scene
from .schema import Spec
from .solver import solve
from .verify import summary, verify

MAX_PER_PART_STEP_PARTS = 64
MAX_PER_PART_STEP_TRIANGLES = 200_000


@dataclass
class BuildResult:
    root: str
    spec: Spec
    scene: dict
    checks: list[dict]
    summary: dict
    files: list[str] = field(default_factory=list)
    reused: bool = False
    manifest: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "name": self.spec.get("meta.name"),
            "checksum": self.spec.get("derived.checksum"),
            "reused": self.reused,
            "files": [os.path.relpath(f, self.root) for f in self.files if os.path.isfile(f)],
            "summary": self.summary,
            "geometry": {
                "parts": len(self.scene.get("parts", [])),
                "triangles": self.scene.get("triangles", 0),
                "mass_g": self.scene.get("mass_g", 0),
                "bounds": self.scene.get("bounds", {}),
            },
            "manifest": self.manifest,
        }


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "watch").lower()).strip("-")
    return slug or "watch"


def _step_validation_payload(summary: dict | None) -> dict:
    """Keep the manifest/status summary compact enough to read."""
    if not summary:
        return {"status": "not_run"}
    keys = ("valid", "schema_family", "units", "product_count",
            "solid_brep_count", "surface_model_count", "closed_shell_count",
            "open_shell_count", "face_count", "edge_count", "vertex_count",
            "bounds_mm", "closed_shell_consistent", "open_boundary_edge_count",
            "errors", "warnings")
    payload = {key: summary.get(key) for key in keys}
    payload.update({
        "kind": "structural_re_read",
        "reader": "watchcad.step_export.read_step_summary",
        "external_kernel_import": False,
        "note": summary.get("reader_note"),
    })
    return payload


def step_status(*, step_export: dict | None = None,
                per_part_step: dict | None = None,
                brep_report: dict | None = None) -> dict:
    """Report B-rep and built-in faceted STEP capabilities honestly.

    ``status`` is ``available`` only when the CadQuery/OpenCascade B-rep path
    actually wrote a WatchCAD assembly and re-imported it as valid solids.
    The faceted triangle writer remains separately reported: it is a valid
    exchange file, but it is not a parametric B-rep and must never be presented
    as editable CAD.
    """
    available = []
    for module in ("build123d", "cadquery", "OCP"):
        try:
            __import__(module)
            available.append(module)
        except Exception:
            pass

    builtin = {
        "status": "available",
        "writer": "watchcad.step_export.write_step",
        "representation": "FACETED_BREP / CLOSED_SHELL (planar triangles)",
        "units": "mm",
        "parametric": False,
        "editable": False,
        "validation": {
            "kind": "structural re-read of our own export",
            "reader": "watchcad.step_export.read_step_summary",
            "external_kernel_import": False,
        },
        "note": ("Built-in faceted STEP is available without OpenCascade. "
                 "It is NOT a parametric B-rep, feature tree, or editable CAD "
                 "model; no external CAD kernel validated these solids."),
        "export": step_export or {"emitted": False, "reason": "not requested"},
    }
    per_part = per_part_step or {
        "emitted": False,
        "reason": "per-part STEP was not requested",
    }
    report = brep_report or {"emitted": False,
                             "reason": "the B-rep export was not requested"}
    brep_ok = bool(report.get("emitted") and report.get("validated_watchcad_part"))
    validation = report.get("validation") or {}
    external = {
        "status": "available" if brep_ok else "unavailable",
        "backend": report.get("backend") or (available[0] if available else ""),
        "validated_watchcad_part": brep_ok,
        "schema": report.get("schema"),
        "part_count": report.get("part_count", 0),
        "methods": report.get("methods") or {},
        "bounding_box_fallbacks": report.get("bounding_box_fallbacks", 0),
        "validation": validation,
        "writer": "watchcad.brep.write_step",
        "reader": "watchcad.brep.read_step",
        "note": ("analytic solids built with CadQuery/OpenCascade and re-imported "
                 "by the same kernel" if brep_ok else
                 report.get("error") or report.get("reason") or
                 "the B-rep path did not validate a WatchCAD assembly"),
    }
    if brep_ok:
        formats = ["STL", "OBJ", "glTF 2.0",
                   f"STEP (B-rep {report.get('schema') or 'AP214'})",
                   "STEP (faceted fallback)"]
        return {
            "status": "available",
            "backend": report.get("backend") or "cadquery",
            "note": ("model.step and parts/*.step are genuine analytic B-rep "
                     "solids; model.faceted.step keeps the triangle export"),
            "formats": formats,
            "external_brep": external,
            "brep": report,
            "builtin_faceted": builtin,
            "per_part_step": per_part,
            "consequence": ("editable analytic B-rep STEP is available and was "
                            "re-imported as valid solids; no manufacturing "
                            "tolerance or feature-history certification is implied"),
        }
    formats = ["STL", "OBJ", "glTF 2.0", "STEP (faceted)"]
    return {
        "status": "unavailable",
        "reason": ("no validated B-rep WatchCAD assembly was produced; the "
                   "faceted writer is the available STEP path"),
        "install": "pip install cadquery  (optional, needs OpenCascade)",
        "formats": formats,
        "external_brep": external,
        "brep": report,
        "builtin_faceted": builtin,
        "per_part_step": per_part,
        "consequence": ("the package contains meshes plus a built-in faceted STEP "
                        "file; this is not a parametric B-rep or editable model"),
    }


def prepare(spec: Spec) -> tuple[Spec, dict, list[dict]]:
    solved, _ = solve(spec)
    scene = build_scene(solved)
    checks = verify(solved, scene)
    return solved, scene, checks


def build(spec: Spec, out_dir: str | None = None, name: str | None = None,
          per_part: bool = True, force: bool = False,
          scene: dict | None = None, checks: list[dict] | None = None) -> BuildResult:
    solved = spec
    if not solved.get("derived.stack"):
        solved, _ = solve(solved)
    if scene is None:
        scene = build_scene(solved)
    if checks is None:
        checks = verify(solved, scene)
    check_summary = summary(checks)
    checksum = solved.get("derived.checksum", "")
    slug = slugify(name or solved.get("meta.name") or "watch")
    root = os.path.abspath(out_dir or os.path.join("out", slug))

    if not force and os.path.isfile(os.path.join(root, "manifest.json")):
        try:
            with open(os.path.join(root, "manifest.json"), encoding="utf-8") as fh:
                existing = json.load(fh)
            if (existing.get("checksum") == checksum and check_summary["fail"] == 0
                    and os.path.isfile(os.path.join(root, "model.step"))):
                files = [os.path.join(root, f["path"]) for f in existing.get("files", [])]
                if files and all(os.path.isfile(f) for f in files):
                    return BuildResult(root, solved, scene, checks, check_summary,
                                       files=files, reused=True, manifest=existing)
        except Exception:
            pass

    os.makedirs(root, exist_ok=True)
    files: list[str] = []

    def add(path: str) -> str:
        files.append(path)
        return path

    # --- source of truth --------------------------------------------------
    add(exporters.write_text(os.path.join(root, "spec.json"), solved.to_json()))
    add(exporters.write_text(os.path.join(root, "spec.md"), exporters.spec_markdown(solved)))

    # --- meshes -----------------------------------------------------------
    parts = scene["parts"]
    merged = M.merge(parts, name=slug)
    add(exporters.write_bytes(os.path.join(root, "model.stl"), M.to_stl(parts)))
    add(exporters.write_text(os.path.join(root, "model.obj"), M.to_obj(parts)))
    gltf = M.to_gltf(parts, slug)
    add(exporters.write_text(os.path.join(root, "model.gltf"), json.dumps(gltf)))
    add(exporters.write_bytes(os.path.join(root, "model.glb"), M.to_glb(parts, slug)))
    if per_part:
        part_dir = os.path.join(root, "parts")
        os.makedirs(part_dir, exist_ok=True)
        written = set()
        for p in parts:
            fname = slugify(p.name) + ".stl"
            if fname in written:
                continue
            written.add(fname)
            add(exporters.write_bytes(os.path.join(part_dir, fname), M.to_stl([p])))

    # --- STEP -------------------------------------------------------------
    # The faceted writer is always kept as an explicit fallback and as the
    # honest triangle representation.  It is never called "editable CAD".
    step_export_info: dict = {"emitted": False, "file": "model.faceted.step"}
    faceted_text: str | None = None
    try:
        faceted_text = step_export.write_step(
            parts, name=slug, file_name="model.faceted.step",
            allow_open_shells=True)
        add(exporters.write_text(os.path.join(root, "model.faceted.step"),
                                 faceted_text))
        step_summary = step_export.read_step_summary(faceted_text)
        step_export_info = {
            "emitted": True,
            "file": "model.faceted.step",
            "bytes": len(faceted_text.encode("utf-8")),
            "products": step_summary["product_count"],
            "closed_solid_parts": step_summary["solid_brep_count"],
            "open_surface_parts": step_summary["surface_model_count"],
            "validation": _step_validation_payload(step_summary),
        }
    except Exception as exc:  # noqa: BLE001 - never hide a STEP failure
        step_export_info = {
            "emitted": False,
            "file": "model.faceted.step",
            "error": f"{type(exc).__name__}: {exc}",
            "validation": _step_validation_payload(None),
        }

    # Primary STEP: genuine analytic B-rep solids built and re-imported by the
    # CadQuery/OpenCascade kernel.  A failure falls back to the faceted file at
    # model.step *and* is recorded in step_status.json.
    brep_report: dict = {"emitted": False,
                         "reason": "B-rep export was not attempted"}
    try:
        brep_report = brep.export_scene(solved, scene, root, per_part=per_part)
    except Exception as exc:  # noqa: BLE001 - build remains usable
        brep_report = {
            "emitted": False,
            "file": "model.step",
            "error": f"{type(exc).__name__}: {exc}",
            "validated_watchcad_part": False,
        }

    if brep_report.get("emitted"):
        add(os.path.join(root, "model.step"))
        per_part_step = {
            "emitted": bool((brep_report.get("per_part") or {}).get("emitted")),
            "kind": "brep",
            "count": (brep_report.get("per_part") or {}).get("count", 0),
            "failed": (brep_report.get("per_part") or {}).get("failed", []),
            "schema": brep_report.get("schema"),
            "validated": bool((brep_report.get("validation") or {}).get("valid")),
        }
        for name in (brep_report.get("per_part") or {}).get("emitted", []):
            path = os.path.join(root, "parts", name)
            if os.path.isfile(path):
                add(path)
    else:
        # No validated B-rep assembly: model.step is the faceted fallback.
        if faceted_text is not None:
            add(exporters.write_text(os.path.join(root, "model.step"),
                                     faceted_text))
        else:
            add(os.path.join(root, "model.step")) if os.path.isfile(
                os.path.join(root, "model.step")) else None
        per_part_step = {"emitted": False, "kind": "none"}
        part_count = len(parts)
        triangle_count = merged.triangle_count()
        if not per_part:
            per_part_step = {"emitted": False, "kind": "none",
                             "reason": "per-part export is disabled for this build"}
        elif (part_count > MAX_PER_PART_STEP_PARTS
              or triangle_count > MAX_PER_PART_STEP_TRIANGLES):
            per_part_step = {
                "emitted": False,
                "kind": "none",
                "reason": ("per-part STEP would be unbounded for this package; "
                           "model.step already contains one PRODUCT per named part"),
                "part_count": part_count,
                "triangle_count": triangle_count,
                "max_parts": MAX_PER_PART_STEP_PARTS,
                "max_triangles": MAX_PER_PART_STEP_TRIANGLES,
            }
        else:
            emitted = []
            skipped = []
            written_step = set()
            for p in parts:
                fname = slugify(p.name) + ".step"
                if fname in written_step:
                    skipped.append({"part": p.name,
                                    "reason": "duplicate output name"})
                    continue
                written_step.add(fname)
                try:
                    part_text = step_export.write_step(
                        [p], name=p.name, file_name=fname,
                        allow_open_shells=True)
                except Exception as exc:  # noqa: BLE001 - record, do not hide
                    skipped.append({"part": p.name,
                                    "reason": f"{type(exc).__name__}: {exc}"})
                    continue
                add(exporters.write_text(
                    os.path.join(root, "parts", fname), part_text))
                emitted.append(fname)
            per_part_step = {
                "emitted": bool(emitted),
                "kind": "faceted",
                "count": len(emitted),
                "part_count": part_count,
                "triangle_count": triangle_count,
                "skipped": skipped[:8],
            }
            if not emitted:
                per_part_step["reason"] = "no part produced a STEP file"

    # --- drawings ---------------------------------------------------------
    for key, path in write_drawings(solved, root).items():
        add(path)

    # --- documents --------------------------------------------------------
    add(exporters.write_bom(solved, scene, root)[0])
    add(exporters.write_bom(solved, scene, root)[1])
    add(exporters.write_text(os.path.join(root, "assembly.md"),
                             exporters.assembly_markdown(solved, scene, checks)))
    add(exporters.write_text(os.path.join(root, "test_plan.md"),
                             exporters.test_plan_markdown(solved, checks)))
    add(exporters.write_text(os.path.join(root, "dfm.md"),
                             exporters.dfm_markdown(solved, checks)))
    add(exporters.write_text(os.path.join(root, "verification.md"),
                             exporters.verification_markdown(solved, checks, check_summary)))
    add(exporters.write_text(os.path.join(root, "checks.json"),
                             json.dumps({"checksum": checksum, "summary": check_summary,
                                         "checks": checks}, indent=2)))
    step = step_status(step_export=step_export_info,
                       per_part_step=per_part_step,
                       brep_report=brep_report)
    add(exporters.write_text(os.path.join(root, "step_status.json"), json.dumps(step, indent=2)))
    readme = exporters.package_readme(solved)
    if step.get("status") == "available":
        readme = readme.replace(
            "- STEP is not produced by the zero-dependency build. Enable the "
            "optional OCC backend to emit STEP from the same parametric functions.",
            "- `model.step` and `parts/*.step` are genuine analytic B-rep STEP "
            "(CadQuery/OpenCascade) and were re-imported as valid solids. "
            "`model.faceted.step` keeps the triangle fallback. B-rep export is "
            "editable CAD, but it is not a certified manufacturing feature history.")
    elif step_export_info.get("emitted"):
        readme = readme.replace(
            "- STEP is not produced by the zero-dependency build. Enable the "
            "optional OCC backend to emit STEP from the same parametric functions.",
            "- `model.step` is a built-in faceted STEP file (AP214, mm). It is "
            "not a parametric B-rep or an editable feature tree; install CadQuery "
            "for analytic B-rep export.")
    add(exporters.write_text(os.path.join(root, "README.md"), readme))

    # --- manifest (last, so every file is covered) ------------------------
    manifest = exporters.manifest(solved, files, check_summary, scene, root, step)
    add(exporters.write_text(os.path.join(root, "manifest.json"),
                             json.dumps(manifest, indent=2)))

    return BuildResult(root, solved, scene, checks, check_summary,
                       files=files, reused=False, manifest=manifest)


def build_json(spec_json: str, out_dir: str | None = None, **kw) -> BuildResult:
    return build(Spec.from_json(spec_json), out_dir=out_dir, **kw)
