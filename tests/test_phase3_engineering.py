"""Phase 3 tests: assembly reporting, interference, calibre envelopes and kernel honesty.

These tests deliberately use synthetic nested boxes to prove containment
detection, and check that every engineering endpoint is report-only: canonical
revision and checksum stay unchanged until an explicit reconstruction commit.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchcad import api, calibre_geometry, interference, kernel, mesh
from watchcad import movements as movement_db
from watchcad.schema import Spec
from watchcad.solver import solve
from watchcad.store import ConversationStore


def solved_spec() -> Spec:
    spec, _ = solve(Spec())
    return spec


def box_part(name: str, role: str, bounds):
    part = mesh.Mesh(name, role=role)
    built = mesh.box(*bounds)
    part.verts, part.faces = built.verts, built.faces
    return part


class AssemblyReportTests(unittest.TestCase):
    def setUp(self):
        self.spec = solved_spec()
        from watchcad.parts import build_scene
        self.scene = build_scene(self.spec, "high")

    def test_assembly_report_is_complete_and_additive(self):
        report = interference.assembly_report(self.scene, spec=self.spec)
        self.assertEqual(report["part_count"], len(self.scene["parts"]))
        self.assertEqual(report["triangle_count"], self.scene["triangles"])
        self.assertEqual(report["tree"], self.scene["tree"])
        self.assertEqual(report["checksum"], self.spec.get("derived.checksum"))
        first = report["parts"][0]
        for key in ("name", "role", "functional_parent", "material", "color",
                    "triangles", "bounds_mm", "approx_position_mm", "pose_source"):
            self.assertIn(key, first)
        self.assertEqual(first["pose_source"],
                         "bounding-box centre of already-placed mesh vertices")
        self.assertTrue(any("no step" in note.lower()
                            for note in report["notes"]))


class InterferenceTests(unittest.TestCase):
    def test_aabb_relation_far_near_and_overlap(self):
        clearance = 0.05
        far = interference._aabb_relation(
            {"min": [0, 0, 0], "max": [1, 1, 1]},
            {"min": [5, 0, 0], "max": [6, 1, 1]}, clearance)
        self.assertEqual(far["relation"], "far")
        self.assertFalse(far["overlap"])
        near = interference._aabb_relation(
            {"min": [0, 0, 0], "max": [1, 1, 1]},
            {"min": [1.03, 0, 0], "max": [2, 1, 1]}, clearance)
        self.assertEqual(near["relation"], "near")
        self.assertFalse(near["overlap"])
        overlap = interference._aabb_relation(
            {"min": [0, 0, 0], "max": [2, 2, 2]},
            {"min": [1, 1, 1], "max": [3, 3, 3]}, clearance)
        self.assertEqual(overlap["relation"], "overlap")
        self.assertTrue(overlap["overlap"])

    def test_point_in_mesh_parity_detects_nested_box(self):
        outer = box_part("outer", "case", (-10, -10, -10, 10, 10, 10))
        triangles = interference._sample_faces(outer, 200)
        self.assertTrue(interference._point_in_mesh((0.0, 0.0, 0.0), triangles))
        self.assertFalse(interference._point_in_mesh((20.0, 0.0, 0.0), triangles))

    def test_nested_closed_part_is_reported_as_intersection(self):
        outer = box_part("outer", "case", (-10, -10, -10, 10, 10, 10))
        inner = box_part("inner", "hand", (-2, -2, -2, 2, 2, 2))
        scene = {"parts": [outer, inner], "tree": {}, "bounds": {}, "triangles": 0}
        report = interference.interference_report(scene, spec=None)
        self.assertEqual(report["summary"]["status"], "review")
        self.assertEqual(report["summary"]["approximate_intersections"], 1)
        pair = report["pairs"][0]
        self.assertEqual(pair["aabb_relation"], "overlap")
        self.assertTrue(pair["narrow_phase"]["intersection_detected"])
        self.assertTrue(any("vertex_inside" in key
                            for item in pair["narrow_phase"]["intersections"]
                            for key in item))
        self.assertEqual(report["provenance"], "calculated_sample")

    def test_separated_boxes_are_far_and_not_reported(self):
        left = box_part("left", "case", (-2, -2, -2, 2, 2, 2))
        right = box_part("right", "hand", (30, 30, 30, 40, 40, 40))
        scene = {"parts": [left, right], "tree": {}, "bounds": {}, "triangles": 0}
        report = interference.interference_report(scene, spec=None)
        self.assertEqual(report["pairs"], [])
        self.assertEqual(report["summary"]["status"], "pass")

    def test_expected_contacts_are_suppressed_unless_opted_in(self):
        # Same-role nested sub-assembly: suppressed by default.
        outer = box_part("outer", "movement", (-8, -8, -2, 8, 8, 2))
        inner = box_part("inner", "movement", (-2, -2, -1, 2, 2, 1))
        scene = {"parts": [outer, inner], "tree": {}, "bounds": {}, "triangles": 0}
        default = interference.interference_report(scene, spec=None)
        self.assertTrue(default["pairs"][0]["expected_interface"])
        self.assertIsNone(default["pairs"][0]["narrow_phase"])
        self.assertEqual(default["summary"]["status"], "pass")

        opted = interference.interference_report(scene, include_expected=True, spec=None)
        self.assertTrue(opted["pairs"][0]["narrow_phase"]["intersection_detected"])
        self.assertEqual(opted["summary"]["status"], "review")

    def test_negative_clearance_is_rejected(self):
        with self.assertRaises(interference.InterferenceError):
            interference.interference_report({"parts": []}, clearance_mm=-0.1)

    def test_starter_scene_report_is_bounded_and_read_only(self):
        spec = solved_spec()
        from watchcad.parts import build_scene
        scene = build_scene(spec, "high")
        report = interference.interference_report(scene, spec=spec)
        self.assertEqual(report["checksum"], spec.get("derived.checksum"))
        self.assertEqual(report["summary"]["part_count"], len(scene["parts"]))
        self.assertFalse(report["summary"]["truncated"])
        self.assertIn(report["summary"]["status"], ("pass", "review"))


class SweptVolumeTests(unittest.TestCase):
    def test_rotating_hand_contact_is_detected_at_expected_angle(self):
        hand = box_part("hour_hand", "hand", (5, -1, 0, 10, 1, 1))
        obstacle = box_part("marker", "case", (-1, 5, 0, 1, 10, 1))
        scene = {"parts": [hand, obstacle], "tree": {}, "bounds": {}, "triangles": 0}
        report = interference.swept_volume_report(
            scene, angles_deg=[0, 45, 90], spec=None)
        self.assertEqual(report["summary"]["status"], "review")
        self.assertEqual(report["summary"]["contact_count"], 1)
        contact = report["contacts"][0]
        self.assertEqual(contact["angle_deg"], 90.0)
        self.assertTrue(contact["intersection_detected"])
        self.assertEqual(report["provenance"], "calculated_sample")

    def test_far_obstacle_has_no_contact_and_angles_are_deduplicated(self):
        hand = box_part("hour_hand", "hand", (1, -1, 0, 4, 1, 1))
        obstacle = box_part("marker", "case", (50, 50, 0, 60, 60, 1))
        scene = {"parts": [hand, obstacle], "tree": {}, "bounds": {}, "triangles": 0}
        report = interference.swept_volume_report(
            scene, angles_deg=[0, 0, 90, 90], spec=None)
        self.assertEqual(report["angles_deg"], [0.0, 90.0])
        self.assertEqual(report["summary"]["status"], "pass")
        self.assertEqual(report["summary"]["contact_count"], 0)


class CalibreGeometryTests(unittest.TestCase):
    def test_only_sourced_values_are_usable_and_unknowns_are_kept(self):
        record = movement_db.all_records()[0]
        report = calibre_geometry.calibre_geometry(record["id"])
        self.assertEqual(report["movement_id"], record["id"])
        self.assertFalse(report["mesh_generated"])
        self.assertTrue(report["only_sourced_values"])
        self.assertGreater(len(report["unknown_fields"]), 0)
        for item in report["fields"]:
            if not item["usable_for_geometry"]:
                self.assertIsNone(item["value"])
            elif item["value"] is not None:
                self.assertIn(item["status"], calibre_geometry.SOURCED_STATUSES)
        self.assertIsNotNone(report["outline_2d"]["outer_radius_mm"])
        self.assertIn("not a solid", report["outline_2d"]["note"])

    def test_spec_context_adds_envelope_and_compatibility_without_mutating(self):
        spec = solved_spec()
        record = movement_db.all_records()[0]
        before = spec.get("derived.checksum")
        report = calibre_geometry.calibre_geometry(record["id"], spec=spec)
        self.assertIn("envelope_2d", report)
        self.assertIn("compatibility", report)
        self.assertEqual(report["checksum"], before)
        self.assertEqual(spec.get("derived.checksum"), before)

    def test_unknown_calibre_raises_key_error(self):
        with self.assertRaises(KeyError):
            calibre_geometry.calibre_geometry("does-not-exist")


class KernelCapabilityTests(unittest.TestCase):
    def test_probe_is_fail_closed_without_validated_roundtrip(self):
        report = kernel.probe_step()
        self.assertIn(report["status"], ("available", "unavailable"))
        self.assertEqual(report["available"], report["status"] == "available")
        self.assertEqual(report["available"], bool(report["roundtrip"]["validated"]))
        integrated = bool(
            report.get("brep", {}).get("validated_watchcad_part"))
        self.assertEqual(report["build_integration"], integrated)
        self.assertEqual(report["external_build_integration"], integrated)
        if not report["available"] and not integrated:
            self.assertNotIn("STEP", report["formats"])
            self.assertIsNotNone(report["consequence"])
        else:
            self.assertTrue(
                any(fmt.startswith("STEP") for fmt in report["formats"]))

    def test_roundtrip_never_claims_a_watchcad_part_was_exported(self):
        report = kernel.cadquery_roundtrip()
        self.assertIn("validated", report)
        self.assertIn("backend", report)
        self.assertFalse(report.get("note", "").startswith("WatchCAD part"))


class ReportStoreTests(unittest.TestCase):
    def test_engineering_reports_filter_by_kind_and_are_session_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "eng.sqlite3")
            store = ConversationStore(path)
            store.create_report("session_a", "interference", {"kind": "interference"},
                                checksum="c1", revision=2)
            store.create_report("session_a", "swept_volume", {"kind": "swept_volume"},
                                checksum="c2", revision=2)
            store.create_report("session_b", "interference", {"kind": "interference"})
            store.close()
            reopened = ConversationStore(path)
            try:
                self.assertEqual(len(reopened.list_reports("session_a")), 2)
                self.assertEqual(
                    len(reopened.list_reports("session_a", kind="interference")), 1)
                self.assertEqual(len(reopened.list_reports("session_b")), 1)
                rows = reopened.list_reports("session_a", kind="swept_volume")
                self.assertEqual(rows[0]["checksum"], "c2")
            finally:
                reopened.close()


class Phase3ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "api3.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.session = "phase3_api_test"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        api.STORE = cls.old_store
        cls.store.close()
        cls.tmp.cleanup()

    def get(self, path, session=None):
        request = urllib.request.Request(
            self.base + path,
            headers={"X-WatchCAD-Session": session or self.session})
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())

    def post(self, path, body, session=None):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": session or self.session})
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())

    def test_assembly_and_kernel_get_endpoints(self):
        status, assembly = self.get("/api/engineering/assembly")
        self.assertEqual(status, 200)
        self.assertGreater(assembly["part_count"], 0)
        self.assertIn("revision", assembly)

        status, probe = self.get("/api/engineering/kernel")
        self.assertEqual(status, 200)
        self.assertIn("status", probe)
        self.assertEqual(
            probe["build_integration"],
            bool(probe.get("brep", {}).get("validated_watchcad_part")))

    def test_interference_swept_and_calibre_are_report_only(self):
        _, state = self.get("/api/state")
        revision, checksum = state["revision"], state["checksum"]

        status, payload = self.post("/api/engineering/interference", {
            "clearance_mm": 0.05, "expected_revision": revision})
        self.assertEqual(status, 200)
        self.assertEqual(payload["report"]["kind"], "interference")
        self.assertEqual(payload["report"]["revision"], revision)
        self.assertEqual(payload["report"]["provenance"], "calculated_sample")

        status, payload = self.post("/api/engineering/swept", {
            "angles_deg": [0, 90], "expected_revision": revision})
        self.assertEqual(status, 200)
        self.assertEqual(payload["report"]["kind"], "swept_volume")

        record = movement_db.all_records()[0]
        status, payload = self.post("/api/engineering/calibre", {
            "id": record["id"], "expected_revision": revision})
        self.assertEqual(status, 200)
        self.assertFalse(payload["report"]["mesh_generated"])

        status, payload = self.get(
            f"/api/engineering/calibre?id={record['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(payload["movement_id"], record["id"])

        _, state = self.get("/api/state")
        self.assertEqual(state["revision"], revision)
        self.assertEqual(state["checksum"], checksum)

    def test_reports_are_persisted_listed_and_session_isolated(self):
        _, payload = self.post("/api/engineering/interference", {})
        report_id = payload["report"]["id"]
        status, payload = self.get("/api/engineering/reports")
        self.assertEqual(status, 200)
        kinds = {item["kind"] for item in payload["reports"]}
        self.assertIn("interference", kinds)

        status, payload = self.get(f"/api/reconstruction/report?id={report_id}")
        self.assertEqual(status, 200)
        self.assertEqual(payload["report"]["id"], report_id)

        try:
            self.get(f"/api/reconstruction/report?id={report_id}",
                     session="other_session")
            self.fail("expected cross-session report access to fail")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 404)
            exc.close()

    def test_invalid_clearance_and_unknown_calibre_are_rejected(self):
        try:
            self.post("/api/engineering/interference", {"clearance_mm": -1})
            self.fail("expected HTTP 400 for negative clearance")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            exc.close()
        try:
            self.post("/api/engineering/calibre", {"id": "does-not-exist"})
            self.fail("expected HTTP 404 for unknown calibre")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 404)
            exc.close()


if __name__ == "__main__":
    unittest.main()
