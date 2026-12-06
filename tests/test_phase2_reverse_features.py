"""Phase 2 tests: persisted feature reports, vision review and job control."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchcad import api, vision
from watchcad.agent.context import AgentCancelled
from watchcad.calibration import GrayImage
from watchcad.reverse_jobs import JobManager
from watchcad.store import ConversationStore


def raster() -> dict:
    width = height = 48
    values = [0.0] * (width * height)
    for y in range(12, 36):
        for x in range(12, 36):
            values[y * width + x] = 255.0
    return {"width": width, "height": height, "values": values}


class Phase2ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "phase2.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.session = "re_phase2_api"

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

    def test_feature_extraction_is_persisted_and_indexed(self):
        _, payload = self.post("/api/re/features/extract", {"raster": raster()})
        report = payload["report"]
        self.assertTrue(report["id"])
        self.assertEqual(report["kind"], "feature")
        self.assertIn("limitations", report)
        self.assertEqual(report["can_mutate_spec"], False)
        _, found = self.get("/api/re/project")
        self.assertGreaterEqual(found["workflow"]["evidence_counts"]["features"], 1)
        self.assertTrue(any(item["id"] == report["id"]
                            for item in found["evidence"]["feature_reports"]))

        # The shared reference workbench now persists through the same helper.
        _, shared = self.post("/api/references/analyse", {"raster": raster()})
        self.assertTrue(shared["report"]["id"])
        self.assertNotEqual(shared["report"]["id"], report["id"])

    def test_vision_proposals_are_structured_and_human_review_is_explicit(self):
        _, payload = self.post("/api/re/vision/propose", {
            "adapter": "deterministic", "raster": raster(),
            "reference_ids": [],
        })
        report = payload["report"]
        self.assertEqual(report["kind"], "re_vision_proposal")
        self.assertTrue(report["proposals"])
        self.assertEqual(report["identification_performed"], False)
        self.assertEqual(report["can_mutate_spec"], False)
        for item in report["proposals"]:
            self.assertLessEqual(item["confidence"], item["confidence_cap"])
            self.assertLessEqual(item["confidence"], 0.30)
            self.assertEqual(item["accuracy_status"], "inferred")
            self.assertEqual(item["review"]["status"], "needs_review")
            self.assertFalse(item["identification_claim"])

        proposal = report["proposals"][0]
        _, reviewed = self.post("/api/re/vision/review", {
            "id": report["id"],
            "patch": {"decision": "correct", "label": "visible circular edge",
                      "confidence": 0.99, "reviewer": "bench operator",
                      "note": "checked against the photograph"},
        })
        updated = reviewed["proposal"]
        self.assertEqual(updated["id"], report["id"])
        self.assertEqual(updated["label"], "visible circular edge")
        self.assertEqual(updated["accuracy_status"], "user_confirmed")
        self.assertLessEqual(updated["confidence"], 0.95)
        self.assertEqual(updated["review"]["reviewer"], "bench operator")
        self.assertEqual(reviewed["review"]["kind"], "re_vision_review")

        self.error("/api/re/vision/review", {
            "id": report["id"],
            "patch": {"decision": "accept", "label": "definitely the exact model"},
        })

    def test_exact_identification_claims_are_rejected_from_any_adapter(self):
        class ExactAdapter(vision.VisionAdapter):
            name = "test_exact"
            description = "rejects exact claims"

            def propose(self, features, **kwargs):
                return [{"label": "definitely the exact model",
                         "category": "component_candidate", "confidence": 0.9}]

        vision.register_adapter(ExactAdapter())
        try:
            payload = self.error("/api/re/vision/propose", {
                "adapter": "test_exact", "raster": raster(),
            })
            self.assertIn("exact identification", payload["error"])
        finally:
            vision._ADAPTERS.pop("test_exact", None)

    def test_jobs_persist_progress_and_can_be_cancelled(self):
        _, payload = self.post("/api/re/jobs/start", {
            "kind": "feature_extraction", "payload": {"raster": raster()},
        })
        job_id = payload["job"]["id"]
        deadline = time.time() + 5
        status = ""
        while time.time() < deadline:
            _, state = self.get(f"/api/re/jobs?id={job_id}")
            status = state["job"]["status"]
            if status in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.02)
        self.assertEqual(status, "succeeded")
        self.assertEqual(state["job"]["progress"], 1.0)
        stored = self.store.get_report(job_id)
        self.assertEqual(stored["kind"], "re_job")
        self.assertEqual(stored["status"], "succeeded")
        _, listing = self.get("/api/re/jobs")
        self.assertTrue(any(item["id"] == job_id for item in listing["jobs"]))

        # Direct manager coverage for cooperative cancellation.
        manager = JobManager()

        def worker(job, _payload):
            while True:
                job.progress(0.5, "waiting", "checking cancellation")

        job = manager.start("cancel_session", "slow", worker, {}, timeout_s=10)
        time.sleep(0.02)
        cancelled = manager.cancel(job.id, "cancel_session")
        self.assertIsNotNone(cancelled)
        deadline = time.time() + 2
        while time.time() < deadline and not job.terminal:
            time.sleep(0.01)
        self.assertEqual(job.status, "cancelled")
        with self.assertRaises(AgentCancelled):
            job.checkpoint()


if __name__ == "__main__":
    unittest.main()
