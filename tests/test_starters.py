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
    def test_catalogue_has_three_original_starters(self):
        catalog = starter_catalog()
        self.assertEqual([row["id"] for row in catalog], list(BUILDERS))
        self.assertEqual(len(catalog), 3)
        defaults = [row for row in catalog if row["default"]]
        self.assertEqual(len(defaults), 1)
        self.assertEqual(defaults[0]["id"], DEFAULT_STARTER)
        for row in catalog:
            self.assertTrue(row["name"])
            self.assertTrue(row["tagline"])
            self.assertTrue(row["description"])
            self.assertTrue(row["prompt"])
            self.assertIn("diameter_mm", row["summary"])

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

    def test_flagship_is_the_integrated_luxury_watch(self):
        spec = build_starter(DEFAULT_STARTER)
        self.assertEqual(spec.get("strap.material"), "steel bracelet")
        self.assertEqual(spec.get("dial.finish"), "guilloche")
        self.assertEqual(spec.get("dial.index_style"), "applied batons")
        self.assertEqual(spec.get("dial.date_window"), True)
        self.assertEqual(spec.get("case.caseback"), "screw-down exhibition")
        self.assertEqual(spec.get("movement.winding"), "automatic")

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
        self.assertEqual(flagship["summary"]["strap"], "steel bracelet")
        self.assertEqual(flagship["summary"]["dial_finish"], "guilloche")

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
