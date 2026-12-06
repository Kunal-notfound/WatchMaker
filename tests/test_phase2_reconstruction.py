"""Phase 2 tests: comparison, review-only proposals and bounded refinement."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchcad import api, calibration, measurements, reconstruction
from watchcad.schema import Spec
from watchcad.solver import solve
from watchcad.store import ConversationStore


def solved_spec() -> Spec:
    spec, _ = solve(Spec())
    return spec


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.spec = solved_spec()
        from watchcad.parts import build_scene
        self.scene = build_scene(self.spec, "high")

    def test_projection_and_silhouette_compare_are_deterministic(self):
        projection = reconstruction.project_scene(
            self.scene["parts"], view="front", size=64, component="case")
        self.assertGreater(projection["triangle_count"], 0)
        self.assertEqual(len(projection["mask"]), 64 * 64)
        self.assertGreater(len(projection["boundary"]), 0)
        self.assertAlmostEqual(projection["bounds"]["size"][0], 43.5, places=1)

        image = calibration.GrayImage(
            64, 64, [255 if value else 0 for value in projection["mask"]])
        first = reconstruction.compare_reference(
            self.spec, reference={"id": "ref_1", "view": "front",
                                  "projection": "orthographic"},
            image=image, scene=self.scene, size=64, component="case")
        second = reconstruction.compare_reference(
            self.spec, reference={"id": "ref_1", "view": "front",
                                  "projection": "orthographic"},
            image=image, scene=self.scene, size=64, component="case")
        self.assertTrue(first["engineering_valid"])
        self.assertGreater(first["silhouette"]["edge_iou"], 0.5)
        self.assertEqual(first["silhouette"], second["silhouette"])
        self.assertEqual(first["checksum"], self.spec.get("derived.checksum"))
        self.assertFalse(first["can_mutate_spec"])

    def test_perspective_reference_is_never_an_engineering_comparison(self):
        image = calibration.GrayImage(32, 32, [0] * (32 * 32))
        report = reconstruction.compare_reference(
            self.spec, reference={"id": "ref_2", "view": "front",
                                  "projection": "perspective"},
            image=image, scene=self.scene, size=32)
        self.assertFalse(report["engineering_valid"])
        self.assertTrue(any("perspective" in item.lower()
                            for item in report["limitations"]))

    def test_measurement_residuals_preserve_unknown_and_image_evidence(self):
        unknown = measurements.unknown("case.thickness_mm")
        image_item = measurements.from_calibration(
            400.0, {"id": "cal", "scale_mm_per_px": 0.1,
                    "uncertainty_mm_per_px": 0.001,
                    "projection": "orthographic", "linear_scale_valid": True,
                    "confidence": 0.8}, "case.diameter_mm")
        direct = measurements.make_measurement(
            "case.diameter_mm", 41.0, status=measurements.STATUS_MEASURED,
            confidence=0.95, uncertainty={"plus_minus_mm": 0.05})
        report = reconstruction.measurement_residuals(
            self.spec, [unknown, image_item, direct])
        self.assertEqual(report["unknown_count"], 1)
        self.assertIsNone(report["rows"][0]["deviation"])
        self.assertFalse(report["rows"][1]["eligible_for_spec_review"])
        self.assertGreater(report["rows"][2]["deviation"], 0)
        self.assertEqual(report["eligible_count"], 1)


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.spec = solved_spec()

    def test_only_reviewed_direct_measurements_become_ops(self):
        direct = measurements.make_measurement(
            "case.diameter_mm", 39.0, status=measurements.STATUS_MEASURED,
            confidence=0.95, uncertainty={"plus_minus_mm": 0.05},
            provenance={"source": "caliper-001"})
        image_item = measurements.from_calibration(
            400.0, {"id": "cal", "scale_mm_per_px": 0.1,
                    "uncertainty_mm_per_px": 0.001,
                    "projection": "orthographic", "linear_scale_valid": True,
                    "confidence": 0.9}, "case.thickness_mm")
        proposal = reconstruction.build_proposal(
            self.spec, [direct, image_item, measurements.unknown("case.lug_taper")])
        self.assertEqual(len(proposal["ops"]), 1)
        self.assertEqual(proposal["ops"][0]["path"], "case.diameter_mm")
        self.assertEqual(len(proposal["blocked"]), 2)
        self.assertTrue(proposal["requires_human_review"])
        self.assertFalse(proposal["approved"])

    def test_candidate_from_proposal_does_not_mutate_input(self):
        direct = measurements.make_measurement(
            "case.diameter_mm", 39.0, status=measurements.STATUS_DOCUMENTED,
            confidence=0.95, uncertainty={"plus_minus_mm": 0.02})
        proposal = reconstruction.build_proposal(self.spec, [direct])
        candidate, applied, skipped = reconstruction.candidate_from_proposal(
            self.spec, proposal)
        self.assertEqual(len(applied), 1)
        self.assertEqual(skipped, [])
        self.assertEqual(self.spec.get("case.diameter_mm"), 40.0)
        self.assertEqual(candidate.get("case.diameter_mm"), 39.0)
        self.assertEqual(candidate.tag("case.diameter_mm"), "reviewed_evidence")
        self.assertNotEqual(candidate.get("meta.version"),
                            self.spec.get("meta.version"))

    def test_locked_fields_are_skipped(self):
        locked = self.spec.copy()
        locked.lock("case.diameter_mm", True)
        direct = measurements.make_measurement(
            "case.diameter_mm", 39.0, status=measurements.STATUS_MEASURED,
            confidence=0.95, uncertainty={"plus_minus_mm": 0.02})
        proposal = reconstruction.build_proposal(locked, [direct])
        self.assertEqual(proposal["ops"], [])
        self.assertIn("locked", proposal["blocked"][0]["reason"])


class RefinementTests(unittest.TestCase):
    def setUp(self):
        self.spec = solved_spec()
        self.measurements = [measurements.make_measurement(
            "case.diameter_mm", 39.0, status=measurements.STATUS_MEASURED,
            confidence=0.95, uncertainty={"plus_minus_mm": 0.05})]

    def test_refinement_is_bounded_improving_and_read_only(self):
        result = reconstruction.refine(self.spec, self.measurements,
                                       max_iterations=3)
        self.assertLessEqual(result["iterations"], 3)
        self.assertIsNotNone(result["best"]["improvement"])
        self.assertGreater(result["best"]["improvement"], 0)
        self.assertEqual(result["diff"][0]["to"], 39.0)
        self.assertEqual(self.spec.get("case.diameter_mm"), 40.0)
        self.assertEqual(result["candidate_spec"]["data"]["case"]["diameter_mm"], 39.0)
        self.assertTrue(result["requires_human_review"])

    def test_refinement_ops_are_commit_compatible(self):
        result = reconstruction.refine(self.spec, self.measurements,
                                       max_iterations=3)
        candidate, applied, skipped = reconstruction.candidate_from_proposal(
            self.spec, result)
        self.assertEqual(len(result["ops"]), 1)
        self.assertEqual(result["ops"][0]["value"], 39.0)
        self.assertEqual(result["ops"][0]["to"], 39.0)
        self.assertEqual(skipped, [])
        self.assertEqual(len(applied), 1)
        self.assertEqual(candidate.get("case.diameter_mm"), 39.0)
        self.assertEqual(self.spec.get("case.diameter_mm"), 40.0)

    def test_budget_is_clamped_and_no_eligible_measurements_is_a_no_op(self):
        result = reconstruction.refine(
            self.spec, [measurements.unknown("case.thickness_mm")],
            max_iterations=999)
        self.assertEqual(result["max_iterations"], reconstruction.MAX_REFINE_ITERATIONS)
        self.assertEqual(result["iterations"], 0)
        self.assertEqual(result["diff"], [])
        self.assertEqual(
            result["candidate_spec"]["data"]["derived"]["checksum"],
            self.spec.get("derived.checksum"))


class ReportStoreTests(unittest.TestCase):
    def test_reports_survive_reopen_and_are_session_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "reports.sqlite3")
            store = ConversationStore(path)
            store.create_report("session_a", "refinement", {"kind": "refinement",
                                                            "value": 1},
                                checksum="abc", revision=4)
            store.close()
            reopened = ConversationStore(path)
            try:
                rows = reopened.list_reports("session_a", kind="refinement")
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["checksum"], "abc")
                self.assertEqual(rows[0]["revision"], 4)
                self.assertEqual(reopened.list_reports("session_b"), [])
                self.assertIsNotNone(reopened.get_report(rows[0]["id"]))
            finally:
                reopened.close()


class Phase2ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "api.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.session = "phase2_api_test"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        api.STORE = cls.old_store
        cls.store.close()
        cls.tmp.cleanup()

    def get(self, path):
        request = urllib.request.Request(
            self.base + path, headers={"X-WatchCAD-Session": self.session})
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())

    def post(self, path, body):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": self.session})
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())

    def expect_error(self, path, body, code):
        try:
            self.post(path, body)
            self.fail(f"expected HTTP {code}")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, code)
            payload = json.loads(exc.read())
            exc.close()
            self.assertIn("error", payload)

    def test_compare_proposal_refine_and_explicit_commit(self):
        _, state = self.get("/api/state")
        revision = state["revision"]
        checksum = state["checksum"]
        diameter = state["spec"]["data"]["case"]["diameter_mm"]

        _, payload = self.post("/api/references", {
            "title": "Front drawing", "view": "front",
            "projection": "orthographic", "kind": "technical_drawing"})
        reference_id = payload["reference"]["id"]

        _, payload = self.post("/api/reconstruction/compare", {
            "reference_id": reference_id, "size": 32,
            "raster": {"width": 32, "height": 32, "values": [0] * 1024},
            "expected_revision": revision})
        self.assertEqual(payload["report"]["kind"], "reference_comparison")
        self.assertTrue(payload["report"]["engineering_valid"])
        self.assertFalse(payload["report"]["can_mutate_spec"])

        _, payload = self.post("/api/measurements/manual", {
            "target": "case.diameter_mm", "value": diameter - 1.0,
            "status": "measured", "confidence": 0.95,
            "uncertainty": {"plus_minus_mm": 0.05},
            "method": "synthetic caliper"})
        measurement_id = payload["measurement"]["id"]

        _, payload = self.post("/api/reconstruction/proposal", {
            "measurement_ids": [measurement_id],
            "expected_revision": revision})
        proposal = payload["proposal"]
        self.assertEqual(len(proposal["ops"]), 1)
        self.assertFalse(proposal["approved"])

        _, payload = self.post("/api/reconstruction/refine", {
            "measurement_ids": [measurement_id], "max_iterations": 2,
            "expected_revision": revision})
        self.assertGreater(payload["refinement"]["best"]["improvement"], 0)

        _, state = self.get("/api/state")
        self.assertEqual(state["revision"], revision)
        self.assertEqual(state["checksum"], checksum)

        _, payload = self.post("/api/reconstruction/commit", {
            "proposal_id": proposal["id"], "reviewed": True, "approved": True,
            "expected_revision": revision})
        self.assertTrue(payload["commit"]["committed"])
        self.assertEqual(payload["applied"][0]["path"], "case.diameter_mm")

        _, state = self.get("/api/state")
        self.assertEqual(state["revision"], revision + 1)
        self.assertEqual(state["spec"]["data"]["case"]["diameter_mm"], diameter - 1.0)

        _, reports = self.get("/api/reconstruction/reports")
        self.assertEqual({item["kind"] for item in reports["reports"]},
                         {"reference_comparison", "spec_proposal", "refinement"})

    def test_stale_revision_and_failed_generation_leave_state_unchanged(self):
        _, state = self.get("/api/state")
        revision = state["revision"]
        checksum = state["checksum"]
        self.expect_error("/api/reconstruction/proposal", {
            "expected_revision": -1}, 409)

        _, payload = self.post("/api/measurements/manual", {
            "target": "case.diameter_mm", "value": 99.0,
            "status": "measured", "confidence": 0.95,
            "uncertainty": {"plus_minus_mm": 0.01}})
        measurement_id = payload["measurement"]["id"]
        _, payload = self.post("/api/reconstruction/proposal", {
            "measurement_ids": [measurement_id]})
        proposal_id = payload["proposal"]["id"]
        self.expect_error("/api/reconstruction/commit", {
            "proposal_id": proposal_id, "reviewed": True, "approved": True},
            422)
        self.expect_error("/api/reconstruction/commit", {
            "proposal_id": proposal_id, "reviewed": True, "approved": False},
            400)
        _, state = self.get("/api/state")
        self.assertEqual(state["revision"], revision)
        self.assertEqual(state["checksum"], checksum)


if __name__ == "__main__":
    unittest.main()
