"""Contracts for the analytic B-rep primitives added for authored likeness.

The mesh kernel can only sweep constant cross-sections, so a tapered lug or a
case band with a changing outline has to be authored through the CadQuery/OCP
feature graph.  These tests pin the two capabilities the starters now rely on:
``loft`` between equal-vertex-count sections and per-edge variable
fillet/chamfer.  They exercise the real kernel, so they are skipped cleanly on
machines without CadQuery.
"""

from __future__ import annotations

import unittest

from watchcad import brep


def _circle_section(radius: float, z: float) -> dict:
    return {"z_mm": z, "radius_mm": radius}


def _square_section(size: float, z: float) -> dict:
    half = size / 2.0
    return {"z_mm": z,
            "points": [[-half, -half], [half, -half], [half, half],
                       [-half, half]]}


@unittest.skipUnless(brep.available(), "CadQuery is not installed")
class LoftPrimitiveTests(unittest.TestCase):
    def test_round_loft_is_a_closed_tapered_solid(self):
        built = brep.build_features([brep.Feature("band", "loft", {
            "sections": [_circle_section(4.0, 0.0),
                         _circle_section(3.25, 1.5),
                         _circle_section(2.5, 3.0)],
        })])
        solid = built["shapes"]["band"].val()
        self.assertTrue(solid.isValid())
        box = solid.BoundingBox()
        self.assertAlmostEqual(box.xmin, -4.0, places=3)
        self.assertAlmostEqual(box.xmax, 4.0, places=3)
        self.assertAlmostEqual(box.zmax, 3.0, places=3)
        # A 4 mm -> 2.5 mm frustum of height 3 mm is roughly 104 mm^3.
        self.assertGreater(solid.Volume(), 90.0)
        self.assertLess(solid.Volume(), 130.0)

    def test_polygon_loft_keeps_the_square_outline(self):
        built = brep.build_features([brep.Feature("cushion", "loft", {
            "sections": [_square_section(10.0, 0.0),
                         _square_section(6.0, 2.0)],
            "ruled": True,
        })])
        solid = built["shapes"]["cushion"].val()
        self.assertTrue(solid.isValid())
        box = solid.BoundingBox()
        self.assertAlmostEqual(box.xmin, -5.0, places=3)
        self.assertAlmostEqual(box.xmax, 5.0, places=3)
        self.assertAlmostEqual(box.zmax, 2.0, places=3)
        self.assertEqual(len(solid.Faces()), 6)

    def test_sections_must_match_and_increase(self):
        with self.assertRaises(brep.BRepError):
            brep.build_features([brep.Feature("bad", "loft", {
                "sections": [_circle_section(4.0, 0.0),
                             _square_section(6.0, 2.0)],
            })])
        with self.assertRaises(brep.BRepError):
            brep.build_features([brep.Feature("bad", "loft", {
                "sections": [_circle_section(4.0, 2.0),
                             _circle_section(3.0, 1.0)],
            })])


@unittest.skipUnless(brep.available(), "CadQuery is not installed")
class VariableModifierTests(unittest.TestCase):
    RADII = (1.0, 1.3, 1.6, 1.9, 1.2, 1.5, 1.8, 1.1, 1.4, 1.7, 2.0, 1.25)

    def test_fillet_accepts_a_per_edge_radius_list(self):
        built = brep.build_features([
            brep.Feature("base", "box", {"size_mm": [10.0, 10.0, 10.0]}),
            brep.Feature("soft", "fillet", {"edges": "all",
                                            "radii_mm": list(self.RADII)},
                         inputs=["base"]),
        ])
        solid = built["shapes"]["soft"].val()
        self.assertTrue(solid.isValid())
        self.assertGreater(solid.Volume(), 900.0)
        self.assertLess(solid.Volume(), 1000.0)
        self.assertGreater(len(solid.Faces()), 6)

    def test_chamfer_accepts_per_edge_lengths(self):
        built = brep.build_features([
            brep.Feature("base", "box", {"size_mm": [10.0, 10.0, 10.0]}),
            brep.Feature("cut", "chamfer", {"edges": "all",
                                            "lengths_mm": [0.5] * 12},
                         inputs=["base"]),
        ])
        solid = built["shapes"]["cut"].val()
        self.assertTrue(solid.isValid())
        self.assertLess(solid.Volume(), 1000.0)
        self.assertGreater(solid.Volume(), 900.0)
        self.assertGreater(len(solid.Faces()), 6)

    def test_a_wrong_radius_count_is_a_typed_error(self):
        with self.assertRaises(brep.BRepError):
            brep.build_features([
                brep.Feature("base", "box", {"size_mm": [10.0, 10.0, 10.0]}),
                brep.Feature("soft", "fillet", {"edges": "all",
                                                "radii_mm": [1.0, 2.0]},
                             inputs=["base"]),
            ])


if __name__ == "__main__":  # pragma: no cover - manual invocation
    unittest.main()
