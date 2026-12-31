"""Deterministic reference-appearance extraction and fenced proposals."""

from __future__ import annotations

import base64
import io
import math
import unittest

from watchcad import appearance

try:
    from PIL import Image, ImageDraw  # noqa: F401
    HAVE_PILLOW = True
except Exception:  # pragma: no cover
    HAVE_PILLOW = False


def watch_raster(*, case=(205, 150, 125), dial=(24, 68, 42),
                 strap=(30, 90, 55), strap_on=True, size=(400, 540)):
    """A synthetic reference with a separable background.

    It is deliberately not a real watch: the test only asserts the deterministic
    features the pipeline claims to measure (silhouette, palette, family).
    """
    width, height = size
    image = Image.new("RGB", (width, height), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    centre = height // 2
    if strap_on:
        draw.rectangle([width // 2 - 50, 0, width // 2 + 50, height], fill=strap)
    draw.ellipse([60, centre - 140, 340, centre + 140], fill=case)
    draw.ellipse([88, centre - 112, 312, centre + 112], fill=dial)
    for index in range(12):
        angle = math.radians(index * 30)
        x = 200 + 90 * math.sin(angle)
        y = centre - 90 * math.cos(angle)
        draw.rectangle([x - 2, y - 8, x + 2, y + 8], fill=(220, 220, 210))
    draw.ellipse([170, centre - 30, 230, centre + 30], fill=(180, 150, 80))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@unittest.skipUnless(HAVE_PILLOW, "Pillow is an optional vision extra")
@unittest.skipUnless(appearance.vision_available(), "vision extras unavailable")
class AppearanceAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reference = watch_raster()
        cls.analysis = appearance.analyse_raster(cls.reference)

    def test_subject_is_separated_and_measured(self):
        subject = self.analysis["subject"]
        self.assertTrue(subject["background_separated"])
        self.assertEqual(subject["shape"], "round")
        self.assertAlmostEqual(subject["aspect"], 0.89, places=1)
        self.assertGreater(subject["coverage"], 0.1)
        self.assertLess(subject["coverage"], 0.9)
        self.assertLessEqual(self.analysis["confidence"],
                             appearance.MAX_SINGLE_VIEW_CONFIDENCE)

    def test_palette_families_are_extracted(self):
        self.assertEqual(self.analysis["case"]["family"], "rose")
        self.assertEqual(self.analysis["case"]["material"], "18k rose gold")
        self.assertEqual(self.analysis["dial"]["name"], "green")
        self.assertEqual(self.analysis["strap"]["kind"], "leather")
        self.assertTrue(self.analysis["strap"]["present"])
        for entry in self.analysis["palette"]:
            self.assertRegex(entry["hex"], r"^#[0-9a-f]{6}$")
            self.assertGreaterEqual(entry["ratio"], 0.0)
            self.assertLessEqual(entry["ratio"], 1.0)

    def test_green_gem_case_never_claims_a_bare_alloy(self):
        green = appearance.analyse_raster(watch_raster(case=(30, 90, 55)))
        self.assertEqual(green["case"]["family"], "colored")
        self.assertEqual(green["case"]["material"], "unspecified")

    def test_no_strap_reference_reports_no_strap(self):
        bare = appearance.analyse_raster(
            watch_raster(strap_on=False, size=(400, 400)))
        self.assertFalse(bare["strap"]["present"])
        self.assertEqual(bare["strap"]["kind"], "none")

    def test_data_url_round_trip(self):
        data_url = ("data:image/png;base64,"
                    + base64.b64encode(self.reference).decode("ascii"))
        again = appearance.analyse_data_url(data_url)
        self.assertEqual(again["subject"]["bbox_px"],
                         self.analysis["subject"]["bbox_px"])

    def test_bad_raster_is_a_typed_error(self):
        with self.assertRaises(appearance.AppearanceError):
            appearance.analyse_raster(b"not an image")
        with self.assertRaises(appearance.AppearanceError):
            appearance.analyse_data_url("https://example.invalid/watch.png")


@unittest.skipUnless(HAVE_PILLOW, "Pillow is an optional vision extra")
@unittest.skipUnless(appearance.vision_available(), "vision extras unavailable")
class AppearanceProposalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analysis = appearance.analyse_raster(watch_raster())
        cls.proposal = appearance.propose_appearance(cls.analysis)

    def test_every_patch_is_allow_listed_and_review_fenced(self):
        self.assertTrue(self.proposal["requires_human_review"])
        self.assertFalse(self.proposal["can_mutate_spec"])
        self.assertGreaterEqual(len(self.proposal["patches"]), 3)
        for patch in self.proposal["patches"]:
            self.assertIn(patch["path"], appearance.APPEARANCE_PATHS)
            self.assertTrue(patch["requires_review"])
            self.assertFalse(patch["can_mutate_spec"])
            self.assertLessEqual(patch["confidence"],
                                 appearance.MAX_SINGLE_VIEW_CONFIDENCE)
            self.assertNotIn("diameter", patch["path"])
            self.assertNotIn("thickness", patch["path"])

    def test_selection_only_returns_accepted_ops(self):
        patches = self.proposal["patches"]
        chosen = [patches[0]["id"], patches[1]["id"]]
        ops = appearance.select_ops(self.proposal, chosen)
        self.assertEqual([op["path"] for op in ops],
                         [patches[0]["path"], patches[1]["path"]])
        self.assertEqual(appearance.select_ops(self.proposal, []), [])
        forged = {"patches": [{"id": "x", "path": "case.diameter_mm",
                               "value": 99}]}
        with self.assertRaises(appearance.AppearanceError):
            appearance.select_ops(forged, ["x"])

    def test_vision_pass_reports_a_missing_provider(self):
        from watchcad.llm import LLMConfig
        result = appearance.propose_with_llm(
            watch_raster(), self.analysis, config=LLMConfig(url=""))
        self.assertFalse(result["available"])
        self.assertTrue(result["error"])
        self.assertEqual(result["patches"], [])


@unittest.skipUnless(HAVE_PILLOW, "Pillow is an optional vision extra")
@unittest.skipUnless(appearance.vision_available(), "vision extras unavailable")
class AppearanceComparisonTests(unittest.TestCase):
    def test_identical_render_scores_one(self):
        raster = watch_raster()
        report = appearance.compare_rasters(raster, raster)
        self.assertAlmostEqual(report["score"], 1.0, places=3)
        self.assertAlmostEqual(report["metrics"]["silhouette_iou"], 1.0, places=3)

    def test_different_palette_scores_lower(self):
        reference = watch_raster()
        other = watch_raster(case=(210, 210, 215), dial=(20, 20, 24),
                             strap=(20, 20, 24))
        report = appearance.compare_rasters(reference, other)
        self.assertLess(report["score"], 0.95)
        self.assertGreater(report["score"], 0.0)
        self.assertGreater(report["metrics"]["dial_delta"], 0.0)


if __name__ == "__main__":
    unittest.main()
