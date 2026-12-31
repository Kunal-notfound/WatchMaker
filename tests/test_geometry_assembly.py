"""Targeted geometry and assembly contracts for the default Vantara study.

These tests pin the presentation-grade geometry that was added to the existing
WatchCAD pipeline: real drilled plates and dial apertures, enclosed complication
volumes, mounted wheels, a complete case, canonical view manifests, and the
approval/revision fences around canonical edits.  The checks deliberately do
not claim solid-kernel validity or factory CAD accuracy.
"""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchcad import api, assembly, interference, mesh as M, parts
from watchcad.solver import solve
from watchcad.starters import BUILDERS, DEFAULT_STARTER, build_starter
from watchcad.store import ConversationStore
from watchcad.verify import summary, verify

VANTARA = DEFAULT_STARTER


def solved_vantara():
    solved, _ = solve(build_starter(VANTARA))
    return solved


def by_name(scene: dict, name: str):
    return next((part for part in scene.get("parts", [])
                 if getattr(part, "name", "") == name), None)


def centre_xy(part) -> tuple[float, float]:
    box = part.bounds()
    return ((box["min"][0] + box["max"][0]) / 2,
            (box["min"][1] + box["max"][1]) / 2)


def path_value(document: dict, path: str):
    node = document
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def dome_inner_z(stack: dict, x: float, y: float) -> float:
    """Height of the spherical inner sapphire surface at a planar point."""
    radius = float(stack.get("crystal_dome_sphere_radius_mm") or 0.0)
    center_z = float(stack.get("crystal_dome_sphere_center_z_mm") or 0.0)
    r = math.hypot(x, y)
    return center_z + math.sqrt(max(0.0, radius * radius - r * r))


def max_dome_violation(stack: dict, part, min_gap: float = 0.05) -> float:
    """Largest amount by which a mesh vertex crosses the inner dome - gap."""
    worst = None
    for x, y, z in part.verts:
        gap = dome_inner_z(stack, x, y) - z
        if worst is None or gap < worst:
            worst = gap
    return 0.0 if worst is None else max(0.0, min_gap - worst)


def scene_digest(payload: dict) -> str:
    raw = json.dumps([{
        "name": row.get("name"),
        "role": row.get("role"),
        "bounds": row.get("bounds"),
        "verts": row.get("verts"),
        "faces": row.get("faces"),
    } for row in payload.get("parts", [])], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class VantaraGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = solved_vantara()
        cls.stack = cls.spec.get("derived.stack") or {}
        cls.scene = parts.build_scene(cls.spec, "low")

    def test_solved_dimensions_keep_sources_and_conflicts_visible(self):
        self.assertEqual(self.spec.get("case.diameter_mm"), 49.0)
        self.assertEqual(self.spec.get("case.thickness_mm"), 20.0)
        self.assertEqual(self.spec.get("dial.diameter_mm"), 44.8)
        self.assertEqual(self.spec.get("movement.width_mm"), 37.0)
        self.assertEqual(self.spec.get("movement.height_mm"), 4.6)
        self.assertEqual(self.spec.get("movement.winding"), "manual")
        self.assertEqual(self.spec.get("movement.power_reserve_h"), 50.0)
        self.assertEqual(
            self.spec.provenance.get("case.diameter_mm", {}).get("tag"), "sourced")
        self.assertEqual(
            self.spec.provenance.get("case.thickness_mm", {}).get("tag"), "inferred")
        # Neither published calibre nor conflicting case metal may be silently
        # selected and written into the canonical document.
        self.assertEqual(self.spec.get("movement.calibre_id"), "")
        self.assertEqual(self.spec.get("movement.base_calibre"), "")
        # Case metal conflicts (rose gold vs white gold); we keep a visual
        # fidelity choice but mark it visual_only, never a certificate.
        self.assertEqual(self.spec.get("case.material"), "18k rose gold")
        self.assertEqual(
            self.spec.provenance.get("case.material", {}).get("tag"), "visual_only")
        self.assertIn("conflict", str(self.spec.provenance.get("case.material", {}).get("note", "")).lower())
        self.assertEqual(self.spec.get("case.caseback"), "screw-down exhibition")
        complications = self.spec.get("movement.complications") or {}
        self.assertIn("triple-axis-tourbillon", complications)
        self.assertIn("music-box", complications)

    def test_inferred_motion_is_present_and_exported(self):
        moving = [part for part in self.scene.get("parts", [])
                  if isinstance(getattr(part, "meta", {}).get("motion"), dict)]
        self.assertGreaterEqual(len(moving), 20)
        for part in moving:
            motion = part.meta["motion"]
            self.assertEqual(motion["status"], "inferred")
            self.assertIn(motion["kind"], ("rotate", "oscillate"))
            self.assertEqual(len(motion["axis"]), 3)
            self.assertGreater(sum(value * value for value in motion["axis"]), 0.5)
            self.assertEqual(len(motion["center_mm"]), 3)
            self.assertTrue(all(math.isfinite(value)
                                for value in motion["center_mm"]))
            self.assertTrue(math.isfinite(motion["rate_deg_s"]))
            self.assertTrue(math.isfinite(motion["amplitude_deg"]))
            self.assertTrue(math.isfinite(motion["frequency_hz"]))
        names = {part.name for part in moving}
        self.assertTrue({"barrel_wheel", "escape_wheel", "tourbillon_middle_carrier",
                         "music_box_drum", "music_box_governor"}.issubset(names))
        gear = by_name(self.scene, "barrel_wheel").meta["motion"]
        tourbillon = by_name(self.scene, "tourbillon_middle_carrier").meta["motion"]
        layout = parts._vantara_layout(self.spec)
        self.assertAlmostEqual(gear["center_mm"][0], -6.78, places=2)
        self.assertAlmostEqual(tourbillon["center_mm"][0], layout["tourbillon"][0], places=2)
        self.assertAlmostEqual(tourbillon["center_mm"][1], layout["tourbillon"][1], places=2)
        self.assertNotEqual(tourbillon["axis"], [0, 0, 1])

        gltf = M.to_gltf(self.scene["parts"], "vantara", {"revision": 1})
        by_node = {node["name"]: node for node in gltf["nodes"]}
        for name in ("barrel_wheel", "tourbillon_middle_carrier",
                     "music_box_drum", "music_box_pin_1_1"):
            exported = by_node[name]["extras"].get("motion")
            self.assertIsInstance(exported, dict, name)
            self.assertEqual(exported["status"], "inferred")
            self.assertEqual(exported["center_mm"],
                             by_name(self.scene, name).meta["motion"]["center_mm"])
        static = by_node["case_mid"]["extras"]
        self.assertNotIn("motion", static)

        report = assembly.build_assembly(self.spec, scene=self.scene)
        summary_motion = report["motion"]
        self.assertEqual(summary_motion["status"], "inferred")
        self.assertEqual(summary_motion["count"], len(moving))
        self.assertEqual({row["part"] for row in summary_motion["parts"]}, names)

    def test_visual_layout_uses_six_oclock_tourbillon_twin_drums_and_camo(self):
        layout = parts._vantara_layout(self.spec)
        self.assertAlmostEqual(tuple(layout["tourbillon"])[0], 0.0, places=2)
        self.assertLess(tuple(layout["tourbillon"])[1], 0.0)
        self.assertGreater(layout["time_subdial"][1], 0.0)
        self.assertEqual(len(layout["music_boxes"]), 2)
        self.assertAlmostEqual(float(layout["music_tilt_deg"]), 20.0, places=3)
        names = {part.name for part in self.scene["parts"]}
        required = {"time_subdial", "time_subdial_ring", "music_box_drum_2",
                    "music_box_comb_2", "music_box_governor_2", "camo_dark",
                    "camo_mid", "camo_light", "camo_bright",
                    "vantara_throne_base", "vantara_figurine_body",
                    "vantara_lion_body", "vantara_tiger_body",
                    "vantara_piano_body", "vantara_piano_tiger_body",
                    "vantara_elephant_head", "vantara_elephant_trunk",
                    "vantara_elephant_tusk_l", "vantara_stage_gear_upper",
                    "vantara_stage_bridge_upper", "vantara_stage_jewel_upper",
                    "crown_violin_body", "crown_violin_strings", "pusher",
                    "strap_scales_green", "strap_stitching",
                    "dial_music_drum_upper_barrel"}
        self.assertEqual(sorted(name for name in required if name not in names), [])

        tourbillon = by_name(self.scene, "tourbillon_outer_carrier")
        tx, ty = centre_xy(tourbillon)
        self.assertAlmostEqual(tx, layout["tourbillon"][0], places=2)
        self.assertAlmostEqual(ty, layout["tourbillon"][1], places=2)
        for index, (want_x, want_y) in enumerate(layout["music_boxes"], 1):
            drum = by_name(self.scene,
                           "music_box_drum" if index == 1 else f"music_box_drum_{index}")
            got_x, got_y = centre_xy(drum)
            self.assertAlmostEqual(got_x, want_x, places=2)
            self.assertAlmostEqual(got_y, want_y, places=2)
            self.assertAlmostEqual(abs(float(drum.meta["tilt_deg"])), 20.0, places=2)

        hand = by_name(self.scene, "hour_hand")
        # The hand's pivot, not its bounding-box centre, is mounted on the
        # off-centre dial; a pointer-shaped hand is intentionally asymmetric.
        hx, hy = hand.meta["time_dial_center_mm"]
        self.assertAlmostEqual(hx, layout["time_subdial"][0], places=2)
        self.assertAlmostEqual(hy, layout["time_subdial"][1], places=2)
        self.assertEqual(hand.meta.get("placement"), "off_centre_time_dial")

        camo = [part for part in self.scene["parts"]
                if part.meta.get("motif") == "green_camouflage_gemstone_motif"]
        self.assertGreaterEqual(len(camo), 3)
        for part in camo:
            self.assertEqual(part.meta.get("provenance_tag"), "visual_only")
            self.assertFalse(part.meta.get("material_claim"))
            self.assertEqual(M.validate_mesh(part), [], part.name)
            self.assertGreater(part.bounds()["size"][2], 0.15, part.name)
            self.assertAlmostEqual(max_dome_violation(self.stack, part), 0.0,
                                   places=4, msg=part.name)
        case_camo = [part for part in self.scene["parts"]
                     if part.meta.get("motif") == "green_camouflage_case_motif"]
        self.assertGreaterEqual(len(case_camo), 2)
        for part in case_camo:
            self.assertEqual(part.role, "case")
        subdial = by_name(self.scene, "time_subdial")
        self.assertEqual(subdial.meta.get("provenance_tag"), "visual_only")
        self.assertAlmostEqual(max_dome_violation(self.stack, subdial), 0.0,
                               places=4)
        sculpt_names = ("vantara_throne_base", "vantara_figurine_body",
                        "vantara_lion_body", "vantara_tiger_body",
                        "vantara_piano_body", "vantara_piano_tiger_body")
        display_r = parts._display_dial_radius(self.spec)
        for name in sculpt_names:
            part = by_name(self.scene, name)
            self.assertIsNotNone(part, name)
            self.assertEqual(part.role, "custom", name)
            self.assertEqual(part.meta.get("provenance_tag"), "visual_only")
            self.assertFalse(part.meta.get("material_claim"))
            self.assertIsNone(part.texture, name)
            self.assertIsNone(part.uvs, name)
            self.assertEqual(M.validate_mesh(part), [], name)
            self.assertEqual(part.meta["sculpt"]["method"],
                             "reference_guided_3d_sculpt", name)
            self.assertEqual(part.meta["sculpt"]["solid"], True, name)
            self.assertGreater(len(part.verts), 20, name)
            self.assertGreater(len(part.faces), 20, name)
            self.assertGreater(part.bounds()["size"][2], 0.05, name)
            self.assertAlmostEqual(max_dome_violation(self.stack, part), 0.0,
                                   places=4, msg=name)
            for x, y, _ in part.verts:
                self.assertLessEqual(math.hypot(x, y), display_r - 0.10, name)

        sculpt_parts = [part for part in self.scene["parts"]
                        if part.meta.get("motif", "").startswith("vantara_scene_")]
        self.assertGreaterEqual(len(sculpt_parts), 45)
        self.assertGreaterEqual(len({part.color for part in sculpt_parts}), 12)
        for part in sculpt_parts:
            self.assertEqual(part.role, "custom", part.name)
            self.assertIsNone(part.texture, part.name)
            self.assertEqual(M.validate_mesh(part), [], part.name)
            self.assertAlmostEqual(max_dome_violation(self.stack, part), 0.0,
                                   places=4, msg=part.name)
            for x, y, _ in part.verts:
                self.assertLessEqual(math.hypot(x, y), display_r - 0.10,
                                     part.name)
        motif_parts = {part.meta.get("motif") for part in sculpt_parts}
        self.assertIn("vantara_scene_elephant", motif_parts)
        elephant_parts = [part for part in sculpt_parts
                          if part.meta.get("motif") == "vantara_scene_elephant"]
        self.assertGreaterEqual(len(elephant_parts), 12)
        subdial = by_name(self.scene, "time_subdial")
        sub_box = subdial.bounds()
        sub_centre = ((sub_box["min"][0] + sub_box["max"][0]) / 2,
                      (sub_box["min"][1] + sub_box["max"][1]) / 2)
        sub_radius = (sub_box["max"][0] - sub_box["min"][0]) / 2
        for part in elephant_parts:
            self.assertEqual(part.meta.get("provenance_tag"), "visual_only")
            for x, y, _ in part.verts:
                self.assertLessEqual(
                    math.hypot(x - sub_centre[0], y - sub_centre[1]),
                    sub_radius + 0.02, part.name)
        self.assertIn("vantara_scene_figurine", motif_parts)
        self.assertIn("vantara_scene_piano", motif_parts)
        self.assertIn("vantara_scene_piano_tiger", motif_parts)
        self.assertIn("vantara_scene_plaque", motif_parts)

        drum_names = ("dial_music_drum_upper_barrel",
                      "dial_music_drum_lower_barrel")
        drums = [by_name(self.scene, name) for name in drum_names]
        self.assertEqual(len(drums), 2)
        for suffix in ("upper", "lower"):
            for tail in ("barrel", "pave", "caps", "bands", "hubs"):
                name = f"dial_music_drum_{suffix}_{tail}"
                part = by_name(self.scene, name)
                self.assertIsNotNone(part, name)
                self.assertEqual(part.role, "custom", name)
                self.assertEqual(part.meta.get("provenance_tag"), "visual_only")
                self.assertIsNone(part.texture, name)
                self.assertEqual(M.validate_mesh(part), [], name)
                self.assertGreater(len(part.faces), 10, name)
                self.assertAlmostEqual(max_dome_violation(self.stack, part),
                                       0.0, places=4, msg=name)
                for x, y, _ in part.verts:
                    self.assertLessEqual(math.hypot(x, y), display_r - 0.10,
                                         name)
        for part in drums:
            barrel = part.bounds()
            self.assertGreater(barrel["size"][0], 8.0)
            self.assertGreater(barrel["size"][1], 4.5)
            self.assertGreater(barrel["size"][2], 0.5)

    def test_solved_stack_and_crystal_clearance_hold_in_both_presets(self):
        expected = {
            "z_caseback_top": 1.2, "z_plate_top": 2.4, "z_movement_top": 5.8,
            "z_complications_top": 10.3, "z_dial_bottom": 10.35,
            "z_dial_top": 10.8, "z_hands_bottom": 11.75, "z_hands_top": 12.85,
            "z_crystal_bottom": 18.8, "z_crystal_rim": 14.25,
            "z_bezel_top": 14.5, "z_case_top": 20.0, "z_crown_axis": 7.65,
        }
        for path, value in expected.items():
            self.assertAlmostEqual(float(self.stack[path]), value, places=4, msg=path)
        self.assertAlmostEqual(
            float(self.stack["crystal_dome_height_mm"]), 5.5, places=4)
        crystal = by_name(self.scene, "crystal")
        self.assertIsNotNone(crystal)
        self.assertAlmostEqual(crystal.bounds()["min"][2],
                               float(self.stack["z_crystal_rim"]), places=3)
        self.assertAlmostEqual(crystal.bounds()["max"][2],
                               float(self.stack["z_case_top"]), places=3)
        self.assertGreater(crystal.bounds()["size"][2], 5.0)
        for part in self.scene.get("parts", []):
            if part.role not in ("movement", "complication", "hand", "dial",
                                 "custom"):
                continue
            if part.name.startswith("rehaut"):
                continue
            self.assertAlmostEqual(max_dome_violation(self.stack, part), 0.0,
                                   places=4,
                                   msg=f"{part.name} protrudes through the sapphire")

        high = parts.build_scene(self.spec, "high")
        self.assertGreater(high["triangles"], self.scene["triangles"])
        for name in ("crystal", "music_box_drum", "tourbillon_middle_carrier"):
            low_part, high_part = by_name(self.scene, name), by_name(high, name)
            self.assertIsNotNone(low_part)
            self.assertIsNotNone(high_part)
            for axis in range(3):
                self.assertAlmostEqual(
                    low_part.bounds()["min"][axis], high_part.bounds()["min"][axis],
                    places=2, msg=name)
                self.assertAlmostEqual(
                    low_part.bounds()["max"][axis], high_part.bounds()["max"][axis],
                    places=2, msg=name)

    def test_complications_live_under_a_real_dial_aperture(self):
        dial = by_name(self.scene, "dial")
        self.assertIsNotNone(dial)
        apertures = dial.meta.get("apertures_mm") or []
        self.assertEqual(len(apertures), 1)
        expected = parts._vantara_layout(self.spec)["window"]
        for actual, want in zip(apertures[0], expected):
            self.assertAlmostEqual(float(actual), float(want), places=3)
        for name in ("aperture_bezel_1", "aperture_lip_1",
                     "complication_enclosure_frame", "tourbillon_carrier_post",
                     "tourbillon_upright_shaft", "music_box_base",
                     "music_box_bearing_left", "music_box_bearing_right",
                     "music_box_drum_2", "music_box_bearing_left_2",
                     "music_box_bearing_right_2"):
            self.assertIsNotNone(by_name(self.scene, name), name)

        ceiling = float(self.stack["z_dial_bottom"]) - 0.10
        floor = float(self.stack["z_movement_top"]) - 0.20
        enclosed = [part for part in self.scene["parts"]
                    if part.role == "complication"]
        self.assertGreater(len(enclosed), 10)
        for part in enclosed:
            box = part.bounds()
            self.assertLessEqual(box["max"][2], ceiling, part.name)
            self.assertGreaterEqual(box["min"][2], floor, part.name)
        for name in ("complication_enclosure_frame", "tourbillon_outer_carrier",
                     "tourbillon_middle_carrier", "tourbillon_inner_carrier",
                     "music_box_drum", "music_box_drum_2", "music_box_base"):
            self.assertEqual(by_name(self.scene, name).meta.get("enclosure"),
                             "under_dial_aperture", name)

    def test_complication_rotation_metadata_and_supports_are_coherent(self):
        layout = parts._vantara_layout(self.spec)
        tilt = math.radians(layout["music_tilt_deg"])
        checks = (
            ("tourbillon_middle_carrier", (0.0, -math.sin(math.radians(62)),
                                          math.cos(math.radians(62))),
             "tourbillon_carrier_post", layout["tourbillon"]),
            ("tourbillon_inner_carrier", (math.sin(math.radians(38)), 0.0,
                                         math.cos(math.radians(38))),
             "tourbillon_carrier_post", layout["tourbillon"]),
            ("music_box_drum", (math.cos(tilt), math.sin(tilt), 0.0),
             "music_box_bearing_left", layout["music_boxes"][0]),
            ("music_box_drum_2", (math.cos(tilt), -math.sin(tilt), 0.0),
             "music_box_bearing_left_2", layout["music_boxes"][1]),
        )
        for name, axis, support, centre in checks:
            part = by_name(self.scene, name)
            self.assertIsNotNone(part, name)
            self.assertEqual(len(part.meta.get("rotation_axis") or []), 3)
            for actual, want in zip(part.meta["rotation_axis"], axis):
                self.assertAlmostEqual(float(actual), want, places=3, msg=name)
            self.assertEqual(part.meta.get("support_part"), support)
            self.assertAlmostEqual(
                math.hypot(*part.meta.get("centre_xy_mm", (0, 0))),
                math.hypot(*centre), places=2, msg=name)
            self.assertIsNotNone(by_name(self.scene, support), support)

    def test_fit_enclosed_clamps_after_rotation_and_rejects_tall_parts(self):
        stack = {
            "z_movement_top": 5.8, "z_dial_bottom": 10.35,
            "z_crystal_bottom": 18.8,
        }
        mesh = M.disc(1.0, 0.0, 3.0, segments=16)
        mesh.rotated("x", 62)
        fitted = parts._fit_enclosed(mesh, stack, role="test")
        box = fitted.bounds()
        self.assertGreaterEqual(box["min"][2], 5.9 - 1e-3)
        self.assertLessEqual(box["max"][2], 10.2 + 1e-3)
        self.assertLessEqual(box["max"][2] - box["min"][2], 4.3 + 1e-3)
        self.assertEqual(fitted.meta.get("enclosure"), "under_dial_aperture")
        self.assertEqual(fitted.meta.get("role_group"), "test")

        too_tall = M.box(-2, -2, -10, 2, 2, 10)
        with self.assertRaises(M.MeshValidationError):
            parts._fit_enclosed(too_tall, stack)
        with self.assertRaises(ValueError):
            M.disc(1, 0, 1).rotated("diagonal", 30)

    def test_perforated_disc_has_positive_stock_and_real_openings(self):
        radius, z0, z1 = 10.0, 1.0, 2.0
        holes = [(0.0, 0.0, 2.0), (6.0, 1.0, 1.5)]
        plate = M.perforated_disc(radius, holes, z0, z1,
                                  segments=48, hole_segments=16)
        expected = math.pi * (radius ** 2 - 2.0 ** 2 - 1.5 ** 2) * (z1 - z0)
        self.assertAlmostEqual(plate.volume(), expected, delta=expected * 0.02)
        for x, y, _ in plate.verts:
            self.assertLessEqual(math.hypot(x, y), radius + 1e-6)
            for hx, hy, hr in holes:
                self.assertGreaterEqual(math.hypot(x - hx, y - hy), hr - 1e-6)
        with self.assertRaises(M.MeshValidationError):
            M.perforated_disc(0, holes, z0, z1)
        with self.assertRaises(M.MeshValidationError):
            M.perforated_disc(radius, holes, z1, z0)
        with self.assertRaises(M.MeshValidationError):
            M.perforated_disc(radius, [(9.5, 0, 1.0)], z0, z1)

    def test_movement_plate_bearings_bridges_and_gear_mounts_are_complete(self):
        names = {part.name for part in self.scene["parts"]}
        train = self.spec.get("derived.train") or {}
        nodes = [row["name"] for row in train.get("layout", [])]
        nodes += ["balance", "crown_wheel", "click"]
        required = ["mainplate", "mainplate_rim", "train_bridge",
                    "barrel_bridge", "balance_bridge"]
        for node in nodes:
            required += [f"bearing_seat_{node}", f"arbor_{node}", f"jewel_{node}",
                         f"pivot_{node}", f"support_frame_{node}"]
        missing = [name for name in dict.fromkeys(required) if name not in names]
        self.assertEqual(missing, [])

        plate = by_name(self.scene, "mainplate")
        self.assertEqual(plate.meta.get("structure"), "perforated_mainplate")
        self.assertEqual(plate.meta.get("mount_interface"), "movement_seat")
        for node in nodes:
            self.assertIn(node, plate.meta.get("support_nodes") or [])

        mounted = [part for part in self.scene["parts"]
                   if part.meta.get("mount_node")]
        self.assertGreaterEqual(len(mounted), 10)
        for part in mounted:
            node = part.meta["mount_node"]
            seat = by_name(self.scene, f"bearing_seat_{node}")
            frame = by_name(self.scene, f"support_frame_{node}")
            self.assertIsNotNone(seat, f"{part.name} has no seat")
            self.assertIsNotNone(frame, f"{part.name} has no frame")
            for actual, want in zip(part.meta["mount_xy_mm"], centre_xy(seat)):
                self.assertAlmostEqual(float(actual), want, places=2, msg=part.name)
            axis = [float(v) for v in part.meta["mount_axis"]]
            self.assertAlmostEqual(math.sqrt(sum(v * v for v in axis)), 1.0,
                                   places=3, msg=part.name)

        layout = {row["name"]: row for row in train.get("layout", [])}
        for stage in train.get("stages", []):
            driver, driven = layout[stage["driver"]], layout[stage["driven"]]
            distance = math.hypot(driver["x"] - driven["x"],
                                  driver["y"] - driven["y"])
            target = stage["module_mm"] * (
                stage["wheel_teeth"] + stage["pinion_teeth"]) / 2
            self.assertAlmostEqual(distance, target, places=3)
            self.assertAlmostEqual(distance, stage["centre_mm"], places=3)
            for name in (f"{stage['driver']}_wheel", f"{stage['driven']}_pinion"):
                gear = by_name(self.scene, name)
                self.assertIsNotNone(gear, name)
            wheel = by_name(self.scene, f"{stage['driver']}_wheel")
            pinion = by_name(self.scene, f"{stage['driven']}_pinion")
            wheel_z = (wheel.bounds()["min"][2] + wheel.bounds()["max"][2]) / 2
            pinion_z = (pinion.bounds()["min"][2] + pinion.bounds()["max"][2]) / 2
            self.assertLess(abs(wheel_z - pinion_z), 0.05, stage["driver"])

    def test_case_closes_around_the_movement_and_crystal(self):
        names = {part.name for part in self.scene["parts"]}
        required = ["case_mid", "bezel", "caseback", "crystal_gasket",
                    "movement_ring", "movement_seat", "case_inner_wall"]
        required += [f"case_mount_post_{index}" for index in range(1, 5)]
        required += [f"case_mount_screw_{index}" for index in range(1, 5)]
        required += [f"case_mount_slot_{index}" for index in range(1, 5)]
        self.assertEqual([name for name in required if name not in names], [])
        case_mid = by_name(self.scene, "case_mid")
        bezel = by_name(self.scene, "bezel")
        caseback = by_name(self.scene, "caseback")
        crystal = by_name(self.scene, "crystal")
        movement_ring = by_name(self.scene, "movement_ring")
        self.assertLessEqual(case_mid.bounds()["max"][2],
                             float(self.stack["z_case_top"]) + 1e-3)
        self.assertLessEqual(bezel.bounds()["max"][2],
                             float(self.stack["z_case_top"]) + 1e-3)
        self.assertLessEqual(caseback.bounds()["max"][2],
                             float(self.stack["z_caseback_top"]) + 0.25)
        self.assertGreaterEqual(crystal.bounds()["max"][2],
                                bezel.bounds()["max"][2] - 0.25)
        self.assertLessEqual(crystal.bounds()["size"][0],
                             bezel.bounds()["size"][0])
        movement_seat = by_name(self.scene, "movement_seat")
        inner_wall = by_name(self.scene, "case_inner_wall")
        self.assertLessEqual(movement_ring.bounds()["min"][2],
                             float(self.stack["z_caseback_top"]) + 1e-3)
        self.assertAlmostEqual(movement_ring.bounds()["max"][2],
                               float(self.stack["z_plate_top"]), places=3)
        self.assertLessEqual(movement_seat.bounds()["min"][2],
                             float(self.stack["z_caseback_top"]) + 1e-3)
        self.assertGreaterEqual(movement_seat.bounds()["max"][2],
                                float(self.stack["z_plate_top"]) + 0.1)
        self.assertGreaterEqual(inner_wall.bounds()["max"][2],
                                bezel.bounds()["min"][2] - 1e-3)

    def test_canonical_view_manifests_and_support_tree_are_consistent(self):
        report = assembly.build_assembly(self.spec, scene=self.scene)
        views = {row["id"]: row for row in report.get("views", [])}
        self.assertEqual(list(views), ["front", "rear", "section", "exploded"])
        groups = sorted(self.scene.get("tree", {}))
        for name, view in views.items():
            self.assertEqual(view.get("visible_groups"), groups, name)
            self.assertEqual(view.get("hidden_groups"), [], name)
            self.assertEqual(view.get("status"), "canonical", name)
        self.assertEqual(views["section"].get("clip"),
                         {"axis": "y", "at_mm": 0.0})
        offsets = views["exploded"].get("offsets_mm") or {}
        for group in ("Case", "Movement", "Complications", "Dial", "Hands",
                      "Crystal", "Strap"):
            self.assertIn(group, offsets)
        self.assertLess(offsets["Case"][2], offsets["Dial"][2])
        self.assertLess(offsets["Dial"][2], offsets["Hands"][2])

        names = {part.name for part in self.scene["parts"]}
        support = report.get("support_tree") or []
        self.assertGreater(len(support), 20)
        for row in support:
            self.assertIn(row["part"], names)
            if row.get("mount_node"):
                self.assertIn(f"bearing_seat_{row['mount_node']}", names)
            if row.get("support_part"):
                self.assertIn(row["support_part"], names)

    def test_interference_gates_crystal_contacts_and_keeps_nesting_detection(self):
        report = interference.interference_report(self.scene, spec=self.spec)
        data = report["summary"]
        self.assertEqual(data["status"], "pass", data)
        self.assertEqual(data["crystal_intersections"], 0)
        self.assertEqual(data["approximate_intersections"], 0)
        self.assertFalse(data["truncated"])

        outer = M.box(-10, -10, -10, 10, 10, 10)
        outer.name, outer.role = "crystal", "crystal"
        inner = M.box(-2, -2, -2, 2, 2, 2)
        inner.name, inner.role = "hand", "hand"
        nested = interference.interference_report(
            {"parts": [outer, inner], "tree": {}, "bounds": {}, "triangles": 0},
            spec=None)
        self.assertEqual(nested["summary"]["status"], "fail")
        self.assertEqual(nested["summary"]["crystal_intersections"], 1)
        self.assertTrue(nested["pairs"][0]["narrow_phase"]["intersection_detected"])

    def test_all_starters_still_verify_with_zero_hard_failures(self):
        for starter_id in BUILDERS:
            with self.subTest(starter=starter_id):
                spec, _ = solve(build_starter(starter_id))
                scene = parts.build_scene(spec, "low")
                self.assertEqual(summary(verify(spec, scene))["fail"], 0)


class GeometryAssemblyApiTests(unittest.TestCase):
    """Persistence and canonical mutation paths for the generated geometry."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "geometry.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.store.close()
        api.STORE = cls.old_store
        cls.tmp.cleanup()

    def setUp(self):
        self.session = "geometry-" + self._testMethodName

    def request(self, path: str, body: dict | None = None, session: str | None = None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": session or self.session},
            method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def reset(self, starter: str = VANTARA):
        status, payload = self.request("/api/reset", {"starter": starter})
        self.assertEqual(status, 200, payload)
        return payload

    def scene(self, session: str | None = None):
        status, payload = self.request("/api/scene?quality=low", session=session)
        self.assertEqual(status, 200, payload)
        return payload

    def test_persisted_design_reloads_the_same_generated_geometry(self):
        status, created = self.request("/api/designs", {
            "starter": VANTARA, "name": "Geometry Reload",
        })
        self.assertEqual(status, 200, created)
        design_session = created["session_id"]
        status, changed = self.request("/api/set", {
            "path": "case.diameter_mm", "value": 48.0,
            "label": "geometry persistence test",
        }, session=design_session)
        self.assertEqual(status, 200, changed)
        checksum = changed["spec"]["data"]["derived"]["checksum"]
        revision = changed["revision"]
        before = self.scene(design_session)
        self.assertEqual(before["checksum"], checksum)
        self.assertEqual(before["revision"], revision)
        self.assertGreater(before["triangles"], 1000)
        self.assertIn("Dial", before["tree"])
        names = {row["name"] for row in before["parts"]}
        for name in ("mainplate", "dial", "aperture_bezel_1",
                     "tourbillon_middle_carrier", "music_box_drum", "caseback"):
            self.assertIn(name, names)
        digest = scene_digest(before)
        case_max = next(row["bounds"]["max"][0] for row in before["parts"]
                        if row["name"] == "case_mid")

        status, opened = self.request("/api/designs/open", {
            "session_id": design_session,
        }, session="geometry-reload")
        self.assertEqual(status, 200, opened)
        self.assertEqual(opened["state"]["spec"]["data"]["derived"]["checksum"],
                         checksum)
        self.assertEqual(opened["state"]["revision"], revision)
        # Opening switches the caller to the persisted design session; the
        # returned id is the one subsequent scene requests must use.
        reload_session = opened["session_id"]
        after = self.scene(reload_session)
        self.assertEqual(after["checksum"], checksum)
        self.assertEqual(scene_digest(after), digest)
        reloaded_case_max = next(row["bounds"]["max"][0] for row in after["parts"]
                                 if row["name"] == "case_mid")
        self.assertAlmostEqual(reloaded_case_max, case_max, places=3)

    def test_approval_revision_fence_and_exact_geometry_rollback(self):
        baseline = self.reset()
        status, changed = self.request("/api/set", {
            "path": "case.diameter_mm", "value": 45.0,
            "label": "temporarily depart from sourced diameter",
        })
        self.assertEqual(status, 200, changed)
        before_checksum = changed["spec"]["data"]["derived"]["checksum"]
        before_revision = changed["revision"]
        before_scene = self.scene()
        before_digest = scene_digest(before_scene)
        before_case = next(row["bounds"]["max"][0] for row in before_scene["parts"]
                           if row["name"] == "case_mid")

        status, payload = self.request("/api/intelligence/assembly/build", {
            "query": "Opera Vantara", "expected_revision": before_revision + 99,
        })
        self.assertEqual(status, 409, payload)
        status, payload = self.request("/api/intelligence/assembly/build", {
            "query": "Opera Vantara",
        })
        self.assertEqual(status, 200, payload)
        report = payload["report"]
        hypothesis = report["hypotheses"]["hypotheses"][0]
        status, payload = self.request("/api/intelligence/assembly/review", {
            "id": report["id"], "hypothesis_id": hypothesis["id"],
            "decision": "accepted", "evidence": "published diameter is 49 mm",
        })
        self.assertEqual(status, 200, payload)

        status, payload = self.request("/api/intelligence/apply", {
            "id": report["id"], "reviewed": True, "approved": False,
            "note": "apply the sourced case diameter",
            "expected_revision": before_revision,
        })
        self.assertEqual(status, 400, payload)
        status, payload = self.request("/api/intelligence/apply", {
            "id": report["id"], "reviewed": True, "approved": True,
            "note": "apply the sourced case diameter",
            "expected_revision": before_revision + 99,
        })
        self.assertEqual(status, 409, payload)
        status, payload = self.request("/api/intelligence/apply", {
            "id": report["id"], "reviewed": True, "approved": True,
            "note": "apply the sourced case diameter",
            "expected_revision": before_revision,
        })
        self.assertEqual(status, 200, payload)
        self.assertIn("case.diameter_mm", payload["intelligence_commit"]["applied"])
        self.assertEqual(payload["spec"]["data"]["case"]["diameter_mm"], 49.0)
        self.assertGreater(payload["revision"], before_revision)
        self.assertNotEqual(payload["checksum"], before_checksum)
        applied_scene = self.scene()
        applied_case = next(row["bounds"]["max"][0]
                            for row in applied_scene["parts"]
                            if row["name"] == "case_mid")
        self.assertGreater(applied_case, before_case + 1.0)

        commit = payload["intelligence_commit"]
        status, payload = self.request("/api/intelligence/rollback", {
            "id": commit["id"], "approved": True,
            "note": "revert the geometry apply",
            "expected_revision": payload["revision"] + 99,
        })
        self.assertEqual(status, 409, payload)
        status, state = self.request("/api/state")
        self.assertEqual(status, 200)
        status, payload = self.request("/api/intelligence/rollback", {
            "id": commit["id"], "approved": True,
            "note": "revert the geometry apply",
            "expected_revision": state["revision"],
        })
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["rollback"]["checksum_restored"])
        self.assertEqual(payload["checksum"], before_checksum)
        self.assertEqual(payload["spec"]["data"]["case"]["diameter_mm"], 45.0)
        restored = self.scene()
        self.assertEqual(scene_digest(restored), before_digest)
        self.assertEqual(
            next(row["bounds"]["max"][0] for row in restored["parts"]
                 if row["name"] == "case_mid"),
            before_case,
        )
        self.assertEqual(baseline["spec"]["data"]["case"]["diameter_mm"], 49.0)


if __name__ == "__main__":
    unittest.main()
