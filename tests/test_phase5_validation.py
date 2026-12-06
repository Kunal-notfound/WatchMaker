"""Phase 5 tests: validation aggregation, authorization and final RE commit."""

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

from watchcad import api
from watchcad import re_validation as validation_db
from watchcad.store import ConversationStore


def data_url(blob: bytes, mime: str) -> str:
    return "data:" + mime + ";base64," + base64.b64encode(blob).decode("ascii")


class ValidationModelTests(unittest.TestCase):
    def test_authorization_requires_a_defensible_validation(self):
        with self.assertRaises(validation_db.ValidationError):
            validation_db.prepare_final_commit(
                {"kind": "re_validation", "final_commit_allowed": False,
                 "status": "pending", "blocked_codes": [], "pending_codes": ["metrology"]},
                reviewed=True, approved=True, note="operator checked the evidence")
        validation = {
            "kind": "re_validation", "final_commit_allowed": True,
            "status": "pass", "checksum": "abc123", "revision": 2,
            "created_at": 123.0,
        }
        with self.assertRaises(validation_db.ValidationError):
            validation_db.prepare_final_commit(
                validation, reviewed=True, approved=False,
                note="operator checked the evidence")
        authorized = validation_db.prepare_final_commit(
            validation, reviewed=True, approved=True,
            note="operator checked every conflicting measurement",
            reviewer="bench operator")
        self.assertTrue(authorized["final_commit_authorized"])
        self.assertEqual(authorized["authorization"]["checksum"], "abc123")
        self.assertEqual(authorized["review"]["reviewer"], "bench operator")

    def test_validation_keeps_disagreements_visible(self):
        report = validation_db.validate_re_session(
            evidence={"assets": [{"id": "a1"}], "measurements": [
                {"id": "m1", "target": "case.diameter_mm", "value": 42.0,
                 "status": "measured", "confidence": 0.9},
                {"id": "m2", "target": "case.diameter_mm", "value": 44.0,
                 "status": "estimated", "confidence": 0.5},
            ]},
            checksum="abc123", revision=2, reports=[], kernel={"available": False})
        metrology = next(row for row in report["stages"]
                         if row["code"] == "metrology")
        self.assertEqual(metrology["status"], "blocked")
        self.assertFalse(report["final_commit_allowed"])
        self.assertEqual(report["measurement_disagreements"]["count"], 1)
        self.assertIsNone(report["measurement_disagreements"]
                          ["disagreements"][0]["selected_value"])


class Phase5ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "phase5.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.session = "re_phase5_api"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        api.STORE = cls.old_store
        cls.store.close()
        cls.tmp.cleanup()

    def request(self, path, body=None):
        headers = {"X-WatchCAD-Session": self.session}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())

    def post(self, path, body):
        return self.request(path, body)

    def get(self, path):
        return self.request(path)

    def error(self, path, body, code=400):
        try:
            self.post(path, body)
            self.fail(f"expected HTTP {code} for {path}")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, code)
            payload = json.loads(exc.read())
            exc.close()
            self.assertIn("error", payload)
            return payload

    def test_validation_authorization_final_commit_and_rollback(self):
        _, state = self.get("/api/re/canonical")
        baseline = state["checksum"]
        revision = state["revision"]
        current = state["current_values"]["case.diameter_mm"]

        self.post("/api/re/projects", {"title": "Phase 5 bench watch"})
        self.post("/api/re/assets", {
            "filename": "front.png",
            "asset": data_url(b"\x89PNG\r\n\x1a\n", "image/png"),
            "kind": "image", "units": "mm", "source": "bench photograph",
        })
        _, measured = self.post("/api/measurements/manual", {
            "target": "case.diameter_mm", "value": current * 1.05,
            "status": "measured", "method": "calliper", "component": "case",
            "confidence": 0.9,
        })
        measurement_id = measured["measurement"]["id"]
        _, planned = self.post("/api/re/geometry/plan", {
            "strategy": "parametric", "component": "case",
            "measurement_ids": [measurement_id],
            "expected_revision": revision,
        })
        plan = planned["plan"]
        self.post("/api/re/geometry/approve", {
            "id": plan["id"], "reviewed": True, "approved": True,
            "note": "checked against the calibrated calliper log",
        })
        _, mechanism = self.post("/api/re/mechanism/build", {
            "components": [
                {"component_id": "case", "label": "Case", "class": "structural",
                 "canonical_component": "case", "evidence": ["photo_1"],
                 "accuracy_status": "observed"},
                {"component_id": "crown", "label": "Crown", "class": "functional",
                 "canonical_component": "crown", "evidence": ["photo_1"],
                 "accuracy_status": "observed"},
            ],
            "relations": [
                {"type": "revolute", "source": "crown", "target": "case",
                 "axis": [0, 0, 1], "evidence": ["photo_1"],
                 "accuracy_status": "observed", "observed": True},
            ],
        })
        self.assertEqual(mechanism["mechanism"]["hypothesis_count"], 0)

        denied = self.error("/api/re/commit/final", {
            "plan_id": plan["id"], "reviewed": True, "approved": True,
            "note": "attempted without validation authorization",
            "expected_revision": revision,
        }, code=404)
        self.assertIn("authorization", denied["error"])

        _, validated = self.post("/api/re/validation/run", {
            "expected_revision": revision})
        validation = validated["validation"]
        self.assertEqual(validation["checksum"], baseline)
        self.assertTrue(validation["final_commit_allowed"], validation)
        stages = {row["code"]: row["status"] for row in validation["stages"]}
        self.assertEqual(stages["metrology"], "pass")
        self.assertEqual(stages["geometry"], "pass")
        self.assertEqual(stages["mechanics"], "pass")
        self.assertIn("kernel", stages)

        self.error("/api/re/validation/review", {
            "id": validation["id"], "reviewed": True, "approved": True,
            "note": "too short",
        })
        _, authorized = self.post("/api/re/validation/review", {
            "id": validation["id"], "reviewed": True, "approved": True,
            "note": "every source was checked and the calliper log agrees",
            "reviewer": "bench operator",
        })
        self.assertTrue(authorized["authorization"]["final_commit_authorized"])

        _, committed = self.post("/api/re/commit/final", {
            "id": authorized["authorization"]["id"], "plan_id": plan["id"],
            "reviewed": True, "approved": True,
            "note": "final reviewed reverse-engineering commit",
            "expected_revision": revision,
        })
        self.assertIsInstance(committed["report"], list)
        final_commit = committed["re_report"]
        self.assertEqual(final_commit["kind"], "re_commit")
        self.assertEqual(final_commit["stage"], "final")
        self.assertEqual(final_commit["before_checksum"], baseline)
        self.assertNotEqual(final_commit["after_checksum"], baseline)
        self.assertTrue(final_commit["before_version_id"])

        _, after = self.get("/api/re/canonical")
        self.assertEqual(after["checksum"], final_commit["after_checksum"])
        self.assertGreater(after["revision"], revision)
        _, listing = self.get("/api/re/validation")
        self.assertTrue(any(row["kind"] == "re_commit" for row in listing["reports"]))

        _, rolled = self.post("/api/re/rollback", {
            "id": final_commit["id"], "approved": True,
            "note": "revert the final reverse-engineering commit",
            "expected_revision": after["revision"],
        })
        self.assertTrue(rolled["rollback"]["checksum_restored"])
        _, restored = self.get("/api/re/canonical")
        self.assertEqual(restored["checksum"], baseline)
        self.assertGreater(restored["revision"], after["revision"])


if __name__ == "__main__":
    unittest.main()
