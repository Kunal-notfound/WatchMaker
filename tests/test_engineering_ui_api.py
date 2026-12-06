"""Tests for the engineering-readiness and tolerance endpoints used by the UI.

These endpoints read real solver/check/report evidence.  In particular they
must never infer that a physical prototype has been tested.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchcad import api
from watchcad import readiness
from watchcad.schema import Spec
from watchcad.solver import solve
from watchcad.store import ConversationStore


class ReadinessDerivationTests(unittest.TestCase):
    def setUp(self):
        self.spec, _ = solve(Spec())

    def test_invalid_tolerance_field_is_rejected(self):
        with self.assertRaises(ValueError):
            readiness.validate_tolerance_entries(
                [{"path": "dial.color", "plus_mm": 0.1}], self.spec)
        with self.assertRaises(ValueError):
            readiness.validate_tolerance_entries(
                [{"path": "case.thickness_mm", "plus_mm": -1}], self.spec)

    def test_tolerance_limits_are_nominal_plus_minus_declared(self):
        entries = readiness.validate_tolerance_entries(
            [{"path": "case.thickness_mm", "plus_mm": 0.2, "minus_mm": 0.1}],
            self.spec)
        nominal = float(self.spec.get("case.thickness_mm"))
        self.assertAlmostEqual(entries[0]["upper_mm"], nominal + 0.2)
        self.assertAlmostEqual(entries[0]["lower_mm"], nominal - 0.1)

    def test_no_stage_above_l2_is_met_without_evidence(self):
        report = readiness.derive_readiness(
            spec=self.spec, checks=[], scene={"parts": [], "triangles": 0},
            reports=[], kernel={"available": False})
        self.assertEqual(report["stages"][0]["status"], "met")
        self.assertEqual(report["stages"][2]["status"], "pending")
        self.assertEqual(report["stages"][5]["status"], "pending")
        self.assertEqual(report["current_level"], 1)


class EngineeringEvidenceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "evidence.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        api.STORE = cls.old_store
        cls.store.close()
        cls.tmp.cleanup()

    def setUp(self):
        self.session = f"evidence-{uuid.uuid4().hex[:10]}"

    def request(self, method, path, body=None):
        headers = {"X-WatchCAD-Session": self.session}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data,
                                         headers=headers, method=method)
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body):
        return self.request("POST", path, body)

    def test_tolerance_round_trip_and_validation(self):
        _, state = self.get("/api/state")
        revision = state["revision"]
        status, payload = self.post("/api/engineering/tolerances", {
            "entries": [{"path": "case.thickness_mm", "plus_mm": 0.15,
                         "minus_mm": 0.10, "note": "machined case"}],
            "expected_revision": revision,
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["report"]["kind"], "tolerance")
        status, listing = self.get("/api/engineering/tolerances")
        self.assertEqual(status, 200)
        self.assertEqual(listing["entries"][0]["path"], "case.thickness_mm")
        self.assertAlmostEqual(listing["entries"][0]["upper_mm"],
                               listing["nominals"]["case.thickness_mm"] + 0.15)
        request = urllib.request.Request(
            self.base + "/api/engineering/tolerances",
            data=json.dumps({"entries": [{"path": "dial.color", "plus_mm": 1}]}).encode(),
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": self.session})
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request)
        self.assertEqual(raised.exception.code, 400)

    def test_readiness_is_evidence_based(self):
        status, payload = self.get("/api/engineering/readiness")
        self.assertEqual(status, 200)
        report = payload["readiness"]
        self.assertEqual(report["kind"], "readiness")
        self.assertEqual(report["stages"][0]["status"], "met")
        self.assertEqual(report["stages"][5]["status"], "pending")
        _, kernel = self.get("/api/engineering/kernel")
        self.assertEqual(report["kernel_step"], bool(kernel["available"]))
        unsupported = " ".join(report["unsupported"])
        if kernel["available"]:
            self.assertNotIn("STEP/B-rep export is not available", unsupported)
            self.assertIn("validated scope", unsupported)
        else:
            self.assertIn("No solid-kernel boolean", unsupported)
            self.assertIn("STEP/B-rep export is not available", unsupported)

        status, payload = self.post("/api/engineering/approval", {
            "level": 5, "note": "Prototype tested and signed off",
            "approver": "test engineer"})
        self.assertEqual(status, 200)
        _, payload = self.get("/api/engineering/readiness")
        report = payload["readiness"]
        # A recorded prototype approval cannot skip L3/L4 evidence.
        self.assertEqual(report["stages"][5]["status"], "blocked")
        self.assertLess(report["current_level"], 5)
        self.assertTrue(report["stages"][5]["manual_required"])
        self.assertTrue(report["stages"][5]["evidence"][0]["records"])

        request = urllib.request.Request(
            self.base + "/api/engineering/approval",
            data=json.dumps({"level": 5, "note": "ok"}).encode(),
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": self.session})
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request)
        self.assertEqual(raised.exception.code, 400)

    def test_stale_interference_does_not_satisfy_l3(self):
        _, state = self.get("/api/state")
        status, payload = self.post("/api/engineering/interference", {
            "expected_revision": state["revision"]})
        self.assertEqual(status, 200)
        status, payload = self.get("/api/engineering/readiness")
        report = payload["readiness"]
        l3 = report["stages"][3]
        self.assertIn("swept_volume", [row["kind"] for row in l3["evidence"]])
        self.assertNotEqual(l3["status"], "met")  # swept report still missing
        _, changed = self.post("/api/set", {
            "path": "case.diameter_mm", "value": 41.0,
            "expected_revision": state["revision"]})
        self.assertGreater(changed["revision"], state["revision"])
        _, payload = self.get("/api/engineering/readiness")
        self.assertEqual(payload["readiness"]["stages"][3]["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
