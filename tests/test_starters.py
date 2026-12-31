"""Starter designs and the persisted design library.

The starters must be real parametric specifications: they solve, build geometry
through the normal pipeline and clear the deterministic verifier.  The library
endpoints must create, duplicate, rename, open and delete those designs without
bypassing the canonical spec.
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

from watchcad import api
from watchcad.parts import build_scene
from watchcad.solver import solve
from watchcad.starters import (
    BUILDERS, DEFAULT_STARTER, build_starter, starter_catalog,
)
from watchcad.store import ConversationStore
from watchcad.verify import verify


class StarterSpecTests(unittest.TestCase):
    def test_catalogue_has_five_source_grounded_starters(self):
        catalog = starter_catalog()
        self.assertEqual([row["id"] for row in catalog], list(BUILDERS))
        self.assertEqual(len(catalog), 5)
        defaults = [row for row in catalog if row["default"]]
        self.assertEqual(len(defaults), 1)
        self.assertEqual(defaults[0]["id"], DEFAULT_STARTER)
        self.assertEqual(DEFAULT_STARTER, "jacob-opera-vantara")
        for row in catalog:
            self.assertTrue(row["name"])
            self.assertTrue(row["tagline"])
            self.assertTrue(row["description"])
            self.assertTrue(row["prompt"])
            self.assertTrue(row["source_ids"])
            self.assertTrue(row["limitations"])
            self.assertIn("diameter_mm", row["summary"])
            self.assertIn("inferred_fields", row)
        vantara = next(row for row in catalog if row["id"] == DEFAULT_STARTER)
        self.assertTrue(any("calibre" in str(row.get("path") or "")
                            for row in vantara["conflicts"]))
        self.assertIn("case.thickness_mm", vantara["inferred_fields"])

    def test_every_starter_solves_builds_and_passes_its_hard_checks(self):
        for starter_id in BUILDERS:
            with self.subTest(starter=starter_id):
                spec = build_starter(starter_id)
                self.assertEqual(spec.get("meta.name"),
                                 next(row["name"] for row in starter_catalog()
                                      if row["id"] == starter_id))
                errors = [row for row in spec.validate()
                          if row.get("level") == "error"]
                self.assertEqual(errors, [])
                solved, report = solve(spec)
                self.assertTrue(report)
                scene = build_scene(solved, "high")
                self.assertGreater(len(scene["parts"]), 20)
                self.assertGreater(scene["triangles"], 1000)
                checks = verify(solved, scene)
                failures = [row["id"] for row in checks
                            if row.get("verdict") == "fail"]
                self.assertEqual(failures, [])
                self.assertTrue(scene["tree"].get("Case"))
                self.assertTrue(scene["tree"].get("Dial"))
                self.assertTrue(scene["tree"].get("Hands"))

    def test_speedmaster_lugs_are_authored_loft_solids(self):
        """The Moonwatch's lugs and spring bars are canonical B-rep features.

        The mesh kernel only has swept presentation lugs, so the Speedmaster
        authors four lofted lug solids from the published 42/47.5/20 mm
        envelope.  That authored set must replace -- not duplicate -- the mesh
        lugs, and it must stay inside the published lug-to-lug span.
        """
        spec = build_starter("omega-speedmaster-31030425001001")
        features = spec.get("custom.features") or {}
        lug = features.get("lug") or {}
        self.assertEqual(lug.get("kind"), "loft")
        self.assertGreaterEqual(len(lug["parameters"]["sections"]), 4)
        self.assertEqual(sum(key.startswith("spring_bar") for key in features), 2)

        solved, _ = solve(spec)
        scene = build_scene(solved, "low")
        names = [part.name for part in scene["parts"]]
        lugs = [part for part in scene["parts"]
                if part.name == "lug" or part.name.startswith("lug_")]
        self.assertEqual(len(lugs), 4)
        self.assertEqual(len({part.name for part in lugs}), 4)
        self.assertNotIn("lug_root", names,
                         "authored lugs must replace the mesh lugs")
        self.assertEqual(
            sum(name.startswith("spring_bar") for name in names), 2)
        half = float(solved.get("case.lug_to_lug_mm")) / 2 + 0.01
        for part in lugs:
            box = part.bounds()
            self.assertLessEqual(abs(box["min"][1]), half, part.name)
            self.assertLessEqual(abs(box["max"][1]), half, part.name)

    def test_flagship_is_the_documented_opera_vantara_study(self):
        spec = build_starter(DEFAULT_STARTER)
        self.assertEqual(spec.get("meta.name"), "Opera Vantara Green Camo")
        self.assertEqual(spec.get("case.diameter_mm"), 49.0)
        self.assertEqual(spec.get("dial.color"), "green")
        self.assertEqual(spec.get("movement.winding"), "manual")
        self.assertEqual(spec.get("movement.power_reserve_h"), 50.0)
        self.assertEqual(spec.get("strap.material"), "leather")
        comps = spec.get("movement.complications") or {}
        self.assertIn("triple-axis-tourbillon", comps)
        self.assertIn("music-box", comps)
        notes = str(spec.get("meta.notes") or "")
        self.assertIn("Calibre", notes)
        self.assertIn("not published", notes)
        self.assertEqual(
            spec.provenance.get("case.diameter_mm", {}).get("tag"), "sourced")
        self.assertEqual(
            spec.provenance.get("case.thickness_mm", {}).get("tag"), "inferred")
        # The JCFM0F/JCFM04 conflict must not be silently resolved canonically.
        self.assertEqual(spec.get("movement.calibre_id"), "")
        self.assertEqual(spec.get("movement.base_calibre"), "")

    def test_legacy_starters_remain_restore_aliases(self):
        spec = build_starter("geometric-luxury")
        self.assertEqual(spec.get("case.profile"), "faceted")
        self.assertEqual(spec.get("case.facet_count"), 8)
        self.assertEqual(spec.get("strap.material"), "steel bracelet")
        legacy_ids = {row["id"] for row in starter_catalog()}
        self.assertNotIn("geometric-luxury", legacy_ids)

    def test_unknown_starter_is_loud(self):
        with self.assertRaises(KeyError):
            build_starter("no-such-watch")


class DesignLibraryApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "designs.sqlite3"))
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

    def request(self, path, body=None, session="library-test"):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": session},
            method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_starters_endpoint_lists_real_specs(self):
        status, payload = self.request("/api/starters")
        self.assertEqual(status, 200)
        self.assertEqual(payload["default"], DEFAULT_STARTER)
        self.assertEqual([row["id"] for row in payload["starters"]],
                         list(BUILDERS))
        flagship = payload["starters"][0]
        self.assertEqual(flagship["id"], DEFAULT_STARTER)
        self.assertEqual(flagship["summary"]["diameter_mm"], 49.0)
        self.assertEqual(flagship["summary"]["strap"], "leather")
        self.assertEqual(flagship["summary"]["dial_finish"], "sunburst")
        self.assertIn("triple-axis-tourbillon",
                      flagship["summary"]["complications"])
        self.assertEqual([row["id"] for row in payload["benchmarks"]],
                         ["original-w16-automaton",
                          "original-celestial-orrery",
                          "bugatti-chiron-tourbillon"])
        chiron = payload["benchmarks"][-1]
        self.assertEqual(chiron["brand"], "Bugatti")
        self.assertFalse(chiron["default"])
        self.assertEqual(chiron["summary"]["diameter_mm"], 55.0)
        self.assertIn("w16-automaton", chiron["summary"]["complications"])

    def test_reset_accepts_a_starter_id(self):
        status, payload = self.request("/api/reset", {"starter": "geometric-luxury"},
                                       session="reset-starter")
        self.assertEqual(status, 200)
        data = payload["spec"]["data"]
        self.assertEqual(data["meta"]["name"], "Meridian Geometric")
        self.assertEqual(data["case"]["bezel"], "coin-edge")
        self.assertEqual(data["strap"]["material"], "steel bracelet")
        self.assertGreater(payload["scene"]["parts"], 20)

    def test_reset_rejects_an_unknown_starter(self):
        status, payload = self.request("/api/reset", {"starter": "nope"},
                                       session="reset-bad")
        self.assertEqual(status, 400)
        self.assertIn("unknown starter", payload.get("error", ""))

    def test_design_library_create_duplicate_rename_open_delete(self):
        created = self.request("/api/designs", {
            "starter": "professional-diver", "name": "Reef Test",
        }, session="library-owner")
        self.assertEqual(created[0], 200, created[1])
        created_payload = created[1]
        session_id = created_payload["session_id"]
        self.assertEqual(created_payload["design"]["name"], "Reef Test")
        self.assertEqual(created_payload["design"]["summary"]["strap"], "rubber")
        self.assertEqual(created_payload["state"]["spec"]["data"]["case"]["bezel"],
                         "dive")

        listed = self.request("/api/designs", session="library-owner")
        self.assertEqual(listed[0], 200)
        ids = {row["session_id"] for row in listed[1]["designs"]}
        self.assertIn(session_id, ids)

        duplicated = self.request("/api/designs/duplicate", {
            "session_id": session_id, "name": "Reef Copy",
        }, session="library-owner")
        self.assertEqual(duplicated[0], 200, duplicated[1])
        copy_id = duplicated[1]["session_id"]
        self.assertNotEqual(copy_id, session_id)
        self.assertEqual(duplicated[1]["design"]["name"], "Reef Copy")
        self.assertEqual(
            duplicated[1]["state"]["spec"]["data"]["case"]["diameter_mm"], 42.0)

        renamed = self.request("/api/designs/rename", {
            "session_id": copy_id, "name": "Reef Renamed",
        }, session="library-owner")
        self.assertEqual(renamed[0], 200, renamed[1])
        self.assertEqual(renamed[1]["design"]["name"], "Reef Renamed")

        opened = self.request("/api/designs/open", {"session_id": copy_id},
                              session="library-owner")
        self.assertEqual(opened[0], 200, opened[1])
        self.assertEqual(opened[1]["session_id"], copy_id)
        self.assertEqual(opened[1]["state"]["spec"]["data"]["meta"]["name"],
                         "Reef Renamed")

        deleted = self.request("/api/designs/delete", {"session_id": copy_id},
                               session="library-owner")
        self.assertEqual(deleted[0], 200, deleted[1])
        self.assertTrue(deleted[1]["deleted"])
        remaining = {row["session_id"] for row in deleted[1]["designs"]}
        self.assertNotIn(copy_id, remaining)

    def test_default_design_cannot_be_deleted(self):
        status, payload = self.request("/api/designs/delete",
                                       {"session_id": "default"})
        self.assertEqual(status, 400)
        self.assertIn("default", payload.get("error", ""))

    def test_open_unknown_design_is_a_404(self):
        status, payload = self.request("/api/designs/open",
                                       {"session_id": "does-not-exist"})
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
