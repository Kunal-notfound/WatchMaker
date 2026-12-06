"""Phase 3 tests: alignment, bounded plans, explicit apply and rollback."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from watchcad import api
from watchcad import reverse_geometry as geo
from watchcad.schema import new_spec
from watchcad.solver import solve
from watchcad.store import ConversationStore


def raster() -> dict:
    width = height = 48
    values = [0.0] * (width * height)
    for y in range(12, 36):
        for x in range(12, 36):
            values[y * width + x] = 255.0
    return {"width": width, "height": height, "values": values}


class GeometryModelTests(unittest.TestCase):
    def test_alignment_uses_shared_anchors_and_never_invents_a_transform(self):
        views = [
            {"id": "a", "projection": "orthographic",
             "anchors": [{"id": "x", "point_px": [0, 0]},
                         {"id": "y", "point_px": [10, 0]}]},
            {"id": "b", "projection": "orthographic",
             "anchors": [{"id": "x", "point_px": [0, 0]},
                         {"id": "y", "point_px": [20, 0]}]},
            {"id": "c", "projection": "perspective",
             "anchors": [{"id": "x", "point_px": [1, 1]}]},
        ]
        report = geo.alignment_report(views)
        self.assertEqual(report["anchor_view"], "a")
        rows = {row["view_id"]: row for row in report["views"]}
        self.assertEqual(rows["a"]["status"], "anchor")
        self.assertEqual(rows["b"]["status"], "aligned")
        self.assertAlmostEqual(rows["b"]["transform"]["scale"], 2.0, places=4)
        self.assertEqual(rows["b"]["residual_px"], 0.0)
        self.assertEqual(rows["c"]["status"], "unresolved")
        self.assertIsNone(rows["c"]["transform"])
        self.assertFalse(report["engineering_valid"])

    def test_plan_is_bounded_and_mesh_strategy_stays_nonparametric(self):
        spec, _checks = solve(new_spec())
        current = spec.get("case.diameter_mm")
        measurement = {
            "id": "m1", "target": "case.diameter_mm", "value": current * 1.05,
            "status": "measured", "confidence": 0.9, "reference_id": "r1",
        }
        plan = geo.reconstruction_plan(spec, measurements=[measurement],
                                       component="case")
        self.assertEqual(len(plan["ops"]), 1)
        op = plan["ops"][0]
        self.assertEqual(op["current"], current)
        self.assertEqual(op["proposed"], current * 1.05)
        self.assertTrue(op["bounded"])
        self.assertEqual(op["evidence"], ["m1", "r1"])
        self.assertEqual(op["reason"], "reviewed measurement differs from the canonical value")

        huge = dict(measurement, value=current * 1.4)
        skipped_plan = geo.reconstruction_plan(spec, measurements=[huge])
        self.assertEqual(skipped_plan["ops"], [])
        self.assertTrue(skipped_plan["skipped"])

        mesh = geo.reconstruction_plan(
            spec, strategy="mesh",
            evidence={"assets": [{"id": "a1", "filename": "scan.obj",
                                  "metadata": {"geometry_role": "imported_mesh"}}]},
            measurements=[measurement])
        self.assertEqual(mesh["ops"], [])
        self.assertEqual(len(mesh["mesh_steps"]), 1)
        self.assertFalse(mesh["mesh_steps"][0]["parametric"])
        self.assertFalse(mesh["mesh_steps"][0]["manufacturing_ready"])

        with self.assertRaises(geo.GeometryError):
            geo.candidate_from_plan(spec, plan)
        approved = geo.approve_plan(
            plan, reviewed=True, approved=True, note="checked against calliper log")
        candidate, applied, skipped = geo.candidate_from_plan(spec, approved)
        self.assertEqual(applied[0]["path"], "case.diameter_mm")
        self.assertEqual(skipped, [])
        self.assertEqual(candidate.get("case.diameter_mm"),
                         current * 1.05)
        self.assertEqual(
            candidate.provenance.get("case.diameter_mm", {}).get("tag"),
            "reviewed_reconstruction")


class Phase3ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "phase3.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.session = "re_phase3_api"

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

    def test_compare_refine_plan_apply_and_rollback(self):
        _, state = self.get("/api/re/canonical")
        baseline_checksum = state["checksum"]
        baseline_revision = state["revision"]
        current = state["current_values"]["case.diameter_mm"]

        _, compared = self.post("/api/re/geometry/compare", {
            "raster": raster(), "component": "case"})
        self.assertEqual(compared["report"]["kind"], "reference_comparison")
        self.assertTrue(compared["report"]["checksum"])

        _, measured = self.post("/api/measurements/manual", {
            "target": "case.diameter_mm", "value": current * 1.05,
            "status": "measured", "method": "calliper", "component": "case",
            "confidence": 0.9,
        })
        measurement_id = measured["measurement"]["id"]
        _, refined = self.post("/api/re/geometry/refine", {
            "measurement_ids": [measurement_id]})
        self.assertIn("diff", refined)
        self.assertEqual(refined["report"]["kind"], "refinement")

        _, aligned = self.post("/api/re/geometry/align", {
            "views": [
                {"id": "front", "projection": "orthographic",
                 "anchors": [{"id": "a", "point_px": [0, 0]},
                             {"id": "b", "point_px": [10, 0]}]},
                {"id": "rear", "projection": "orthographic",
                 "anchors": [{"id": "a", "point_px": [0, 0]},
                             {"id": "b", "point_px": [20, 0]}]},
            ]})
        self.assertEqual(aligned["alignment"]["resolved_count"], 2)

        _, planned = self.post("/api/re/geometry/plan", {
            "strategy": "parametric", "component": "case",
            "measurement_ids": [measurement_id],
            "alignment_id": aligned["alignment"]["id"],
            "expected_revision": baseline_revision,
        })
        plan = planned["plan"]
        self.assertEqual(len(plan["ops"]), 1)
        self.assertEqual(plan["baseline"]["checksum"], baseline_checksum)
        self.assertEqual(plan["diff"][0]["proposed"], current * 1.05)
        self.assertIn("reason", plan["diff"][0])

        _, approval = self.post("/api/re/geometry/approve", {
            "id": plan["id"], "reviewed": True, "approved": True,
            "note": "calliper value approved after comparing views",
            "reviewer": "bench operator",
        })
        self.assertTrue(approval["plan"]["reviewed"])
        self.assertTrue(approval["plan"]["approved"])

        _, applied = self.post("/api/re/geometry/apply", {
            "id": plan["id"], "reviewed": True, "approved": True,
            "note": "calliper value approved after comparing views",
            "reviewer": "bench operator", "expected_revision": baseline_revision,
        })
        # A fresh snapshot must keep its derivation report array for the UI's
        # applyState(); the RE audit row travels separately as ``re_report``.
        self.assertIsInstance(applied["report"], list)
        commit = applied["re_report"]
        self.assertEqual(commit["kind"], "re_geometry_commit")
        self.assertEqual(commit["before_checksum"], baseline_checksum)
        self.assertNotEqual(commit["after_checksum"], baseline_checksum)
        self.assertTrue(commit["before_version_id"])

        _, state_after = self.get("/api/re/canonical")
        self.assertEqual(state_after["checksum"], commit["after_checksum"])
        self.assertGreater(state_after["revision"], baseline_revision)

        # A stale plan cannot be applied again.
        try:
            self.post("/api/re/geometry/apply", {
                "id": plan["id"], "reviewed": True, "approved": True,
                "expected_revision": baseline_revision,
            })
            self.fail("stale geometry plan should be rejected")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 409)
            exc.close()

        _, rolled = self.post("/api/re/rollback", {
            "id": commit["id"], "approved": True,
            "note": "reverting the reviewed geometry change",
            "expected_revision": state_after["revision"],
        })
        self.assertEqual(rolled["rollback"]["kind"], "re_rollback")
        self.assertTrue(rolled["rollback"]["checksum_restored"])
        _, final_state = self.get("/api/re/canonical")
        self.assertEqual(final_state["checksum"], baseline_checksum)
        self.assertGreater(final_state["revision"], state_after["revision"])


if __name__ == "__main__":
    unittest.main()
