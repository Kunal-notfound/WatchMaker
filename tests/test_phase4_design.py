"""Phase 4 tests: faceted case geometry and steel bracelet end links."""

import unittest

from watchcad import parts, schema, starters
from watchcad.solver import solve


def find_part(scene, name):
    return next((part for part in scene["parts"] if part.name == name), None)


def solved_scene(spec, quality="medium"):
    solved, _ = solve(spec)
    return parts.build_scene(solved, quality)


class Phase4GeometryTests(unittest.TestCase):
    def test_case_profile_and_facet_count_are_canonical_fields(self):
        self.assertEqual(schema.FIELDS["case.profile"]["kind"], "enum")
        self.assertEqual(schema.FIELDS["case.profile"]["default"], "round")
        self.assertIn("faceted", schema.FIELDS["case.profile"]["choices"])
        self.assertEqual(schema.FIELDS["case.facet_count"]["kind"], "int")
        self.assertEqual(schema.FIELDS["case.facet_count"]["default"], 8)
        self.assertEqual(schema.FIELDS["case.facet_count"]["min"], 6)
        self.assertEqual(schema.FIELDS["case.facet_count"]["max"], 16)

        spec = starters.build_starter("geometric-luxury")
        self.assertEqual(spec.get("case.profile"), "faceted")
        self.assertEqual(spec.get("case.facet_count"), 8)

        # An older saved document gains the additive fields from defaults.
        migrated = schema.migrate_spec_dict({
            "schema_version": 3,
            "data": {"case": {"diameter_mm": 41.0}},
        })
        self.assertEqual(migrated["schema_version"], 4)
        self.assertEqual(migrated["data"]["case"]["profile"], "round")
        self.assertEqual(migrated["data"]["case"]["facet_count"], 8)
        self.assertEqual(migrated["history"][-1]["event"], "schema_migration")

    def test_faceted_profile_changes_the_real_case_and_bezel_mesh(self):
        faceted_spec = starters.build_starter("geometric-luxury")
        round_spec = faceted_spec.copy()
        round_spec.set("case.profile", "round")
        different_facets = faceted_spec.copy()
        different_facets.set("case.facet_count", 12)

        faceted = solved_scene(faceted_spec)
        round_case = solved_scene(round_spec)
        changed_count = solved_scene(different_facets)

        # The mid-case profile has nine points; revolve emits one vertex per
        # point per radial segment.  Eight facets therefore give 72 vertices,
        # twelve give 108, and the round preset keeps its dense revolution.
        self.assertEqual(len(find_part(faceted, "case_mid").verts), 72)
        self.assertEqual(len(find_part(changed_count, "case_mid").verts), 108)
        self.assertGreater(len(find_part(round_case, "case_mid").verts), 500)
        self.assertEqual(len(find_part(faceted, "bezel").verts), 56)
        self.assertGreater(len(find_part(round_case, "bezel").verts), 400)

        faceted_mid = find_part(faceted, "case_mid")
        round_mid = find_part(round_case, "case_mid")
        # The profile at angle zero is identical; the next radial station is
        # 45 degrees apart on the faceted case and five degrees apart on the
        # dense round preset.  This proves the angular tessellation changed.
        self.assertNotEqual(
            round(faceted_mid.verts[9][1], 3),
            round(round_mid.verts[9][1], 3),
        )

    def test_steel_bracelet_has_two_real_end_link_meshes(self):
        spec = starters.build_starter("integrated-luxury")
        scene = solved_scene(spec)
        end_links = [part for part in scene["parts"] if part.name == "end_link"]
        self.assertEqual(len(end_links), 2)
        for part in end_links:
            self.assertEqual(part.role, "strap")
            self.assertEqual(part.material, "steel")
            self.assertGreater(len(part.verts), 16)
            self.assertGreater(part.volume(), 0.0)
        self.assertGreater(end_links[0].bounds()["min"][1], 8.0)
        self.assertLess(end_links[1].bounds()["max"][1], -8.0)

        leather = spec.copy()
        leather.set("strap.material", "leather")
        leather_scene = solved_scene(leather)
        self.assertFalse([part for part in leather_scene["parts"]
                          if part.name == "end_link"])

    def test_starter_catalogue_reports_the_real_profile(self):
        catalogue = starters.starter_catalog()
        by_id = {row["id"]: row for row in catalogue}
        self.assertEqual(list(by_id), list(starters.BUILDERS))
        for row in catalogue:
            self.assertTrue(row["source_ids"])
            self.assertTrue(row["limitations"])
            self.assertIn(row["summary"]["profile"], ("round", "faceted"))
            self.assertGreaterEqual(row["summary"]["diameter_mm"], 40)
        vantara = by_id[starters.DEFAULT_STARTER]
        self.assertEqual(vantara["summary"]["diameter_mm"], 49.0)
        self.assertEqual(vantara["summary"]["dial_color"], "green")
        self.assertIn("triple-axis-tourbillon",
                      vantara["summary"]["complications"])
        self.assertEqual(by_id["ap-royal-oak-15500"]["summary"]["facet_count"], 8)


if __name__ == "__main__":
    unittest.main()
