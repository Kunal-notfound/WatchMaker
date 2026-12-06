"""Phase 4 tests: mechanical records and observed/hypothesised constraints."""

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
from watchcad import mechanics as mechanics_db
from watchcad.store import ConversationStore


class MechanicsModelTests(unittest.TestCase):
    def test_component_records_and_constraint_graph_preserve_uncertainty(self):
        components = [
            {"component_id": "case", "label": "Case envelope",
             "class": "structural", "canonical_component": "case",
             "dimensions": {"case.diameter_mm": 42.0},
             "position_mm": [0, 0, 0], "axis": [0, 0, 1],
             "material": "316L stainless steel", "evidence": ["asset_1"],
             "confidence": 0.9, "accuracy_status": "measured"},
            {"component_id": "barrel", "label": "Barrel candidate",
             "class": "rotating", "dimensions": {"barrel_diameter_mm": 12.0},
             "material": "unknown", "evidence": ["vp_1"],
             "confidence": 0.55},
            {"component_id": "crown", "label": "Crown stem",
             "class": "functional", "canonical_component": "crown",
             "evidence": ["asset_1"], "accuracy_status": "observed"},
        ]
        relations = [
            {"type": "fixed", "source": "case", "target": "crown",
             "evidence": ["asset_1"], "accuracy_status": "observed",
             "observed": True},
            {"type": "gear", "source": "barrel", "target": "crown",
             "evidence": ["vp_1"], "ratio": 3.5,
             "reason": "visual candidate only"},
            {"type": "revolute", "source": "crown", "target": "case",
             "axis": [0, 0, 1], "evidence": ["asset_1"]},
        ]
        report = mechanics_db.build_mechanism_report(
            components, relations, checksum="abc123", revision=4)
        self.assertEqual(report["kind"], "re_mechanism")
        self.assertEqual(report["component_class_counts"], {
            "structural": 1, "rotating": 1, "functional": 1})
        self.assertEqual(report["relation_counts"]["gear"], 1)
        self.assertEqual(report["relation_counts"]["cam"], 0)
        self.assertEqual(report["observed_count"], 1)
        self.assertEqual(report["hypothesis_count"], 2)
        self.assertFalse(report["can_mutate_spec"])
        self.assertFalse(report["identification_performed"])
        self.assertEqual(report["constraint_graph"]["nodes"],
                         ["case", "barrel", "crown"])
        gear = next(item for item in report["relations"]
                    if item["type"] == "gear")
        self.assertTrue(gear["hypothesis"])
        self.assertEqual(gear["parameters"]["ratio"], 3.5)
        self.assertLessEqual(gear["confidence"], 0.7)
        case = next(item for item in report["components"]
                    if item["component_id"] == "case")
        self.assertEqual(case["field_scope"][0], "case.diameter_mm")
        self.assertEqual(case["dimensions"]["case.diameter_mm"], 42.0)
        self.assertEqual(case["pose"]["axis"], [0, 0, 1])

        reviewed = mechanics_db.review_mechanism(report, {
            "reviewer": "bench operator",
            "note": "confirmed after opening the caseback",
            "components": {
                "barrel": {"decision": "correct", "material": "brass",
                           "accuracy_status": "validated"},
            },
            "relations": {
                gear["id"]: {"decision": "reject",
                             "note": "no gear mesh is visible"},
            },
        })
        self.assertTrue(reviewed["reviewed"])
        self.assertFalse(reviewed["approved"])
        reviewed_barrel = next(item for item in reviewed["components"]
                               if item["component_id"] == "barrel")
        self.assertEqual(reviewed_barrel["material"], "brass")
        self.assertEqual(reviewed_barrel["accuracy_status"], "validated")
        reviewed_gear = next(item for item in reviewed["relations"]
                             if item["id"] == gear["id"])
        self.assertTrue(reviewed_gear["hypothesis"])
        self.assertEqual(reviewed_gear["accuracy_status"], "unknown")

    def test_invalid_relations_are_refused(self):
        with self.assertRaises(mechanics_db.MechanicsError):
            mechanics_db.normalise_relation({"type": "lever", "source": "a",
                                             "target": "b", "evidence": ["x"]})
        with self.assertRaises(mechanics_db.MechanicsError):
            mechanics_db.normalise_relation({"type": "gear", "source": "a",
                                             "target": "a", "evidence": ["x"]})
        with self.assertRaises(mechanics_db.MechanicsError):
            mechanics_db.normalise_component({"class": "rotating",
                                              "evidence": ["x"]})
        with self.assertRaises(mechanics_db.MechanicsError):
            mechanics_db.build_mechanism_report(
                [{"component_id": "a", "class": "structural",
                  "evidence": ["x"]},
                 {"component_id": "a", "class": "functional",
                  "evidence": ["x"]}])


class Phase4ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "phase4.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.session = "re_phase4_api"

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

    def test_mechanism_graph_build_review_and_index(self):
        _, schema = self.get("/api/re/mechanism/schema")
        self.assertIn("cam", schema["relation_classes"])
        self.assertIn("rotating", schema["component_classes"])
        self.assertIn("case", schema["canonical_components"])

        _, built = self.post("/api/re/mechanism/build", {
            "components": [
                {"component_id": "case", "label": "Case", "class": "structural",
                 "canonical_component": "case", "evidence": ["photo_1"],
                 "accuracy_status": "observed"},
                {"component_id": "rotor", "label": "Rotor candidate",
                 "class": "rotating", "evidence": ["vp_1"], "axis": [0, 0, 1]},
            ],
            "relations": [
                {"type": "revolute", "source": "rotor", "target": "case",
                 "axis": [0, 0, 1], "evidence": ["photo_1"],
                 "accuracy_status": "observed", "observed": True},
                {"type": "spring", "source": "rotor", "target": "case",
                 "evidence": ["vp_1"], "rate": 0.4, "unit": "uN.m/rad"},
            ],
        })
        graph = built["mechanism"]
        self.assertEqual(graph["kind"], "re_mechanism")
        self.assertEqual(graph["observed_count"], 1)
        self.assertEqual(graph["hypothesis_count"], 1)
        self.assertEqual(graph["relation_counts"]["spring"], 1)
        self.assertEqual(graph["can_mutate_spec"], False)

        spring = next(item for item in graph["relations"]
                      if item["type"] == "spring")
        _, reviewed = self.post("/api/re/mechanism/review", {
            "id": graph["id"], "reviewer": "bench operator",
            "note": "spring rate measured on the bench",
            "components": {"rotor": {"decision": "accept"}},
            "relations": {spring["id"]: {"decision": "correct",
                                         "observed": True, "confidence": 0.99}},
        })
        self.assertTrue(reviewed["mechanism"]["reviewed"])
        updated = next(item for item in reviewed["mechanism"]["relations"]
                       if item["id"] == spring["id"])
        self.assertTrue(updated["observed"])
        self.assertEqual(updated["accuracy_status"], "validated")
        self.assertLessEqual(updated["confidence"], 0.95)
        self.assertEqual(reviewed["mechanism"]["observed_count"], 2)
        self.assertEqual(reviewed["mechanism"]["hypothesis_count"], 0)
        self.assertEqual(reviewed["review"]["kind"], "re_mechanism_review")

        _, project = self.get("/api/re/project")
        self.assertGreaterEqual(
            project["workflow"]["evidence_counts"]["mechanism_graphs"], 2)
        _, listing = self.get("/api/re/mechanisms")
        self.assertEqual(len(listing["mechanisms"]), 2)


if __name__ == "__main__":
    unittest.main()
