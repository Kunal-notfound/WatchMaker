"""Contracts for the parametric W16-inspired presentation automaton.

These tests pin the canonical ``automata.*`` parameter paths, the closed-form
crank-slider geometry, the named mesh assembly, the inferred motion metadata
and the deterministic validation added for the original benchmark starter.
They are presentation checks: nothing here claims manufacturing, gas-flow,
combustion or factory timing validation.
"""

from __future__ import annotations

import copy
import math
import unittest
from pathlib import Path

from watchcad import automata, parts
from watchcad import mesh as M
from watchcad.modules import MODULES
from watchcad.schema import AUTOMATA, FIELDS, SCHEMA, SCHEMA_VERSION, new_spec
from watchcad.solver import solve
from watchcad.starters import (
    BENCHMARK_BUILDERS, DEFAULT_STARTER, benchmark_catalog, benchmark_ids,
    build_starter, starter_catalog, starter_ids,
)
from watchcad.verify import summary, verify

BENCHMARK = "original-w16-automaton"
ROOT = Path(__file__).resolve().parents[1]

_CACHE: dict[str, object] = {}


def benchmark_spec():
    if "spec" not in _CACHE:
        solved, _ = solve(build_starter(BENCHMARK))
        _CACHE["spec"] = solved
    return _CACHE["spec"]


def benchmark_scene():
    if "scene" not in _CACHE:
        _CACHE["scene"] = parts.build_scene(benchmark_spec(), "high")
    return _CACHE["scene"]


def named(scene, prefix):
    return [part for part in scene["parts"]
            if getattr(part, "name", "").startswith(prefix)]


def one(scene, name):
    return next((part for part in scene["parts"]
                 if getattr(part, "name", "") == name), None)


def motion(part):
    return (getattr(part, "meta", {}) or {}).get("motion") or {}


class SchemaAndParameterTests(unittest.TestCase):
    def test_automata_group_is_canonical_and_additive(self):
        self.assertEqual(SCHEMA_VERSION, 4)
        self.assertIs(SCHEMA["automata"], AUTOMATA)
        for name, kind in {
            "banks": "int", "cylinders_per_bank": "int",
            "bank_angles_deg": "dict", "bore_mm": "num",
            "stroke_mm": "num", "crank_radius_mm": "num",
            "rod_length_mm": "num", "crank_phase_deg": "num",
            "crank_speed_rpm": "num", "firing_order": "str",
            "turbo_radius_mm": "num", "turbo_speed_rpm": "num",
            "tourbillon_incline_deg": "num", "mounting_envelope_mm": "num",
        }.items():
            field = FIELDS[f"automata.{name}"]
            self.assertEqual(field["kind"], kind, name)
        ordinary = new_spec("ordinary")
        ordinary.set("automata.banks", 3)
        ordinary.set("automata.cylinders_per_bank", 3)
        ordinary.set("automata.bank_angles_deg", [10.0, 10.0, 20.0])
        paths = {row["path"] for row in ordinary.validate()}
        self.assertFalse(any(path.startswith("automata.") for path in paths))

    def test_benchmark_spec_reads_every_canonical_parameter(self):
        spec = build_starter(BENCHMARK)
        params = automata.parameters(spec)
        self.assertEqual(params["banks"], 4)
        self.assertEqual(params["cylinders_per_bank"], 4)
        self.assertEqual(params["count"], 16)
        self.assertEqual(params["bank_angles_deg"], [45.0, 135.0, -135.0, -45.0])
        self.assertAlmostEqual(params["bore_mm"], spec.get("automata.bore_mm"))
        self.assertAlmostEqual(params["stroke_mm"], spec.get("automata.stroke_mm"))
        self.assertAlmostEqual(params["crank_radius_mm"],
                               spec.get("automata.crank_radius_mm"))
        self.assertAlmostEqual(params["rod_length_mm"],
                               spec.get("automata.rod_length_mm"))
        self.assertAlmostEqual(params["turbo_radius_mm"],
                               spec.get("automata.turbo_radius_mm"))
        self.assertAlmostEqual(params["tourbillon_incline_deg"],
                               spec.get("automata.tourbillon_incline_deg"))
        self.assertAlmostEqual(params["mounting_envelope_mm"],
                               spec.get("automata.mounting_envelope_mm"))

    def test_parameter_changes_flow_through_layout_and_cylinders(self):
        base = build_starter(BENCHMARK)
        stack = base.get("derived.stack") or {}
        original = automata.cylinders(base, stack)
        edited = base.copy()
        edited.set("automata.bank_angles_deg", [30.0, 150.0, 210.0, 330.0])
        edited.set("automata.bore_mm", 2.8)
        edited.set("automata.crank_radius_mm", 2.2)
        edited.set("automata.stroke_mm", 4.4)
        edited.set("automata.crank_phase_deg", 90.0)
        edited.set("automata.mounting_envelope_mm", 41.0)
        changed = automata.cylinders(edited, stack)
        params = automata.parameters(edited)
        self.assertEqual(params["bank_angles_deg"], [30.0, 150.0, -150.0, -30.0])
        self.assertAlmostEqual(params["bore_mm"], 2.8)
        self.assertAlmostEqual(params["crank_radius_mm"], 2.2)
        self.assertAlmostEqual(params["crank_phase_deg"], 90.0)
        self.assertEqual(params["cylinder_phases_deg"][0] % 360.0, 90.0)
        self.assertNotEqual(original[0]["crankpin_mm"], changed[0]["crankpin_mm"])
        self.assertAlmostEqual(
            math.dist(original[0]["piston_pin_mm"],
                      original[0]["axis_origin_mm"]),
            original[0]["s_mm"])
        layout = automata.layout(edited, stack)
        self.assertAlmostEqual(layout["envelope_radius_mm"], 20.5)

    def test_firing_order_parsing_is_a_deterministic_permutation(self):
        order = automata.parse_firing_order("1-9-2-10-2-99-0", 16)
        self.assertEqual(sorted(order), list(range(1, 17)))
        self.assertEqual(order[:5], [1, 9, 2, 10, 3])
        fallback = automata.parse_firing_order("", 16)
        self.assertEqual(fallback, list(range(1, 17)))

    def test_cylinder_total_must_be_sixteen(self):
        spec = build_starter(BENCHMARK)
        spec.set("automata.banks", 3)
        spec.set("automata.cylinders_per_bank", 4)
        paths = {row["path"] for row in spec.validate()}
        self.assertIn("automata.cylinders_per_bank", paths)

    def test_bank_angles_must_be_distinct_and_finite(self):
        spec = build_starter(BENCHMARK)
        spec.set("automata.bank_angles_deg", [45.0, 45.0, 180.0, 270.0])
        self.assertIn("automata.bank_angles_deg",
                      {row["path"] for row in spec.validate()})
        spec.set("automata.bank_angles_deg", [45.0, "nope", 180.0, 270.0])
        self.assertIn("automata.bank_angles_deg",
                      {row["path"] for row in spec.validate()})
        spec.set("automata.bank_angles_deg", [45.0, 135.0, 225.0])
        self.assertIn("automata.bank_angles_deg",
                      {row["path"] for row in spec.validate()})

    def test_stroke_radius_and_rod_constraints_are_validated(self):
        spec = build_starter(BENCHMARK)
        spec.set("automata.stroke_mm", 5.0)
        self.assertIn("automata.stroke_mm",
                      {row["path"] for row in spec.validate()})
        spec.set("automata.stroke_mm", 3.6)
        spec.set("automata.rod_length_mm", 1.2)
        self.assertIn("automata.rod_length_mm",
                      {row["path"] for row in spec.validate()})

    def test_envelope_wider_than_dial_is_a_warning_only(self):
        spec = build_starter(BENCHMARK)
        spec.set("automata.mounting_envelope_mm", 49.0)
        rows = [row for row in spec.validate()
                if row["path"] == "automata.mounting_envelope_mm"]
        self.assertTrue(rows)
        self.assertTrue(all(row["level"] == "warning" for row in rows))

    def test_aperture_stays_inside_the_dial(self):
        spec = build_starter(BENCHMARK)
        radius = automata.aperture_radius(spec)
        self.assertGreater(radius, 6.0)
        self.assertLessEqual(radius, spec.get("dial.diameter_mm") / 2.0)


class KinematicsTests(unittest.TestCase):
    def test_crank_slider_closes_for_all_phases_and_banks(self):
        radius, rod = 1.8, 5.4
        for bank in automata.DEFAULT_BANK_ANGLES:
            for phase in range(0, 360, 15):
                state = automata.crank_slider(phase, bank, radius, rod)
                theta = math.radians(bank)
                phi = math.radians(phase)
                perpendicular = radius * math.sin(phi - theta)
                self.assertAlmostEqual(state["perpendicular_mm"], perpendicular)
                expected = (radius * math.cos(phi - theta)
                            + math.sqrt(rod * rod - perpendicular * perpendicular))
                self.assertAlmostEqual(state["s_mm"], expected)
                self.assertGreaterEqual(state["s_mm"], rod - radius - 1e-9)
                self.assertLessEqual(state["s_mm"], rod + radius + 1e-9)
                self.assertAlmostEqual(state["travel_mm"], 2.0 * radius)

    def test_layout_fits_the_solved_complication_cavity(self):
        spec = benchmark_spec()
        stack = spec.get("derived.stack") or {}
        data = automata.layout(spec, stack)
        self.assertGreater(data["floor_z"], stack["z_movement_top"])
        self.assertLess(data["ceiling_z"], stack["z_crystal_bottom"])
        self.assertLess(data["crank_z"], data["ceiling_z"])
        self.assertGreater(data["crank_length_mm"], 0.0)
        self.assertEqual(len(data["crank_support_x_mm"]),
                         automata.parameters(spec)["bearing_count"])
        self.assertGreater(data["aperture_radius_mm"], 0.0)
        self.assertLessEqual(data["envelope_radius_mm"],
                             spec.get("case.diameter_mm") / 2.0)

    def test_cylinder_states_are_one_per_bank_and_station(self):
        spec = benchmark_spec()
        states = automata.cylinders(spec, spec.get("derived.stack") or {})
        params = automata.parameters(spec)
        self.assertEqual(len(states), 16)
        self.assertEqual(sorted(state["index"] for state in states),
                         list(range(1, 17)))
        for bank in range(1, 5):
            rows = [state for state in states if state["bank"] == bank]
            self.assertEqual(len(rows), 4)
            self.assertEqual([state["row"] for state in rows], [1, 2, 3, 4])
            self.assertEqual(len({state["crankpin_mm"][0] for state in rows}), 4)
            self.assertEqual({state["bank_angle_deg"] for state in rows},
                             {params["bank_angles_deg"][bank - 1]})

    def test_crankpin_and_piston_vectors_follow_the_documented_axes(self):
        spec = benchmark_spec()
        stack = spec.get("derived.stack") or {}
        data = automata.layout(spec, stack)
        for state in automata.cylinders(spec, stack):
            theta = math.radians(state["bank_angle_deg"])
            phi = math.radians(state["crank_phase_deg"])
            self.assertAlmostEqual(state["axis"][0], 0.0)
            self.assertAlmostEqual(state["axis"][1], math.sin(theta))
            self.assertAlmostEqual(state["axis"][2], math.cos(theta))
            self.assertAlmostEqual(
                state["crankpin_mm"][1],
                data["crank_radius_mm"] * math.sin(phi))
            self.assertAlmostEqual(
                state["crankpin_mm"][2],
                data["crank_z"] + data["crank_radius_mm"] * math.cos(phi))
            for index in range(3):
                self.assertAlmostEqual(
                    state["piston_pin_mm"][index],
                    state["axis_origin_mm"][index]
                    + state["s_mm"] * state["axis"][index])

    def test_cylinder_phases_follow_the_firing_order(self):
        spec = benchmark_spec()
        params = automata.parameters(spec)
        count = params["count"]
        for cylinder in range(1, count + 1):
            rank = params["firing_order"].index(cylinder)
            expected = (params["crank_phase_deg"]
                        + 720.0 * rank / count) % 360.0
            self.assertAlmostEqual(
                params["cylinder_phases_deg"][cylinder - 1], expected)

    def test_guide_length_covers_the_stroke_without_crossing_the_floor(self):
        spec = benchmark_spec()
        stack = spec.get("derived.stack") or {}
        data = automata.layout(spec, stack)
        floor, _ = automata._stack_limits(stack)
        for state in automata.cylinders(spec, stack):
            self.assertGreaterEqual(state["guide_length_mm"],
                                    state["travel_mm"])
            lowest = (state["guide_center_mm"][2]
                      - state["guide_length_mm"] * abs(state["axis"][2]) / 2.0)
            self.assertGreaterEqual(lowest, floor - 1e-6)


class AssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = benchmark_spec()
        cls.stack = cls.spec.get("derived.stack") or {}
        cls.scene = benchmark_scene()
        cls.states = automata.cylinders(cls.spec, cls.stack)
        cls.params = automata.parameters(cls.spec)
        cls.layout = automata.layout(cls.spec, cls.stack)

    def test_named_base_bridges_supports_and_enclosure_exist(self):
        for name in ("w16_mainplate", "w16_enclosure_frame"):
            self.assertIsNotNone(one(self.scene, name), name)
        supports = named(self.scene, "w16_crank_support_")
        self.assertGreaterEqual(len(supports), 4)
        self.assertGreaterEqual(len(named(self.scene, "w16_tourbillon_support_")),
                                2)
        self.assertGreaterEqual(len(named(self.scene, "w16_crank_bearing_")), 4)
        self.assertGreaterEqual(len(named(self.scene, "w16_jewel_")), 4)

    def test_sixteen_named_pistons_rods_pins_and_cylinders(self):
        self.assertEqual(len(named(self.scene, "w16_piston_")), 16)
        self.assertEqual(len(named(self.scene, "w16_connecting_rod_")), 16)
        self.assertEqual(len(named(self.scene, "w16_crankpin_")), 16)
        self.assertEqual(len(named(self.scene, "w16_cylinder_")), 16)

    def test_crankshaft_declares_sixteen_pins_and_main_journals(self):
        shaft = one(self.scene, "w16_crankshaft")
        self.assertIsNotNone(shaft)
        self.assertEqual(shaft.meta["crankpin_count"], 16)
        self.assertGreaterEqual(shaft.meta["journal_count"], 4)
        self.assertEqual(shaft.meta["rotation_axis"], [1, 0, 0])
        self.assertEqual(len(named(self.scene, "w16_crank_journal_")),
                         self.params["bearing_count"])

    def test_each_piston_and_rod_matches_its_own_crankpin(self):
        for state in self.states:
            index = int(state["index"])
            piston = one(self.scene, f"w16_piston_{index:02d}")
            rod = one(self.scene, f"w16_connecting_rod_{index:02d}")
            pin = one(self.scene, f"w16_crankpin_{index:02d}")
            self.assertIsNotNone(piston)
            self.assertIsNotNone(rod)
            self.assertIsNotNone(pin)
            self.assertLess(math.dist(rod.meta["crankpin_centre_mm"],
                                      pin.meta["crankpin_centre_mm"]), 1e-3)
            self.assertLess(math.dist(rod.meta["piston_pin_mm"],
                                      piston.meta["piston_pin_mm"]), 1e-3)
            self.assertAlmostEqual(
                math.dist(rod.meta["crankpin_centre_mm"],
                          rod.meta["piston_pin_mm"]),
                state["rod_length_mm"], places=3)
            self.assertAlmostEqual(piston.meta["s_mm"], state["s_mm"],
                                   places=4)
            self.assertEqual(piston.meta["index"], index)

    def test_two_synchronous_turbo_assemblies(self):
        for suffix in ("_rotor", "_wheel", "_housing", "_shaft"):
            self.assertEqual(
                len(named(self.scene, f"w16_turbo_1{suffix}")), 1, suffix)
            self.assertEqual(
                len(named(self.scene, f"w16_turbo_2{suffix}")), 1, suffix)
        rotors = [one(self.scene, "w16_turbo_1_rotor"),
                  one(self.scene, "w16_turbo_2_rotor")]
        first, second = (motion(rotor) for rotor in rotors)
        self.assertEqual(first["status"], "inferred")
        self.assertEqual(first["rate_deg_s"], self.params["turbo_speed_rpm"] * 6.0)
        self.assertEqual(first["rate_deg_s"], second["rate_deg_s"])
        self.assertEqual(first["axis"], second["axis"])

    def test_inclined_tourbillon_uses_the_requested_angle(self):
        incline = self.params["tourbillon_incline_deg"]
        radians = math.radians(incline)
        expected_axis = [0.0, math.sin(radians), math.cos(radians)]
        for name in ("w16_tourbillon_cage", "w16_tourbillon_carrier",
                     "w16_tourbillon_balance"):
            part = one(self.scene, name)
            self.assertIsNotNone(part, name)
            self.assertAlmostEqual(part.meta["incline_deg"], incline)
            for actual, expected in zip(part.meta["rotation_axis"], expected_axis):
                self.assertAlmostEqual(actual, expected, places=5)
        self.assertIsNotNone(one(self.scene, "w16_tourbillon_jewel"))
        self.assertGreaterEqual(
            len(named(self.scene, "w16_tourbillon_support_")), 2)

    def test_crankshaft_and_crankpins_share_one_rotation(self):
        crank = motion(one(self.scene, "w16_crankshaft"))
        rate = self.params["crank_speed_rpm"] * 6.0
        self.assertEqual(crank["kind"], "rotate")
        self.assertEqual(crank["axis"], [1, 0, 0])
        self.assertEqual(crank["rate_deg_s"], rate)
        for part in named(self.scene, "w16_crankpin_"):
            self.assertEqual(motion(part)["kind"], "rotate")
            self.assertEqual(motion(part)["rate_deg_s"], rate)
            self.assertEqual(motion(part)["axis"], [1, 0, 0])

    def test_pistons_and_rods_translate_on_crank_derived_phase(self):
        rate = self.params["crank_speed_rpm"] * 6.0
        for state in self.states:
            index = int(state["index"])
            for prefix in ("w16_piston_", "w16_connecting_rod_"):
                part = one(self.scene, f"{prefix}{index:02d}")
                meta = motion(part)
                self.assertEqual(meta["kind"], "translate")
                self.assertEqual(meta["status"], "inferred")
                self.assertIn("presentation", meta["note"].lower())
                self.assertAlmostEqual(meta["frequency_hz"], rate / 360.0,
                                       places=4)
                self.assertAlmostEqual(meta["amplitude_deg"],
                                       self.params["crank_radius_mm"])
                expected_phase = (state["crank_phase_deg"]
                                  - state["bank_angle_deg"] + 90.0) % 360.0
                self.assertAlmostEqual(meta["phase_deg"], expected_phase,
                                       places=4)
                for actual, expected in zip(meta["axis"], state["axis"]):
                    self.assertAlmostEqual(actual, expected, places=4)

    def test_motion_metadata_is_exported_as_gltf_translate_extras(self):
        piston = one(self.scene, "w16_piston_01")
        gltf = M.to_gltf([piston])
        extras = gltf["nodes"][0]["extras"]["motion"]
        self.assertEqual(extras["kind"], "translate")
        self.assertEqual(extras["status"], "inferred")
        self.assertIn("presentation", extras["note"].lower())
        self.assertGreater(extras["amplitude_deg"], 0.0)

    def test_static_pose_is_deterministic_and_independent_of_motion(self):
        before = {part.name: part.bounds() for part in self.scene["parts"]}
        rebuilt = parts.build_scene(self.spec, "high")
        after = {part.name: part.bounds() for part in rebuilt["parts"]}
        for name in before:
            if name.startswith("w16_"):
                self.assertEqual(before[name], after[name], name)

    def test_viewer_translation_restores_the_static_transform(self):
        source = (ROOT / "web" / "viewer3d.js").read_text(encoding="utf-8")
        self.assertIn('motion.kind === "translate"', source)
        self.assertIn("basePosition", source)
        self.assertIn("resetMotionParts()", source)
        self.assertRegex(source, r"part\.position\.copy\(motion\.basePosition\)")


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = benchmark_spec()
        cls.scene = benchmark_scene()

    def test_all_automaton_checks_pass_and_are_tagged_inferred(self):
        rows = automata.validate_automaton(self.spec, self.scene)
        ids = {row["id"] for row in rows}
        self.assertIn("automaton.crank_slider_closure", ids)
        self.assertIn("automaton.crystal_clearance", ids)
        self.assertIn("automaton.motion_phase", ids)
        self.assertEqual(automata.hard_failures(self.spec, self.scene), [])
        for row in rows:
            self.assertEqual(row["status"], "inferred")
            self.assertTrue(row["passed"], row["id"] + ": " + row["detail"])

    def test_assembled_benchmark_has_zero_verifier_hard_failures(self):
        checks = verify(self.spec, self.scene)
        failures = [row["id"] for row in checks if row["passed"] is False]
        self.assertEqual(failures, [])
        self.assertEqual(summary(checks)["fail"], 0)
        stack_check = next(row for row in checks
                           if row["id"] == "geometry.complication_stack")
        self.assertTrue(stack_check["passed"])

    def test_validation_detects_a_broken_slider_closure(self):
        scene = copy.deepcopy(self.scene)
        piston = named(scene, "w16_piston_")[0]
        piston.meta["s_mm"] = float(piston.meta["s_mm"]) + 0.4
        self.assertIn("automaton.crank_slider_closure",
                      automata.hard_failures(self.spec, scene))

    def test_validation_detects_a_missing_connecting_rod(self):
        scene = copy.deepcopy(self.scene)
        rod = named(scene, "w16_connecting_rod_")[0]
        scene["parts"] = [part for part in scene["parts"]
                          if part is not rod]
        failures = automata.hard_failures(self.spec, scene)
        self.assertIn("automaton.rods", failures)
        self.assertIn("automaton.rod_topology", failures)

    def test_validation_detects_desynchronised_turbos(self):
        scene = copy.deepcopy(self.scene)
        rotor = one(scene, "w16_turbo_2_rotor")
        rotor.meta["motion"]["rate_deg_s"] += 10.0
        self.assertIn("automaton.motion_phase",
                      automata.hard_failures(self.spec, scene))

    def test_validation_detects_a_part_outside_the_floor(self):
        scene = copy.deepcopy(self.scene)
        guide = named(scene, "w16_cylinder_")[0]
        guide.translated(0.0, 0.0, -10.0)
        self.assertIn("automaton.crystal_clearance",
                      automata.hard_failures(self.spec, scene))

    def test_validation_requires_a_presentation_note(self):
        scene = copy.deepcopy(self.scene)
        piston = named(scene, "w16_piston_")[0]
        piston.meta["motion"]["note"] = ""
        self.assertIn("automaton.motion_phase",
                      automata.hard_failures(self.spec, scene))


class StarterAndPresentationTests(unittest.TestCase):
    def test_benchmark_is_separate_from_the_source_catalogue(self):
        self.assertIn(BENCHMARK, benchmark_ids())
        self.assertEqual(list(BENCHMARK_BUILDERS), benchmark_ids())
        self.assertNotIn(BENCHMARK, starter_ids())
        self.assertEqual(len(starter_catalog()), 5)
        self.assertEqual(DEFAULT_STARTER, "jacob-opera-vantara")
        rows = benchmark_catalog()
        self.assertEqual([row["id"] for row in rows], benchmark_ids())
        row = rows[0]
        self.assertEqual(row["brand"], "Original benchmark")
        self.assertFalse(row["default"])
        self.assertEqual(row["source_ids"], [])
        self.assertEqual(row["source_url"], "")
        self.assertEqual(row["id"], BENCHMARK)

    def test_benchmark_resolves_through_the_normal_starter_entry_point(self):
        spec = build_starter(BENCHMARK)
        self.assertEqual(spec.get("movement.complications"),
                         {automata.W16_COMPLICATION: {}})
        self.assertEqual(spec.get("meta.name"), "W16 Atelier Automaton")
        self.assertEqual(spec.get("meta.source_url"), "")
        self.assertEqual(spec.get("case.diameter_mm"), 50.0)
        errors = [row for row in spec.validate() if row["level"] == "error"]
        self.assertEqual(errors, [])

    def test_module_registration_is_inferred_and_fits_the_stack(self):
        self.assertIn(automata.W16_COMPLICATION, MODULES)
        module = MODULES[automata.W16_COMPLICATION]
        self.assertGreater(module["height_mm"], 0.0)
        self.assertGreater(module["torque_uW"], 0.0)
        self.assertIn("crank-slider", module["description"].lower())
        spec = benchmark_spec()
        stack = spec.get("derived.stack") or {}
        self.assertLessEqual(module["height_mm"],
                             stack["movement_to_dial_gap_mm"] + 1e-9)

    def test_no_brand_names_or_endorsement_claims_in_the_w16_benchmark(self):
        spec = build_starter(BENCHMARK)
        text = " ".join([
            str(spec.get("meta.name") or ""),
            str(spec.get("meta.notes") or ""),
            str(spec.get("meta.source_url") or ""),
            " ".join(str(row.get("description", ""))
                     for row in benchmark_catalog()
                     if row["id"] == BENCHMARK),
        ]).lower()
        for banned in ("bugatti", "jacob", "chiron"):
            self.assertNotIn(banned, text)
        self.assertIn("not affiliated", text)
        self.assertIn("no logos", text)

    def test_chiron_benchmark_is_separate_and_documented(self):
        chiron_id = "bugatti-chiron-tourbillon"
        self.assertIn(chiron_id, benchmark_ids())
        self.assertNotIn(chiron_id, starter_ids())
        spec = build_starter(chiron_id)
        self.assertEqual(spec.get("meta.name"), "Bugatti Chiron Tourbillon")
        self.assertEqual(spec.get("movement.calibre_id"), "JCAM37")
        self.assertEqual(spec.get("movement.power_reserve_h"), 60.0)
        self.assertEqual(spec.get("movement.jewels"), 51)
        self.assertEqual(spec.get("case.diameter_mm"), 55.0)
        self.assertEqual(spec.get("case.thickness_mm"), 22.0)
        self.assertEqual(spec.get("case.water_resistance_m"), 30)
        self.assertEqual(spec.get("automata.tourbillon_incline_deg"), 30.0)
        self.assertEqual(spec.get("movement.complications"),
                         {automata.W16_COMPLICATION: {}})
        self.assertTrue(spec.get("custom.features"))
        note = str(spec.get("meta.notes") or "").lower()
        for fact in ("jcam37", "578", "51", "60-hour", "21,600", "55 x 44",
                     "22 mm", "30 m", "72-piece"):
            self.assertIn(fact, note)
        self.assertIn("no affiliation", note)
        self.assertIn("no logos", note)
        self.assertEqual([row for row in spec.validate()
                          if row["level"] == "error"], [])
        row = next(row for row in benchmark_catalog() if row["id"] == chiron_id)
        self.assertEqual(row["brand"], "Bugatti")
        self.assertEqual(row["source_url"],
                         "https://jacobandco.com/timepieces/bugatti-chiron-tourbillon")

    def test_benchmark_catalogue_lists_inferred_parameters(self):
        row = benchmark_catalog()[0]
        self.assertTrue(any(path.startswith("automata.")
                            for path in row["inferred_fields"]))
        self.assertTrue(row["limitations"])
        self.assertIn("no manufacturer affiliation",
                      " ".join(row["limitations"]).lower())


if __name__ == "__main__":
    unittest.main()
