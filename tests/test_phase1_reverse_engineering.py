"""Phase 1 tests for the reverse-engineering data foundation.

These tests verify that evidence is grouped into a shared canonical session,
that imported assets keep honest provenance, and that conflicting measurements
remain visible.  They do not claim metrology, vision or CAD capability.
"""

from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from watchcad import api, measurements
from watchcad import reverse_engineering as re_models
from watchcad.store import ConversationStore


def asset_data_url(blob: bytes, mime: str = "application/octet-stream") -> str:
    return "data:" + mime + ";base64," + base64.b64encode(blob).decode("ascii")


class ReverseEngineeringModelTests(unittest.TestCase):
    def test_project_is_bound_to_one_canonical_session(self):
        project = re_models.create_project(
            "design_1", title="Physical dive watch",
            subject_scope=re_models.SCOPE_EXTERIOR,
            physical_subject="unbranded 40 mm automatic")
        self.assertEqual(project["session_id"], "design_1")
        self.assertEqual(project["stage_status"][re_models.STAGE_PROJECT],
                         re_models.STAGE_IN_PROGRESS)
        self.assertEqual(re_models.validate_project(project), [])
        started_later = re_models.create_project(
            "design_2", stage=re_models.STAGE_METROLOGY)
        self.assertEqual(started_later["stage_status"], {
            re_models.STAGE_METROLOGY: re_models.STAGE_IN_PROGRESS,
        })
        with self.assertRaises(re_models.REError):
            re_models.create_project("")
        changed = re_models.update_project(project, {
            "stage": re_models.STAGE_REFERENCES,
            "stage_status": {re_models.STAGE_REFERENCES: re_models.STAGE_IN_PROGRESS},
        })
        self.assertEqual(changed["id"], project["id"])
        self.assertEqual(changed["stage_status"][re_models.STAGE_REFERENCES],
                         re_models.STAGE_IN_PROGRESS)
        with self.assertRaises(re_models.REError):
            re_models.update_project(changed, {"canonical_spec": {}})

    def test_mesh_asset_metadata_cannot_be_promoted_to_parametric(self):
        metadata = re_models.asset_metadata(
            "scan.obj", kind=re_models.ASSET_MESH,
            geometry_role=re_models.ROLE_IMPORTED_MESH,
            units="mm", coordinate_system="scanner-local",
            hierarchy=[{"name": "gear", "type": "mesh"}],
            source="desktop scanner", components=["movement"])
        self.assertFalse(metadata["parametric"])
        self.assertFalse(metadata["manufacturing_ready"])
        self.assertIsNone(metadata["transform"])
        self.assertEqual(metadata["components"], ["movement"])
        with self.assertRaises(re_models.REError):
            re_models.asset_metadata(
                "scan.obj", kind=re_models.ASSET_MESH,
                geometry_role=re_models.ROLE_PARAMETRIC_SOURCE)
        with self.assertRaises(re_models.REError):
            re_models.update_asset_metadata(
                metadata, {"geometry_role": re_models.ROLE_PARAMETRIC_SOURCE})

    def test_transform_must_be_explicit_and_finite(self):
        metadata = re_models.asset_metadata(
            "front.png", kind=re_models.ASSET_IMAGE,
            transform=[1, 0, 0, 2, 0, 1, 0, 3, 0, 0, 1, 4, 0, 0, 0, 1])
        self.assertEqual(metadata["transform"][0][3], 2.0)
        self.assertTrue(metadata["transform_known"])
        with self.assertRaises(re_models.REError):
            re_models.asset_metadata("front.png", transform=[1, 2, 3])

    def test_disagreements_are_reported_without_selecting_a_value(self):
        records = [
            {"id": "m1", "target": "case.diameter_mm", "value": 40.0,
             "status": "measured", "confidence": 0.9,
             "uncertainty": {"lower_mm": -0.05, "upper_mm": 0.05},
             "component": "case", "reference_id": "r1"},
            {"id": "m2", "target": "case.diameter_mm", "value": 40.8,
             "status": "image_extracted", "confidence": 0.6,
             "uncertainty": {"lower_mm": -0.4, "upper_mm": 0.4},
             "component": "case", "reference_id": "r2"},
        ]
        report = re_models.measurement_disagreements(records)
        self.assertEqual(report["count"], 1)
        item = report["disagreements"][0]
        self.assertIsNone(item["selected_value"])
        self.assertEqual(item["statuses"], ["image_extracted", "measured"])
        self.assertFalse(item["uncertainty_overlap"])
        self.assertIn("evidence classes differ", item["reasons"])

    def test_user_correction_keeps_identity_and_evidence_class_caps(self):
        record = measurements.make_measurement(
            "case.diameter_mm", 40.0, status="measured", confidence=0.9,
            uncertainty={"plus_minus_mm": 0.1}).to_dict()
        corrected = re_models.correct_measurement(
            record, {"value": 40.2, "method": "calliper, corrected",
                     "confidence": 0.99})
        self.assertEqual(corrected.id, record["id"])
        self.assertAlmostEqual(corrected.value, 40.2)
        self.assertEqual(corrected.method, "calliper, corrected")
        self.assertLessEqual(corrected.confidence, 0.98)
        with self.assertRaises(re_models.REError):
            re_models.correct_measurement(record, {"spec_value": 42.0})


class ReverseEngineeringApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "re.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.session = "re_phase1_api"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        api.STORE = cls.old_store
        cls.store.close()
        cls.tmp.cleanup()

    def request(self, path, body=None, *, session=None, raw=False):
        headers = {"X-WatchCAD-Session": session or self.session}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        with urllib.request.urlopen(request) as response:
            payload = response.read()
            return response.status, (payload if raw else json.loads(payload))

    def post(self, path, body, *, session=None):
        return self.request(path, body, session=session)

    def get(self, path, *, session=None, raw=False):
        return self.request(path, session=session, raw=raw)

    def expect_error(self, path, body, code, *, session=None):
        try:
            self.post(path, body, session=session)
            self.fail(f"expected HTTP {code} for {path}")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, code)
            payload = json.loads(exc.read())
            exc.close()
            self.assertIn("error", payload)

    def test_project_evidence_disagreement_and_canonical_flow(self):
        status, state = self.get("/api/state")
        self.assertEqual(status, 200)
        baseline_revision = state["revision"]
        baseline_checksum = state["checksum"]

        status, payload = self.post("/api/re/projects", {
            "title": "Bench watch 001", "subject_scope": "combined",
            "physical_subject": "unbranded mechanical watch",
            "goal": "reconstruct exterior and movement from evidence"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["created"])
        project = payload["project"]
        self.assertEqual(project["session_id"], self.session)

        # Creating the same project again reuses it instead of forking evidence.
        _, payload = self.post("/api/re/projects", {"title": "Duplicate"})
        self.assertFalse(payload["created"])
        self.assertEqual(payload["project"]["id"], project["id"])

        status, payload = self.post("/api/re/assets", {
            "filename": "movement-scan.obj",
            "asset": asset_data_url(b"v 0 0 0\n", "model/obj"),
            "kind": "mesh", "units": "mm",
            "coordinate_system": "scanner-local",
            "source": "structured-light scan",
            "hierarchy": [{"name": "barrel", "type": "mesh"}],
            "components": ["movement"],
            "reference": {"title": "Movement scan", "view": "movement",
                          "projection": "unknown"},
        })
        self.assertEqual(status, 200)
        asset = payload["asset"]
        metadata = payload["metadata"]
        self.assertEqual(metadata["geometry_role"], "imported_mesh")
        self.assertFalse(metadata["parametric"])
        self.assertFalse(metadata["manufacturing_ready"])
        self.assertEqual(metadata["components"], ["movement"])
        reference = payload["reference"]
        self.assertTrue(reference["id"])

        status, raw = self.get(
            f"/api/re/asset-bytes?id={asset['id']}", raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"v 0 0 0\n")

        status, payload = self.post("/api/re/components/link", {
            "record_type": "reference", "id": reference["id"],
            "components": ["mainplate", "barrel"],
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["components"], ["movement"])

        for value, status_name, source in (
                (40.0, "measured", "calliper"),
                (40.7, "image_extracted", "calibrated photo")):
            body = {
                "target": "case.diameter_mm", "value": value,
                "status": status_name, "method": source,
                "component": "case", "confidence": 0.8,
                "reference_id": reference["id"],
            }
            if status_name == "image_extracted":
                body["uncertainty"] = {"plus_minus_mm": 0.4}
            _, created = self.post("/api/measurements/manual", body)
            self.assertEqual(created["measurement"]["status"], status_name)

        status, payload = self.get("/api/re/measurements/disagreements")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 1)
        disagreement = payload["disagreements"][0]
        self.assertIsNone(disagreement["selected_value"])
        self.assertEqual(len(disagreement["measurements"]), 2)

        measurement_id = disagreement["measurements"][0]["id"]
        status, payload = self.post("/api/re/measurements/update", {
            "id": measurement_id,
            "patch": {"method": "corrected calliper reading", "value": 40.1},
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["measurement"]["method"], "corrected calliper reading")

        status, payload = self.get("/api/re/project")
        self.assertEqual(status, 200)
        self.assertEqual(payload["project"]["id"], project["id"])
        self.assertEqual(payload["workflow"]["evidence_counts"]["references"], 1)
        self.assertEqual(payload["workflow"]["evidence_counts"]["measurements"], 2)
        self.assertEqual(payload["evidence"]["assets"][0]["metadata"]["kind"], "mesh")
        self.assertTrue(payload["disagreements"]["count"] >= 1)

        status, payload = self.get("/api/re/canonical")
        self.assertEqual(status, 200)
        self.assertEqual(payload["design_session"], self.session)
        self.assertEqual(payload["revision"], baseline_revision)
        self.assertEqual(payload["checksum"], baseline_checksum)
        self.assertFalse(payload["canonical_mutation_performed"])
        self.assertIn("case.diameter_mm", payload["current_values"])

        status, state = self.get("/api/state")
        self.assertEqual(state["revision"], baseline_revision)
        self.assertEqual(state["checksum"], baseline_checksum)

        _, payload = self.post("/api/re/projects/update", {
            "id": project["id"],
            "patch": {"stage": "metrology", "stage_status": {"metrology": "in_progress"}},
        })
        self.assertEqual(payload["project"]["stage"], "metrology")
        self.assertEqual(payload["project"]["stage_status"]["metrology"], "in_progress")

        status, payload = self.get("/api/re/projects", session="other_re_session")
        self.assertEqual(status, 200)
        _, isolated = self.get("/api/re/project", session="other_re_session")
        self.assertIsNone(isolated["project"])
        self.assertEqual(isolated["evidence"]["assets"], [])

    def test_invalid_asset_and_unknown_component_are_rejected(self):
        session = "re_phase1_invalid"
        self.expect_error("/api/re/assets", {
            "filename": "front.png", "asset": asset_data_url(b"", "image/png"),
        }, 400, session=session)
        with mock.patch.object(api.kernel_db, "probe_step",
                               return_value={"available": False}):
            self.expect_error("/api/re/assets", {
                "filename": "part.step",
                "asset": asset_data_url(b"ISO-10303-21;", "model/step"),
            }, 400, session=session)
        self.expect_error("/api/re/components/link", {
            "record_type": "reference", "id": "missing", "components": ["not a part"],
        }, 400, session=session)
        with mock.patch.object(api.kernel_db, "probe_step",
                               return_value={"available": True}):
            status, payload = self.post("/api/re/assets", {
                "filename": "probe.step",
                "asset": asset_data_url(b"ISO-10303-21;", "model/step"),
            }, session=session)
        self.assertEqual(status, 200)
        self.assertEqual(payload["metadata"]["kind"], "model")


if __name__ == "__main__":
    unittest.main()
