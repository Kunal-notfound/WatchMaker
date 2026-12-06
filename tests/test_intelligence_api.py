"""Source-grounded research, intelligence and assembly API contracts.

These tests exercise the full local HTTP path, not just the isolated modules:
source citations and conflicts stay visible, advisory results never mutate the
canonical spec, and applying reviewed fields requires an explicit approval and
an exact, revision-fenced rollback.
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

from watchcad import api, assembly, starters, watch_research
from watchcad.solver import solve
from watchcad.store import ConversationStore


def path_value(document: dict, path: str):
    node = document
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


class IntelligenceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "intelligence.sqlite3"))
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
        self.session = "intelligence-" + self._testMethodName

    def request(self, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": self.session},
            method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def reset(self, starter: str = "integrated-luxury"):
        status, payload = self.request("/api/reset", {"starter": starter})
        self.assertEqual(status, 200, payload)
        return payload

    def test_research_catalog_exposes_sources_conflicts_and_unknowns(self):
        status, payload = self.request("/api/intelligence/catalogue")
        self.assertEqual(status, 200)
        self.assertEqual(payload["default"], starters.DEFAULT_STARTER)
        self.assertIn("jacob-opera-vantara",
                      [row["id"] for row in payload["starters"]])
        self.assertIn("unknown", payload["statuses"])

        status, payload = self.request(
            "/api/intelligence/research?q=Opera%20Vantara")
        self.assertEqual(status, 200, payload)
        report = payload["research"]
        self.assertEqual(report["identity_status"], "documented")
        self.assertEqual(report["resolved"]["model_id"], "jacob-opera-vantara")
        self.assertFalse(report["can_mutate_spec"])
        source_ids = {row["id"] for row in report["sources"]}
        for row in report["parameters"]:
            self.assertIn(row["status"], report["accuracy_statuses"])
            self.assertTrue(row["sources"])
            self.assertTrue(source_ids.issuperset(row["sources"]))
            self.assertFalse(row["can_mutate_spec"])
        conflicts = {row["path"] for row in report["conflicts"]}
        self.assertIn("case.material", conflicts)
        self.assertIn("movement.calibre_id", conflicts)
        for row in report["conflicts"]:
            self.assertGreaterEqual(len(row["conflicts"][0]["values"]), 2)
            self.assertFalse(row["conflicts"][0]["resolved"])

        status, payload = self.request(
            "/api/intelligence/research?q=not%20a%20known%20watch%20model")
        self.assertEqual(status, 200)
        self.assertEqual(payload["research"]["identity_status"], "unknown")
        self.assertIsNone(payload["research"]["resolved"])
        self.assertEqual(payload["research"]["parameters"], [])

    def test_research_ops_exclude_conflicts_and_unpublished_calibre(self):
        spec = starters.build_starter(starters.DEFAULT_STARTER)
        report = watch_research.research(spec.get("meta.name"), include_web=False)
        ops = watch_research.spec_ops(report)
        paths = {row["path"] for row in ops}
        self.assertIn("case.diameter_mm", paths)
        self.assertNotIn("case.material", paths)
        self.assertNotIn("movement.calibre_id", paths)
        self.assertTrue(all(row["status"] == "documented" for row in ops))
        self.assertTrue(all(row["sources"] for row in ops))

    def test_ml_route_is_capped_evidenced_and_fail_closed(self):
        status, payload = self.request("/api/intelligence/ml/adapters?task=detection")
        self.assertEqual(status, 200)
        self.assertLessEqual(payload["confidence_cap"], 0.9)
        self.assertEqual(payload["tasks"], list(api.ml_db.TASKS))
        self.assertFalse(payload["can_mutate_spec"])
        self.assertTrue(all(not row["capabilities"]["learned"]
                            for row in payload["adapters"]))

        status, payload = self.request("/api/intelligence/ml/analyse", {
            "task": "detection",
            "features": [{"id": "feat_1", "type": "circle",
                          "radius_px": 5.0, "centre_px": [10.0, 10.0]}],
            "reference_ids": ["asset:front"],
        })
        self.assertEqual(status, 200, payload)
        report = payload["report"]
        self.assertEqual(report["kind"], "ml_intelligence")
        self.assertEqual(report["task"], "detection")
        self.assertLessEqual(report["confidence"], report["confidence_cap"])
        self.assertTrue(report["needs_review"])
        self.assertFalse(report["can_mutate_spec"])
        self.assertFalse(report["identification_claim"])
        self.assertIn("asset:front", report["evidence"])

        status, payload = self.request("/api/intelligence/ml/analyse", {
            "task": "detection",
            "features": [{"id": "feat_1", "type": "circle"}],
            "reference_ids": ["this is definitely the exact model"],
        })
        self.assertEqual(status, 400, payload)
        self.assertIn("exact identification", payload.get("error", ""))

    def test_assembly_report_synthesises_and_validates_without_confirming(self):
        self.reset()
        status, payload = self.request("/api/intelligence/assembly/build", {
            "query": "Opera Vantara",
        })
        self.assertEqual(status, 200, payload)
        report = payload["report"]
        self.assertEqual(report["kind"], "assembly_intelligence")
        self.assertTrue(report["hypotheses"]["hypotheses"])
        self.assertTrue(report["constraints"]["candidate_checks"])
        self.assertTrue(report["constraints"]["survivors"])
        for row in report["hypotheses"]["hypotheses"]:
            self.assertFalse(row["confirmed"])
            self.assertFalse(row["can_mutate_spec"])
            self.assertFalse(row["can_become_canonical"])
            self.assertTrue(row["discriminating_evidence"])
        self.assertFalse(report["assembly"]["can_mutate_spec"])
        views = {row["id"] for row in report["assembly"]["views"]}
        self.assertEqual(views, {"front", "rear", "section", "exploded"})
        self.assertTrue(any(row["type"] == "gear_mesh"
                            for row in report["assembly"]["parts"]))
        self.assertTrue(any(row["type"] == "gear"
                            for row in report["assembly"]["joints"]))
        self.assertEqual(report["kinematics"]["status"], "pass")
        self.assertTrue(report["validation"]["final_commit_allowed"])
        self.assertEqual(report["validation"]["blocked"], [])
        self.assertTrue(report["spec_ops"])

        status, payload = self.request("/api/intelligence/reports?kind=assembly_intelligence")
        self.assertEqual(status, 200)
        self.assertIn(report["id"], [row["id"] for row in payload["reports"]])
        status, payload = self.request(
            "/api/intelligence/report?id=" + report["id"])
        self.assertEqual(status, 200)
        self.assertEqual(payload["report"]["id"], report["id"])

    def test_constraint_solver_rejects_impossible_ratios(self):
        spec, _ = solve(starters.build_starter(starters.DEFAULT_STARTER))
        hypotheses = assembly.generate_hidden_hypotheses(
            spec, watch_research.research("Opera Vantara", include_web=False))
        hypotheses["hypotheses"][0]["constraints"] = [{
            "id": "study:impossible",
            "hypothesis_id": hypotheses["hypotheses"][0]["id"],
            "kind": "gear_ratio",
            "target_ratio": 100000.0,
            "max_centre_mm": 2.0,
            "min_pinion_teeth": 6,
            "max_wheel_teeth": 120,
            "status": "inferred",
        }]
        solved = assembly.solve_constraints(spec, hypotheses)
        rejected = [row for row in solved["candidate_checks"]
                    if row["id"] == "study:impossible"]
        self.assertEqual(len(rejected), 1)
        self.assertFalse(rejected[0]["passed"])
        self.assertEqual(rejected[0]["status"], "rejected")
        survivor = next(row for row in solved["survivors"]
                        if row["id"] == hypotheses["hypotheses"][0]["id"])
        self.assertEqual(survivor["status"], "rejected")
        self.assertIn("study:impossible", survivor["rejected_constraints"])

    def test_review_apply_and_exact_rollback(self):
        before_state = self.reset()
        before_checksum = before_state["checksum"]
        before_revision = before_state["revision"]
        before_spec = before_state["spec"]["data"]

        status, payload = self.request("/api/intelligence/assembly/build", {
            "query": "Opera Vantara",
        })
        self.assertEqual(status, 200, payload)
        report = payload["report"]
        report_id = report["id"]
        hypothesis = report["hypotheses"]["hypotheses"][0]

        status, payload = self.request("/api/intelligence/assembly/build", {
            "query": "Opera Vantara", "expected_revision": before_revision + 99,
        })
        self.assertEqual(status, 409, payload)

        status, payload = self.request("/api/intelligence/assembly/review", {
            "id": report_id, "hypothesis_id": hypothesis["id"],
            "decision": "accepted",
            "evidence": "published photographs show a nested carrier",
        })
        self.assertEqual(status, 200, payload)
        reviewed = payload["report"]
        self.assertEqual(reviewed["review_summary"]["observed_count"], 1)
        self.assertEqual(reviewed["review_summary"]["hypothesis_count"],
                         len(reviewed["hypotheses"]["hypotheses"]))
        self.assertFalse(payload["hypothesis"]["confirmed"])
        self.assertFalse(payload["hypothesis"]["can_become_canonical"])

        status, payload = self.request("/api/intelligence/apply", {
            "id": report_id, "reviewed": True, "approved": False,
            "note": "apply researched dimensions after review",
        })
        self.assertEqual(status, 400, payload)

        status, payload = self.request("/api/intelligence/apply", {
            "id": report_id, "reviewed": True, "approved": True,
            "note": "apply researched dimensions after review",
            "expected_revision": before_revision + 99,
        })
        self.assertEqual(status, 409, payload)

        status, payload = self.request("/api/intelligence/apply", {
            "id": report_id, "reviewed": True, "approved": True,
            "note": "apply researched dimensions after review",
            "expected_revision": before_revision,
        })
        self.assertEqual(status, 200, payload)
        self.assertIsInstance(payload["report"], list)
        commit = payload["intelligence_commit"]
        self.assertEqual(commit["kind"], "intelligence_commit")
        self.assertEqual(commit["report_id"], report_id)
        self.assertTrue(commit["applied"])
        after_checksum = payload["checksum"]
        self.assertNotEqual(after_checksum, before_checksum)
        self.assertGreater(payload["revision"], before_revision)
        for path in commit["applied"]:
            self.assertNotEqual(path_value(payload["spec"]["data"], path),
                                path_value(before_spec, path))

        status, payload = self.request("/api/intelligence/rollback", {
            "id": commit["id"], "approved": True,
            "note": "revert the reviewed apply",
            "expected_revision": payload["revision"] + 99,
        })
        self.assertEqual(status, 409, payload)

        status, state = self.request("/api/state")
        self.assertEqual(status, 200)
        current_revision = state["revision"]
        status, payload = self.request("/api/intelligence/rollback", {
            "id": commit["id"], "approved": True,
            "note": "revert the reviewed apply",
            "expected_revision": current_revision,
        })
        self.assertEqual(status, 200, payload)
        rollback = payload["rollback"]
        self.assertEqual(rollback["kind"], "intelligence_rollback")
        self.assertTrue(rollback["checksum_restored"])
        self.assertEqual(payload["checksum"], before_checksum)
        self.assertIsInstance(payload["report"], list)
        for path in commit["applied"]:
            self.assertEqual(path_value(payload["spec"]["data"], path),
                             path_value(before_spec, path))


if __name__ == "__main__":
    unittest.main()
