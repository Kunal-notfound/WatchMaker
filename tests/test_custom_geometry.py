"""Contracts for the structured runtime-authored geometry layer.

Authored geometry is a canonical document surface, not raw mesh bytes: every
part is a validated primitive record, builds deterministically, appears in the
scene tree, is checked by the verifier, and is editable through typed tools.
"""

from __future__ import annotations

import math
import unittest

from watchcad import custom_geometry, schema, starters
from watchcad.agent import detect_intent, run_agent
from watchcad.agent.context import Session
from watchcad.agent.models import ToolCall
from watchcad.agent.planner import plan_local
from watchcad.agent.tool_executor import ToolExecutor
from watchcad.api import Studio
from watchcad.parts import build_scene
from watchcad.schema import FIELDS, SCHEMA, new_spec
from watchcad.solver import solve
from watchcad.verify import summary, verify


PRIMITIVE_PARAMS = {
    "box": {"size_mm": [2.0, 1.0, 0.5]},
    "disc": {"radius_mm": 2.0, "height_mm": 0.5},
    "chamfered_disc": {"radius_mm": 2.0, "height_mm": 0.5, "chamfer_mm": 0.1},
    "tube": {"inner_radius_mm": 1.0, "outer_radius_mm": 2.0, "height_mm": 0.4},
    "frustum": {"r0_mm": 1.0, "r1_mm": 2.0, "height_mm": 0.5},
    "dome": {"radius_mm": 2.0, "height_mm": 0.8},
    "lens": {"radius_mm": 2.0, "height_mm": 0.5},
    "sphere": {"radius_mm": 1.0},
    "torus": {"radius_mm": 3.0, "wire_mm": 0.3},
    "arc_ring": {"inner_radius_mm": 2.0, "outer_radius_mm": 3.0,
                 "height_mm": 0.4, "start_deg": 0.0, "end_deg": 270.0},
    "knurled_disc": {"radius_mm": 2.0, "height_mm": 0.5, "teeth": 24,
                     "depth_mm": 0.2},
    "perforated_disc": {"radius_mm": 3.0, "height_mm": 0.4,
                        "holes": [[1.0, 0.0, 0.3], [0.0, 1.0, 0.3]]},
    "extrude": {"points": [[0.0, 0.0], [2.0, 0.0], [2.0, 1.0]],
                "height_mm": 0.4},
    "revolve": {"profile": [[1.0, 0.0], [2.0, 0.0], [2.0, 0.5]],
                "closed": True},
    "rounded_slab": {"width_mm": 4.0, "length_mm": 6.0,
                     "height_mm": 0.5, "corner_radius_mm": 1.0},
    "sweep_ribbon": {"path": [[-3.0, 0.0], [0.0, 2.0], [3.0, 0.0]],
                     "width_mm": 0.6, "height_mm": 0.3},
    "gear": {"module_mm": 0.2, "teeth": 20, "height_mm": 0.4},
}


def part(primitive: str, **changes) -> dict:
    row = {
        "id": f"authored_{primitive}",
        "primitive": primitive,
        "role": "custom",
        "parameters": PRIMITIVE_PARAMS[primitive],
        "note": "deterministic test part; presentation only",
    }
    row.update(changes)
    return row


class SchemaAndPrimitiveTests(unittest.TestCase):
    def test_custom_group_is_canonical_and_additive(self):
        self.assertIs(SCHEMA["custom"]["parts"], FIELDS["custom.parts"])
        self.assertEqual(FIELDS["custom.parts"]["kind"], "dict")
        spec = new_spec("ordinary")
        self.assertEqual(spec.get("custom.parts"), {})
        migrated = schema.migrate_spec_dict({
            "schema_version": 3,
            "data": {"case": {"diameter_mm": 41.0}},
        })
        self.assertEqual(migrated["data"]["custom"]["parts"], {})
        self.assertEqual(migrated["schema_version"], 4)

    def test_invalid_records_are_reported_without_partial_build(self):
        bad = {
            "good": part("disc"),
            "bad": {"id": "bad", "primitive": "disc",
                    "parameters": {"radius_mm": -1, "height_mm": 0.5}},
        }
        issues = custom_geometry.validate_parts(bad)
        self.assertTrue(any(row["level"] == "error"
                            and row["path"] == "custom.parts.bad" for row in issues))
        spec = new_spec("invalid")
        spec.set("custom.parts", bad, tag="agent")
        self.assertTrue(any(row["level"] == "error" for row in spec.validate()))
        with self.assertRaises(custom_geometry.CustomGeometryError):
            custom_geometry.normalise_part(bad["bad"], index="bad")

    def test_every_primitive_builds_finite_deterministic_geometry(self):
        self.assertEqual(set(PRIMITIVE_PARAMS), set(custom_geometry.PRIMITIVES))
        spec = new_spec("primitive-suite")
        parts = {}
        for primitive, params in PRIMITIVE_PARAMS.items():
            parts[f"authored_{primitive}"] = part(primitive, parameters=params)
        spec.set("custom.parts", parts, tag="agent")
        solved, _ = solve(spec)
        meshes = custom_geometry.build_parts(solved, "high")
        self.assertEqual(len(meshes), len(parts))
        for mesh in meshes:
            box = mesh.bounds()
            self.assertTrue(mesh.verts and mesh.faces, mesh.name)
            self.assertTrue(all(math.isfinite(v) for corner in ("min", "max")
                                for v in box[corner]), mesh.name)
            self.assertTrue(mesh.meta["custom_part"], mesh.name)
            self.assertEqual(mesh.name, mesh.meta["custom_id"])
        again = custom_geometry.build_parts(solved, "high")
        self.assertEqual([m.verts for m in meshes], [m.verts for m in again])
        self.assertEqual({m.meta["custom_primitive"] for m in meshes},
                         set(custom_geometry.PRIMITIVES))

    def test_anchor_scale_and_motion_are_recorded(self):
        row = part("sphere", z_anchor="z_dial_top", z_offset_mm=0.2,
                   xy_scale={"field": "case.diameter_mm", "reference": 40.0},
                   position_mm=[10.0, 0.0, 0.0],
                   motion={"kind": "translate", "axis": [1.0, 0.0, 0.0],
                           "amplitude_deg": 1.5, "frequency_hz": 0.25})
        spec = new_spec("anchored")
        spec.set("custom.parts", {row["id"]: row}, tag="agent")
        solved, _ = solve(spec)
        mesh = custom_geometry.build_parts(solved)[0]
        expected_x = 10.0 * float(solved.get("case.diameter_mm")) / 40.0
        self.assertAlmostEqual(mesh.bounds()["min"][0] + 1.0, expected_x, places=2)
        self.assertEqual(mesh.meta["motion"]["kind"], "translate")
        self.assertEqual(mesh.meta["motion"]["status"], "inferred")
        self.assertTrue(math.isfinite(mesh.meta["motion"]["center_mm"][0]))


class ParserAndPlannerTests(unittest.TestCase):
    def test_add_pattern_and_update_parsers_are_bounded(self):
        row = custom_geometry.parse_custom_part_request(
            "add a red 3 mm sphere called ruby orb")
        self.assertIsNotNone(row)
        self.assertEqual(row["primitive"], "sphere")
        self.assertEqual(row["color"], "#8a2630")
        self.assertEqual(row["z_anchor"], "z_dial_top")
        self.assertLessEqual(row["parameters"]["radius_mm"], 2.0)
        self.assertIsNone(custom_geometry.parse_custom_part_request("make it nicer"))
        parts = {row["id"]: row}
        pattern = custom_geometry.parse_pattern_request(
            "pattern ruby orb 4 times radius 8", parts)
        self.assertEqual(pattern["copies"], 4)
        self.assertEqual(pattern["mode"], "circular")
        copies = custom_geometry.pattern_parts(parts, pattern)
        self.assertEqual(len(copies), 4)
        self.assertTrue(all(set(copy) == set(row) for copy in copies.values()))
        update = custom_geometry.parse_custom_update_request(
            f"change {row['id']} to blue", parts)
        self.assertEqual(update["id"], row["id"])
        self.assertEqual(update["changes"]["color"], "#244a78")

    def test_custom_intent_and_plan_use_typed_tools(self):
        intent = detect_intent("add a 3 mm sphere")
        self.assertEqual(intent.name, "custom_geometry")
        studio = Studio(new_spec("planner"))
        plan = plan_local("add a 3 mm sphere", studio)
        self.assertIn("add_custom_part", [step.tool for step in plan.steps])
        self.assertIn("run_verification", [step.tool for step in plan.steps])
        plan = plan_local("make it nicer", studio)
        self.assertNotIn("add_custom_part", [step.tool for step in plan.steps])

    def test_brep_feature_intent_and_plan_use_typed_tools(self):
        self.assertEqual(detect_intent("add a 6 mm coil spring").name,
                         "brep_features")
        self.assertEqual(detect_intent("fillet the bracket B-rep edge").name,
                         "brep_features")
        studio = Studio(new_spec("brep-planner"))
        plan = plan_local("add a 6 mm coil spring", studio)
        tools = [step.tool for step in plan.steps]
        self.assertIn("add_brep_feature", tools)
        self.assertIn("run_verification", tools)
        feature = next(step.arguments["feature"] for step in plan.steps
                       if step.tool == "add_brep_feature")
        self.assertEqual(feature["kind"], "spring")

    def test_agent_authors_brep_feature_and_rolls_back(self):
        session = Session("brep-agent", Studio(new_spec("brep-agent")))
        result = run_agent(session, "add a 6 mm coil spring", mode="autonomous",
                           use_llm=False)
        self.assertEqual(result.state.status, "complete")
        self.assertEqual(result.state.intent, "brep_features")
        self.assertEqual(list(session.studio.spec.get("custom.features") or {}),
                         ["spring"])
        self.assertEqual(result.state.verification_after.get("fail"), 0)
        self.assertTrue(any(p.meta.get("brep_feature")
                            for p in session.studio.scene["parts"]))
        session.undo()
        self.assertEqual(session.studio.spec.get("custom.features"), {})

    def test_agent_adds_authored_geometry_and_rolls_back_exactly(self):
        session = Session("custom-agent", Studio(new_spec("custom-agent")))
        result = run_agent(session, "add a 3 mm sphere", mode="autonomous",
                           use_llm=False)
        self.assertEqual(result.state.status, "complete")
        self.assertEqual(result.state.intent, "custom_geometry")
        self.assertEqual(len(session.studio.spec.get("custom.parts") or {}), 1)
        self.assertEqual(result.state.verification_after.get("fail"), 0)
        self.assertTrue(session.can_undo())
        session.undo()
        self.assertEqual(session.studio.spec.get("custom.parts"), {})


class ToolAndBenchmarkTests(unittest.TestCase):
    def test_typed_tools_add_update_pattern_and_remove_without_touching_other_parts(self):
        executor = ToolExecutor(studio=Studio(new_spec("custom-tools")))

        def call(name, arguments):
            result = executor.execute(ToolCall(name=name, arguments=arguments))
            self.assertTrue(result.ok, result.error)
            return result.data

        data = call("add_custom_part", {"part": part("disc")})
        self.assertEqual(data["count"], 1)
        part_id = "authored_disc"
        call("update_custom_part", {"id": part_id,
                                    "changes": {"color": "#ff0000"}})
        data = call("pattern_custom_part", {"source": part_id, "copies": 3,
                                            "mode": "circular", "radius_mm": 6.0})
        self.assertEqual(data["count"], 4)
        names = {p["id"] for p in data["parts"]}
        self.assertIn(part_id, names)
        self.assertEqual(len([p for p in names if p.endswith("_copy_01")]), 1)
        call("remove_custom_part", {"id": f"{part_id}_copy_01"})
        listing = call("list_custom_parts", {"include_bounds": False})
        self.assertEqual(listing["count"], 3)
        self.assertNotIn(f"{part_id}_copy_01", {p["id"] for p in listing["parts"]})
        target = executor._target()
        self.assertTrue(any(p.meta.get("custom_part") for p in target.scene["parts"]))

    def test_typed_brep_features_add_dependants_and_rollback_exactly(self):
        executor = ToolExecutor(studio=Studio(new_spec("brep-tools")))

        def call(name, arguments):
            result = executor.execute(ToolCall(name=name, arguments=arguments))
            self.assertTrue(result.ok, result.error)
            return result.data

        call("add_brep_feature", {
            "feature": {"id": "blade", "kind": "box",
                        "parameters": {"size_mm": [12.0, 4.0, 3.0]},
                        "transform": {"position_mm": [0.0, 0.0, 2.0]}}})
        call("add_brep_feature", {
            "feature": {"id": "cutter", "kind": "disc",
                        "parameters": {"radius_mm": 1.6, "height_mm": 8.0}}})
        data = call("add_brep_feature", {
            "feature": {"id": "blade_slot", "kind": "difference",
                        "inputs": ["blade", "cutter"]}})
        self.assertEqual(data["roots"], ["blade_slot"])
        report = call("inspect_brep_features", {})
        self.assertTrue(report["report"]["available"])
        self.assertEqual(len(report["report"]["solids"]), 1)
        self.assertTrue(report["report"]["solids"][0]["valid"])
        self.assertTrue(any(p.meta.get("brep_feature")
                            for p in executor._target().scene["parts"]))
        data = call("remove_brep_feature", {"id": "cutter"})
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["roots"], ["blade"])
        self.assertIn("dependent", data["message"])
        self.assertEqual([row["id"] for row in data["features"]], ["blade"])

    def test_typed_brep_feature_cycles_and_locks_are_refused(self):
        studio = Studio(new_spec("brep-lock"))
        executor = ToolExecutor(studio=studio)
        result = executor.execute(ToolCall(
            name="add_brep_feature",
            arguments={"feature": {"id": "loop", "kind": "union",
                                   "inputs": ["loop", "missing"]}}))
        self.assertFalse(result.ok)
        self.assertIn("unknown input", result.error)
        result = executor.execute(ToolCall(
            name="add_brep_feature",
            arguments={"feature": {"id": "box", "kind": "box",
                                   "parameters": {"size_mm": [2.0, 2.0, 2.0]}}}))
        self.assertTrue(result.ok, result.error)
        executor.commit("add box")
        studio.spec.lock("custom.features")
        executor = ToolExecutor(studio=studio)
        result = executor.execute(ToolCall(
            name="remove_brep_feature", arguments={"id": "box"}))
        self.assertFalse(result.ok)
        self.assertIn("locked", result.error)

    def test_custom_focus_lock_and_invalid_patch_are_refused(self):
        studio = Studio(new_spec("custom-lock"))
        studio.spec.lock("custom.parts")
        executor = ToolExecutor(studio=studio)
        result = executor.execute(ToolCall(
            name="add_custom_part", arguments={"part": part("disc")}))
        self.assertFalse(result.ok)
        self.assertIn("locked", result.error)
        studio.spec.lock("custom.parts", False)
        executor = ToolExecutor(studio=studio, focus="case")
        result = executor.execute(ToolCall(
            name="add_custom_part", arguments={"part": part("disc")}))
        self.assertFalse(result.ok)
        self.assertIn("focus", result.error)

    def test_third_benchmark_uses_the_custom_pipeline_and_verifies(self):
        benchmarks = starters.benchmark_catalog()
        self.assertEqual(len(benchmarks), 3)
        self.assertIn("original-celestial-orrery",
                      [row["id"] for row in benchmarks])
        self.assertEqual(len(starters.starter_catalog()), 5)
        spec = starters.build_starter("original-celestial-orrery")
        rows = spec.get("custom.parts") or {}
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(row["note"] for row in rows.values()))
        solved, _ = solve(spec)
        scene = build_scene(solved)
        custom = [p for p in scene["parts"] if p.meta.get("custom_part")]
        self.assertEqual(len(custom), len(rows))
        self.assertEqual(scene["tree"].get("Custom Parts"),
                         [p.name for p in custom])
        moving = [p for p in custom if p.meta.get("motion")]
        self.assertTrue(moving)
        checks = verify(solved, scene)
        self.assertEqual(summary(checks)["fail"], 0)
        self.assertIn("geometry.custom_enclosure", [c["id"] for c in checks])

    def test_chiron_benchmark_authors_analytic_suspension_features(self):
        spec = starters.build_starter("bugatti-chiron-tourbillon")
        self.assertEqual(spec.get("movement.calibre_id"), "JCAM37")
        self.assertEqual(spec.get("movement.jewels"), 51)
        self.assertEqual(spec.get("movement.beat_rate_bph"), 21600)
        self.assertEqual(spec.get("case.thickness_mm"), 22.0)
        self.assertEqual(spec.get("case.diameter_mm"), 55.0)
        self.assertEqual(spec.get("automata.tourbillon_incline_deg"), 30.0)
        features = spec.get("custom.features") or {}
        self.assertEqual(len(features), 8)
        self.assertTrue(any(row["kind"] == "spring" for row in features.values()))
        solved, _ = solve(spec)
        scene = build_scene(solved, "low")
        roots = {p.meta.get("brep_feature_id") for p in scene["parts"]
                 if p.meta.get("brep_feature")}
        self.assertEqual(roots, set(features))
        checks = {c["id"]: c for c in verify(solved, scene)}
        self.assertTrue(checks["geometry.brep_features"]["passed"])
        self.assertTrue(checks["geometry.brep_scene"]["passed"])
        self.assertTrue(checks["geometry.brep_solids"]["passed"])
        self.assertEqual(summary(list(checks.values()))["fail"], 0)
        row = next(row for row in starters.benchmark_catalog()
                   if row["id"] == "bugatti-chiron-tourbillon")
        self.assertEqual(row["brand"], "Bugatti")
        self.assertTrue(row["inferred_fields"])
        self.assertTrue(any("rectangular" in item for item in row["limitations"]))


if __name__ == "__main__":
    unittest.main()
