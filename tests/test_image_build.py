"""Image-to-build pipeline tests (deterministic raster, no network)."""

from __future__ import annotations

import base64
import io
import unittest

from watchcad import image_build
from watchcad.parts import build_scene
from watchcad.schema import Spec
from watchcad.solver import solve
from watchcad.verify import verify


def synthetic_watch() -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (360, 420), (244, 244, 244))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((150, 20, 210, 400), radius=18, fill=(40, 32, 28))
    draw.rounded_rectangle((60, 90, 300, 330), radius=55, fill=(176, 180, 186))
    draw.rounded_rectangle((78, 108, 282, 312), radius=48, fill=(210, 214, 218))
    draw.ellipse((92, 122, 268, 298), fill=(12, 22, 20))
    draw.rectangle((165, 175, 195, 215), fill=(210, 175, 60))
    draw.ellipse((120, 180, 150, 215), fill=(205, 160, 50))
    draw.ellipse((210, 180, 240, 215), fill=(215, 140, 45))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class ImageBuildTests(unittest.TestCase):
    def test_measures_outline_palette_and_relief_parts(self):
        blob = synthetic_watch()
        package = image_build.analyse_source(blob)
        self.assertEqual(package["method"], "deterministic-image-build")
        self.assertIn(package["outline"]["shape"],
                      ("round", "cushion", "octagon", "tonneau",
                       "landscape", "portrait"))
        self.assertGreaterEqual(len(package["outline"]["points"]), 48)
        self.assertTrue(package["parts"])
        for part in package["parts"]:
            self.assertEqual(part["provenance_tag"], "visual_only")
            self.assertEqual(part["role"], "custom")
            self.assertIn("not a logo", part["note"])
        self.assertTrue(package["requires_review"])
        self.assertIn("single view", " ".join(package["limitations"]).lower())

    def test_spec_solves_builds_and_verifies(self):
        spec = image_build.spec_from_image(synthetic_watch(), "Image Study")
        self.assertIsInstance(spec, Spec)
        self.assertEqual(spec.get("case.diameter_mm"), 40.0)
        self.assertTrue(spec.get("custom.parts"))
        errors = [row for row in spec.validate() if row.get("level") == "error"]
        self.assertEqual(errors, [])
        solved, _ = solve(spec)
        scene = build_scene(solved, "high")
        self.assertGreater(len(scene["parts"]), 20)
        failures = [row["id"] for row in verify(solved, scene)
                    if row.get("verdict") == "fail"]
        self.assertEqual(failures, [])

    def test_data_url_source_matches_bytes(self):
        blob = synthetic_watch()
        data_url = "data:image/png;base64," + base64.b64encode(blob).decode("ascii")
        loaded, label = image_build.load_source(data_url)
        self.assertEqual(loaded, blob)
        self.assertEqual(label, "data-url")
        package = image_build.analyse_source(data_url)
        self.assertGreaterEqual(len(package["outline"]["points"]), 48)

    def test_non_image_source_is_rejected_cleanly(self):
        with self.assertRaises(image_build.ImageBuildError):
            image_build.load_source("not an image and not a path")


if __name__ == "__main__":
    unittest.main()
