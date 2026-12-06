"""Tests for the dependency-free faceted STEP writer and structural re-read."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from watchcad import brep, mesh as M
from watchcad.build import build, step_status
from watchcad.kernel import MESH_FORMATS, probe_step
from watchcad.schema import new_spec
from watchcad.solver import solve
from watchcad.step_export import (
    StepExportError,
    read_step_summary,
    write_step,
)


def cube(name: str, x: float = 0.0, y: float = 0.0, z: float = 0.0,
         sx: float = 10.0, sy: float = 8.0, sz: float = 2.0) -> M.Mesh:
    mesh = M.box(x, y, z, x + sx, y + sy, z + sz)
    mesh.name = name
    return mesh


def small_scene(*meshes: M.Mesh) -> dict:
    triangles = sum(len(mesh.faces) for mesh in meshes)
    xs = [vertex[0] for mesh in meshes for vertex in mesh.verts]
    ys = [vertex[1] for mesh in meshes for vertex in mesh.verts]
    zs = [vertex[2] for mesh in meshes for vertex in mesh.verts]
    return {
        "parts": list(meshes),
        "tree": {"Other": [mesh.name for mesh in meshes]},
        "mass_g": 1.0,
        "part_masses_g": {mesh.name: 1.0 for mesh in meshes},
        "triangles": triangles,
        "bounds": {
            "min": [min(xs), min(ys), min(zs)],
            "max": [max(xs), max(ys), max(zs)],
            "size": [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)],
        },
        "quality": "high",
    }


class StepWriterTests(unittest.TestCase):
    def test_cube_is_a_faceted_brep_with_consistent_closed_shell(self):
        text = write_step([cube("cube")])
        self.assertTrue(text.startswith("ISO-10303-21;"))
        self.assertIn("FILE_SCHEMA", text)
        self.assertIn("MANIFOLD_SOLID_BREP", text)
        self.assertIn("CLOSED_SHELL", text)
        self.assertIn("ADVANCED_FACE", text)
        self.assertIn("EDGE_CURVE", text)
        self.assertIn("VERTEX_POINT", text)
        self.assertIn("SI_UNIT(.MILLI.,.METRE.)", text)

        summary = read_step_summary(text)
        self.assertTrue(summary["valid"])
        self.assertEqual(summary["schema_family"], "AP214")
        self.assertEqual(summary["units"]["length"], "mm")
        self.assertEqual(summary["product_count"], 1)
        self.assertEqual(summary["product_names"], ["cube"])
        self.assertEqual(summary["solid_brep_count"], 1)
        self.assertEqual(summary["closed_shell_count"], 1)
        self.assertEqual(summary["open_shell_count"], 0)
        self.assertEqual(summary["face_count"], 16)
        self.assertEqual(summary["edge_count"], 24)
        self.assertEqual(summary["vertex_count"], 10)
        self.assertTrue(summary["closed_shell_consistent"])
        self.assertEqual(summary["bounds_mm"]["min"], [0.0, 0.0, 0.0])
        self.assertEqual(summary["bounds_mm"]["max"], [10.0, 8.0, 2.0])
        self.assertFalse(summary["external_kernel_import"])
        self.assertIn("not a third-party", summary["reader_note"])

    def test_two_parts_become_two_products(self):
        meshes = [cube("case", 0, 0, 0, 40, 40, 10),
                  cube("dial", 5, 5, 10, 30, 30, 1)]
        summary = read_step_summary(write_step(meshes))
        self.assertTrue(summary["valid"])
        self.assertEqual(summary["product_count"], 2)
        self.assertEqual(set(summary["product_names"]), {"case", "dial"})
        self.assertEqual(summary["solid_brep_count"], 2)
        self.assertEqual(summary["closed_shell_count"], 2)
        self.assertEqual(summary["face_count"], 32)
        self.assertEqual(summary["edge_count"], 48)
        self.assertEqual(summary["vertex_count"], 20)
        self.assertEqual({item["name"] for item in summary["products"]},
                         {"case", "dial"})
        self.assertTrue(all(item["closed_solid"] for item in summary["products"]))
        self.assertEqual(summary["bounds_mm"]["size"], [40.0, 40.0, 11.0])

    def test_invalid_meshes_are_rejected(self):
        bad_index = M.Mesh("bad-index",
                           [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
                           [(0, 1, 9)])
        with self.assertRaises(StepExportError):
            write_step([bad_index])

        non_finite = M.Mesh("bad-coordinate",
                            [(0.0, 0.0, 0.0), (float("nan"), 0.0, 0.0),
                             (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)],
                            [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
        with self.assertRaises(StepExportError):
            write_step([non_finite])

    def test_output_is_deterministic_and_deduplicates_coordinates(self):
        mesh = cube("cube")
        mesh.verts.append(mesh.verts[0])
        first = write_step([mesh])
        second = write_step([cube("cube")])
        self.assertEqual(first, second)
        summary = read_step_summary(first)
        self.assertEqual(summary["product_count"], 1)
        self.assertEqual(summary["face_count"], len(mesh.faces))
        self.assertEqual(summary["vertex_count"], 10)

    def test_re_read_catches_a_corrupted_edge_orientation(self):
        text = write_step([cube("cube")])
        # Flip one oriented-edge use.  The structural re-read must notice that
        # the two uses of at least one shared edge no longer travel in opposite
        # directions.
        marker = "ORIENTED_EDGE('',*,*,#"
        start = text.find(marker)
        end = text.find("\n", start)
        line = text[start:end]
        flipped = line.replace(".T.);", ".F.);")
        corrupted = text[:start] + flipped + text[end:]
        summary = read_step_summary(corrupted)
        self.assertFalse(summary["closed_shell_consistent"])
        self.assertFalse(summary["valid"])
        self.assertTrue(summary["closed_shell_errors"])


class StepBuildIntegrationTests(unittest.TestCase):
    def test_build_emits_model_and_bounded_per_part_step(self):
        spec = solve(new_spec("STEP package", case__diameter_mm=40.0))[0]
        scene = small_scene(cube("case", 0, 0, 0, 40, 40, 10),
                            cube("dial", 5, 5, 10, 30, 30, 1))
        with tempfile.TemporaryDirectory() as tmp:
            result = build(spec, out_dir=tmp, scene=scene, checks=[])
            files = {os.path.relpath(path, tmp) for path in result.files}
            self.assertIn("model.step", files)
            self.assertIn("step_status.json", files)
            self.assertIn(os.path.join("parts", "case.step"), files)
            self.assertIn(os.path.join("parts", "dial.step"), files)

            with open(os.path.join(tmp, "model.faceted.step"), encoding="utf-8") as handle:
                faceted_text = handle.read()
            summary = read_step_summary(faceted_text)
            self.assertTrue(summary["valid"])
            self.assertEqual(summary["product_count"], 2)

            with open(os.path.join(tmp, "manifest.json"), encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertIn("model.step",
                          {row["path"] for row in manifest["files"]})
            step = manifest["step"]
            if brep.available():
                # The primary model.step is a genuine analytic B-rep assembly
                # re-imported by OpenCascade; the faceted file stays explicit.
                self.assertEqual(step["status"], "available")
                self.assertTrue(step["external_brep"]["validated_watchcad_part"])
                self.assertTrue(step["external_brep"]["validation"]["valid"])
                self.assertEqual(
                    step["external_brep"]["validation"]["solid_count"], 2)
                back = brep.read_step(os.path.join(tmp, "model.step"))
                self.assertTrue(back["valid"])
                self.assertEqual(back["solid_count"], 2)
                self.assertAlmostEqual(back["volume_mm3"], 16900.0, places=3)
                self.assertEqual(step["per_part_step"]["kind"], "brep")
            else:
                self.assertEqual(step["status"], "unavailable")
                self.assertFalse(step["external_brep"]["validated_watchcad_part"])
                self.assertIn("model.step", files)
            self.assertEqual(step["builtin_faceted"]["status"], "available")
            self.assertFalse(step["builtin_faceted"]["parametric"])
            self.assertFalse(step["builtin_faceted"]["editable"])
            self.assertTrue(step["builtin_faceted"]["export"]["emitted"])
            self.assertTrue(step["builtin_faceted"]["export"]["validation"]["valid"])
            self.assertFalse(
                step["builtin_faceted"]["export"]["validation"]["external_kernel_import"])
            self.assertTrue(step["per_part_step"]["emitted"])
            self.assertEqual(step["per_part_step"]["count"], 2)

            with open(os.path.join(tmp, "step_status.json"), encoding="utf-8") as handle:
                status = json.load(handle)
            self.assertEqual(status["status"], step["status"])
            self.assertIn("model.faceted.step", files)
            self.assertEqual(status["builtin_faceted"]["status"], "available")
            self.assertIn("NOT a parametric B-rep", status["builtin_faceted"]["note"])

            with open(os.path.join(tmp, "README.md"), encoding="utf-8") as handle:
                readme = handle.read()
            self.assertNotIn("STEP is not produced", readme)
            if status["status"] == "available":
                self.assertIn("genuine analytic B-rep STEP", readme)
            else:
                self.assertIn("built-in faceted STEP", readme)

    def test_capability_status_distinguishes_external_and_faceted(self):
        probe = probe_step()
        self.assertEqual(probe["available"], bool(probe["roundtrip"]["validated"]))
        self.assertEqual(probe["status"], "available" if probe["available"] else "unavailable")
        integrated = bool(
            probe.get("brep", {}).get("validated_watchcad_part"))
        self.assertEqual(probe["build_integration"], integrated)
        self.assertEqual(probe["external_build_integration"], integrated)
        self.assertTrue(probe["faceted_build_integration"])
        self.assertTrue(probe["builtin_faceted"]["available"])
        self.assertFalse(probe["builtin_faceted"]["parametric"])
        self.assertIn("STEP (faceted)", MESH_FORMATS)
        self.assertEqual(probe["formats"][:4], MESH_FORMATS)
        if integrated:
            self.assertTrue(any("B-rep" in fmt for fmt in probe["formats"]))
            self.assertIn("editable analytic B-rep STEP", probe["consequence"])
        else:
            if not probe["available"]:
                self.assertNotIn("STEP", probe["formats"])
            self.assertIn("no external kernel validated", probe["consequence"])

        # With no build report there is no assembly to claim, so the status is
        # unavailable even when the B-rep backend itself is importable.
        status = step_status()
        self.assertEqual(status["status"], "unavailable")
        self.assertFalse(status["external_brep"]["validated_watchcad_part"])
        self.assertIn("STEP (faceted)", status["formats"])
        self.assertIn("not a parametric B-rep", status["consequence"])
        self.assertEqual(status["builtin_faceted"]["status"], "available")
        self.assertFalse(status["builtin_faceted"]["parametric"])


if __name__ == "__main__":
    unittest.main()
