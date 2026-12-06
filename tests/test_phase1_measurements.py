"""Phase 1 tests: references, calibration and provenance-aware measurements.

These tests use synthetic references with known geometry.  They deliberately
verify that uncertain image evidence is *not* upgraded into canonical spec
values, and that every calibration and measurement records its evidence class,
confidence and uncertainty.
"""

from __future__ import annotations

import base64
import json
import math
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchcad import api, calibration, measurements, reconstruction, references
from watchcad.store import ConversationStore


def pgm_data_url(width: int, height: int, values: list[int]) -> str:
    header = f"P5\n{width} {height}\n255\n".encode("ascii")
    return "data:image/x-pgm;base64," + base64.b64encode(
        header + bytes(values)).decode("ascii")


class MeasurementModelTests(unittest.TestCase):
    def test_direct_measurement_caps_confidence_and_keeps_interval(self):
        item = measurements.make_measurement(
            "case.diameter_mm", 40.0, status=measurements.STATUS_MEASURED,
            confidence=0.99,
            uncertainty={"plus_minus_mm": 0.05, "coverage": "calliper resolution"})
        self.assertEqual(item.confidence, 0.98)
        self.assertEqual(item.interval(), (39.95, 40.05))
        self.assertEqual(item.provenance["class"], "direct_measurement")
        self.assertTrue(item.spec_proposal()["eligible_for_spec_review"])

    def test_unknown_never_invents_a_number(self):
        item = measurements.unknown("case.lug_taper", note="not visible")
        self.assertIsNone(item.value)
        self.assertEqual(item.confidence, 0.0)
        self.assertEqual(item.interval(), None)
        self.assertFalse(item.spec_proposal()["eligible_for_spec_review"])
        with self.assertRaises(measurements.MeasurementError):
            measurements.make_measurement("x", 3.0,
                                          status=measurements.STATUS_UNKNOWN)

    def test_image_measurement_requires_uncertainty_and_stays_non_exact(self):
        with self.assertRaises(measurements.MeasurementError):
            measurements.make_measurement(
                "case.diameter_mm", 40.0, status=measurements.STATUS_IMAGE)
        orthographic = {
            "id": "cal_scale", "reference_id": "ref_1",
            "scale_mm_per_px": 0.1, "uncertainty_mm_per_px": 0.001,
            "projection": "orthographic", "linear_scale_valid": True,
            "confidence": 0.9,
        }
        item = measurements.from_calibration(
            400.0, orthographic, "case.diameter_mm",
            pixel_uncertainty_px=1.0, reference_id="ref_1")
        self.assertEqual(item.status, measurements.STATUS_IMAGE)
        self.assertAlmostEqual(item.value, 40.0)
        self.assertIsNotNone(item.interval()[0])
        proposal = item.spec_proposal()
        self.assertFalse(proposal["eligible_for_spec_review"])
        self.assertIn("image-extracted", proposal["reason"])

    def test_perspective_calibration_is_discounted(self):
        calibration_record = {
            "id": "cal_persp", "scale_mm_per_px": 0.1,
            "uncertainty_mm_per_px": 0.001, "projection": "perspective",
            "linear_scale_valid": False, "confidence": 0.9,
        }
        item = measurements.from_calibration(
            400.0, calibration_record, "case.diameter_mm")
        self.assertLessEqual(item.confidence, 0.35)
        self.assertIn("perspective", item.note)
        self.assertFalse(item.spec_proposal()["eligible_for_spec_review"])

    def test_uncertainty_propagation_is_conservative(self):
        first = measurements.make_measurement(
            "a", 20.0, status=measurements.STATUS_MEASURED, confidence=0.9,
            uncertainty={"plus_minus_mm": 0.1})
        second = measurements.make_measurement(
            "b", 5.0, status=measurements.STATUS_MEASURED, confidence=0.9,
            uncertainty={"plus_minus_mm": 0.2})
        added = measurements.derive("a+b", "add", [first, second])
        self.assertAlmostEqual(added.value, 25.0)
        self.assertEqual(added.interval(), (24.7, 25.3))
        divided = measurements.derive("a/b", "divide", [first, second])
        self.assertAlmostEqual(divided.value, 4.0)
        self.assertLess(divided.interval()[0], 4.0)
        self.assertGreater(divided.interval()[1], 4.0)
        self.assertEqual(divided.status, measurements.STATUS_INFERRED)
        self.assertEqual(divided.provenance["inputs"], [first.id, second.id])


class CalibrationTests(unittest.TestCase):
    def test_pixel_scale_and_uncertainty(self):
        record = calibration.calibrate_scale(
            40.0, 400.0, known_uncertainty_mm=0.1,
            pixel_uncertainty_px=1.0, projection="orthographic",
            reference_id="ref_drawing")
        self.assertAlmostEqual(record.scale_mm_per_px, 0.1)
        self.assertTrue(record.linear_scale_valid)
        self.assertGreater(record.uncertainty_mm_per_px, 0)
        self.assertGreater(record.confidence, 0.5)
        perspective = calibration.calibrate_scale(
            40.0, 400.0, projection="perspective", confidence=0.9)
        self.assertFalse(perspective.linear_scale_valid)
        self.assertLessEqual(perspective.confidence, 0.35)
        self.assertIn("perspective", perspective.notes)

    def test_homography_recovers_known_projective_transform(self):
        plane = [(0.0, 0.0), (40.0, 0.0), (40.0, 20.0), (0.0, 20.0)]

        def project(point):
            x, y = point
            denominator = 1.0 + 0.004 * x + 0.002 * y
            return ((x + 0.15 * y + 5.0) / denominator,
                    (0.08 * x + y + 3.0) / denominator)

        image = [project(point) for point in plane]
        homography = calibration.fit_homography(
            plane, image, reference_id="ref_persp", confidence=0.8)
        self.assertLess(homography.rms_error, 1e-8)
        for source, expected in zip(plane, image):
            actual = homography.map_point(source)
            self.assertAlmostEqual(actual[0], expected[0], places=8)
            self.assertAlmostEqual(actual[1], expected[1], places=8)
        inverse = homography.inverse()
        for source, projected in zip(plane, image):
            restored = inverse.map_point(projected)
            self.assertAlmostEqual(restored[0], source[0], places=8)
            self.assertAlmostEqual(restored[1], source[1], places=8)
        hint = calibration.orientation_from_homography(homography)
        self.assertIn("local hint only", hint["limitation"])
        self.assertLessEqual(hint["confidence"], 0.6)

    def test_line_circle_and_ellipse_fits_recover_synthetic_features(self):
        line = [(float(i), 2.0 * i + 1.0) for i in range(10)]
        fitted_line = calibration.fit_line(line)
        self.assertAlmostEqual(fitted_line["angle_deg"], math.degrees(math.atan(2)), places=4)
        self.assertLess(fitted_line["fit_rms_px"], 1e-9)

        circle = [(3.0 + 5.0 * math.cos(i * 2 * math.pi / 32),
                   -2.0 + 5.0 * math.sin(i * 2 * math.pi / 32))
                  for i in range(32)]
        fitted_circle = calibration.fit_circle(circle)
        self.assertAlmostEqual(fitted_circle["centre_px"][0], 3.0, places=6)
        self.assertAlmostEqual(fitted_circle["centre_px"][1], -2.0, places=6)
        self.assertAlmostEqual(fitted_circle["radius_px"], 5.0, places=6)

        ellipse = [(10.0 * math.cos(i * 2 * math.pi / 32),
                    6.0 * math.sin(i * 2 * math.pi / 32))
                   for i in range(32)]
        fitted_ellipse = calibration.fit_ellipse(ellipse)
        self.assertAlmostEqual(fitted_ellipse["major_radius_px"], 10.0, places=5)
        self.assertAlmostEqual(fitted_ellipse["minor_radius_px"], 6.0, places=5)
        self.assertAlmostEqual(fitted_ellipse["rotation_deg"] % 180.0, 0.0, places=4)

    def test_edge_detection_reports_limited_heuristic_features(self):
        width = height = 41
        pixels = [0] * (width * height)
        for y in range(height):
            for x in range(width):
                radius = math.hypot(x - 20, y - 20)
                pixels[y * width + x] = 255 if abs(radius - 14) <= 1 else 0
        image = calibration.GrayImage(width, height, pixels)
        report = calibration.detect_features(image)
        self.assertGreater(report["edge_pixels"], 0)
        self.assertTrue(report["features"])
        self.assertTrue(any("not sub-pixel metrology" in item
                            for item in report["limitations"]))
        self.assertTrue(any("perspective" in item.lower()
                            for item in report["limitations"]))


class ReferenceModelTests(unittest.TestCase):
    def test_reference_typed_views_and_provenance(self):
        record = references.create_reference(
            "session_1", title="Dial close-up", view=references.VIEW_CLOSE_UP,
            projection=references.PROJECTION_ORTHOGRAPHIC,
            kind=references.KIND_TECHNICAL_DRAWING,
            resolution={"width": 1200, "height": 800},
            source="scanner", source_url="https://example.test/drawing",
            components=["dial"], confidence=0.9,
            known_dimensions=[references.known_dimension(
                "dial.diameter_mm", 30.0, source="tech-sheet",
                uncertainty={"plus_minus_mm": 0.05})])
        data = record.to_dict()
        self.assertEqual(list(references.VIEW_CHOICES)[7], "close_up")
        self.assertEqual(data["view"], "close_up")
        self.assertTrue(data["may_support_linear_pixel_scale"])
        self.assertEqual(data["known_dimensions"][0]["status"], "documented")
        self.assertEqual(data["known_dimensions"][0]["provenance"]["source"],
                         "tech-sheet")

    def test_perspective_photo_is_not_a_drawing(self):
        with self.assertRaises(references.ReferenceError):
            references.create_reference(
                "s", projection=references.PROJECTION_PERSPECTIVE,
                kind=references.KIND_TECHNICAL_DRAWING)
        photo = references.create_reference(
            "s", projection=references.PROJECTION_PERSPECTIVE,
            kind=references.KIND_IMAGE, confidence=0.95)
        self.assertFalse(photo.may_support_linear_pixel_scale)
        self.assertLessEqual(photo.engineering_confidence(), 0.35)
        errors = references.validate(photo)
        self.assertEqual(errors, [])

    def test_update_keeps_identity_and_rejects_unknown_fields(self):
        original = references.create_reference("s", title="Original")
        changed = references.update_reference(original, {"title": "Changed"})
        self.assertEqual(changed.id, original.id)
        self.assertEqual(changed.session_id, original.session_id)
        self.assertEqual(changed.title, "Changed")
        with self.assertRaises(references.ReferenceError):
            references.update_reference(original, {"geometry": {"x": 1}})


class StorePersistenceTests(unittest.TestCase):
    def test_evidence_survives_reopen_and_is_session_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "evidence.sqlite3")
            store = ConversationStore(path)
            asset = store.add_reference_asset(
                "session_a", "front.pgm", "image/x-pgm", b"P5\n1 1\n255\n\x00")
            reference = references.create_reference(
                "session_a", title="Front", asset_id=asset["id"],
                projection=references.PROJECTION_ORTHOGRAPHIC)
            store.create_reference(reference.to_dict())
            calibration_record = calibration.calibrate_scale(
                40, 400, projection="orthographic", reference_id=reference.id)
            store.create_calibration("session_a", calibration_record.to_dict())
            measurement = measurements.make_measurement(
                "case.diameter_mm", 40.0,
                status=measurements.STATUS_IMAGE,
                uncertainty={"plus_minus_mm": 0.2}, confidence=0.6)
            store.create_measurement("session_a", measurement.to_dict())
            store.close()

            reopened = ConversationStore(path)
            try:
                self.assertEqual(len(reopened.list_references("session_a")), 1)
                self.assertEqual(reopened.list_references("session_b"), [])
                self.assertEqual(len(reopened.list_calibrations(
                    "session_a", reference_id=reference.id)), 1)
                self.assertEqual(len(reopened.list_measurements("session_a")), 1)
                self.assertEqual(len(reopened.list_measurements("session_b")), 0)
                fetched = reopened.get_reference_asset(asset["id"], include_bytes=True)
                self.assertTrue(fetched["content"].startswith(b"P5"))
            finally:
                reopened.close()


class Phase1ApiTests(unittest.TestCase):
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
        cls.session = "phase1_api_test"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        api.STORE = cls.old_store
        cls.store.close()
        cls.tmp.cleanup()

    def get(self, path, *, raw=False):
        request = urllib.request.Request(
            self.base + path,
            headers={"X-WatchCAD-Session": self.session})
        with urllib.request.urlopen(request) as response:
            payload = response.read()
            return response.status, (payload if raw else json.loads(payload))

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

    def test_reference_asset_calibration_analysis_and_measurement_flow(self):
        status, payload = self.get("/api/state")
        baseline_revision = payload["revision"]
        baseline_checksum = payload["checksum"]

        status, payload = self.get("/api/references")
        self.assertEqual(status, 200)
        self.assertIn("perspective", payload["projections"])

        raster = [0] * 41 * 41
        for y in range(41):
            for x in range(41):
                if abs(math.hypot(x - 20, y - 20) - 14) <= 1:
                    raster[y * 41 + x] = 255
        status, payload = self.post("/api/references", {
            "title": "Case front", "view": "front",
            "projection": "orthographic", "kind": "image",
            "resolution": {"width": 41, "height": 41},
            "components": ["case"], "asset": pgm_data_url(41, 41, raster),
            "filename": "case-front.pgm",
        })
        self.assertEqual(status, 200)
        reference = payload["reference"]
        self.assertTrue(reference["asset_id"])

        status, raw = self.get(f"/api/references/asset?id={reference['id']}", raw=True)
        self.assertEqual(status, 200)
        self.assertTrue(raw.startswith(b"P5"))

        status, payload = self.post("/api/calibrations/scale", {
            "reference_id": reference["id"], "known_length_mm": 40.0,
            "pixel_length": 400.0, "known_uncertainty_mm": 0.1,
            "pixel_uncertainty_px": 1.0,
        })
        self.assertEqual(status, 200)
        calibration_record = payload["calibration"]
        self.assertTrue(calibration_record["linear_scale_valid"])

        plane = [(0, 0), (40, 0), (40, 20), (0, 20)]
        image_points = [(x + 0.15 * y + 5, 0.08 * x + y + 3) for x, y in plane]
        status, payload = self.post("/api/calibrations/homography", {
            "reference_id": reference["id"], "plane_points": plane,
            "image_points": image_points, "confidence": 0.8,
        })
        self.assertEqual(status, 200)
        self.assertLess(payload["calibration"]["rms_error"], 1e-8)
        self.assertIn("rotation_deg", payload["orientation_hint"])

        status, payload = self.post("/api/references/analyse", {
            "raster": {"width": 41, "height": 41, "values": raster},
        })
        self.assertEqual(status, 200)
        self.assertTrue(payload["analysis"]["features"])
        self.assertEqual(payload["revision"], baseline_revision)

        status, payload = self.post("/api/measurements/from-calibration", {
            "calibration_id": calibration_record["id"],
            "pixel_distance": 400.0, "target": "case.diameter_mm",
            "component": "case",
        })
        self.assertEqual(status, 200)
        measurement = payload["measurement"]
        self.assertEqual(measurement["status"], "image_extracted")
        self.assertGreater(measurement["confidence"], 0)
        self.assertIsNotNone(measurement["uncertainty"]["lower_mm"])
        self.assertFalse(payload["spec_proposal"]["eligible_for_spec_review"])

        status, payload = self.post("/api/measurements/manual", {
            "target": "case.lug_taper", "status": "unknown",
            "note": "not visible in any reference", "component": "case",
            "reference_id": reference["id"],
        })
        self.assertEqual(status, 200)
        self.assertIsNone(payload["measurement"]["value"])

        status, payload = self.get(
            f"/api/references/detail?id={reference['id']}")
        self.assertEqual(len(payload["calibrations"]), 2)
        self.assertEqual(len(payload["measurements"]), 2)
        self.assertEqual(set(payload["measurement_ids"]),
                         {item["id"] for item in payload["measurements"]})

        status, payload = self.get("/api/state")
        self.assertEqual(payload["revision"], baseline_revision)
        self.assertEqual(payload["checksum"], baseline_checksum)

    def test_reference_views_expose_advisory_aliases(self):
        status, payload = self.get("/api/references")
        self.assertEqual(status, 200)
        for view in ("front", "rear", "left", "right", "top", "bottom"):
            self.assertIn(view, payload["views"])
        for alias in ("side", "movement", "custom"):
            self.assertIn(alias, payload["views"])
            self.assertGreater(payload["views"].index(alias),
                               payload["views"].index("other"))
        # Aliases are evidence labels, not orthographic reconstruction axes.
        self.assertNotIn("side", reconstruction.VIEW_PROJECTIONS)

    def test_reference_asset_can_be_replaced_without_losing_evidence(self):
        status, payload = self.post("/api/references", {
            "title": "Replaceable front", "view": "front",
            "projection": "orthographic", "kind": "image",
            "asset": pgm_data_url(2, 2, [0, 255, 255, 0]),
            "filename": "front-a.pgm",
        })
        self.assertEqual(status, 200)
        reference = payload["reference"]
        _, detail = self.post("/api/calibrations/scale", {
            "reference_id": reference["id"], "known_length_mm": 42.0,
            "pixel_length": 420.0,
        })
        self.assertTrue(detail["calibration"]["linear_scale_valid"])
        _, detail = self.post("/api/measurements/manual", {
            "target": "case.diameter_mm", "value": 42.0,
            "status": "measured", "reference_id": reference["id"],
        })
        measurement_id = detail["measurement"]["id"]

        status, raw = self.get(f"/api/references/asset?id={reference['id']}", raw=True)
        self.assertEqual(status, 200)
        self.assertTrue(raw.endswith(bytes([0, 255, 255, 0])))

        status, payload = self.post("/api/references/update", {
            "id": reference["id"],
            "asset": pgm_data_url(2, 2, [255, 0, 0, 255]),
            "filename": "front-b.pgm",
        })
        self.assertEqual(status, 200)
        updated = payload["reference"]
        self.assertEqual(updated["id"], reference["id"])
        self.assertNotEqual(updated["asset_id"], reference["asset_id"])
        self.assertEqual(updated["title"], "Replaceable front")
        self.assertEqual(updated["view"], "front")

        _, raw = self.get(f"/api/references/asset?id={reference['id']}", raw=True)
        self.assertTrue(raw.endswith(bytes([255, 0, 0, 255])))
        _, detail = self.get(f"/api/references/detail?id={reference['id']}")
        self.assertEqual(len(detail["calibrations"]), 1)
        self.assertEqual(len(detail["measurements"]), 1)
        self.assertEqual(detail["measurements"][0]["id"], measurement_id)
        self.assertEqual(detail["measurement_ids"], [measurement_id])

        # A replaced asset is still isolated to the session that owns it.
        other = urllib.request.Request(
            self.base + f"/api/references/asset?id={reference['id']}",
            headers={"X-WatchCAD-Session": "another_session"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(other)
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()

    def test_invalid_reference_and_stale_spec_revision_are_rejected(self):
        self.expect_error("/api/references", {
            "title": "Bad drawing", "projection": "perspective",
            "kind": "technical_drawing",
        }, 400)
        self.expect_error("/api/calibrations/homography", {
            "plane_points": [(0, 0), (1, 0), (1, 1)],
            "image_points": [(0, 0), (1, 0), (1, 1)],
        }, 400)
        self.expect_error("/api/set", {
            "path": "case.diameter_mm", "value": 99.0,
            "expected_revision": -1,
        }, 409)
        status, payload = self.get("/api/state")
        self.assertNotEqual(payload["spec"]["data"]["case"]["diameter_mm"], 99.0)


if __name__ == "__main__":
    unittest.main()
