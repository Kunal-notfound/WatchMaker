"""Mechanical Intelligence Layer: adapters, evidence limits and evaluation."""

from __future__ import annotations

import json
import math
import unittest

from watchcad import calibration, ml


def circle_feature() -> dict:
    return {
        "id": "feat_001",
        "type": "circle",
        "centre_px": [10.0, 10.0],
        "radius_px": 5.0,
        "bounds_px": [5, 5, 15, 15],
        "area_px": 80.0,
        "fit_rms_px": 0.4,
    }


class MechanicalIntelligenceTests(unittest.TestCase):
    def test_registry_catalog_and_replacement(self):
        self.assertEqual(len(ml.TASKS), 8)
        self.assertEqual(ml.TASKS[0], "detection")
        catalog = ml.adapter_catalog()
        self.assertEqual({row["task"] for row in catalog}, set(ml.TASKS))
        self.assertTrue(all(row["description"] for row in catalog))
        self.assertTrue(all(row["capabilities"]["learned"] is False
                            for row in catalog))
        self.assertEqual(ml.get_adapter("detection").name,
                         "deterministic_detection")
        self.assertEqual(len(ml.adapter_catalog("video")), 1)

        class Replacement(ml.Adapter):
            name = "test_replacement"
            task = "detection"
            description = "test replacement"

            def available(self):
                return True

            def run(self, payload):
                return ml.normalise_result(
                    "detection", {"findings": []}, adapter=self.name)

        adapter = ml.register_adapter(Replacement())
        try:
            self.assertIs(ml.get_adapter("detection", "test_replacement"), adapter)
            self.assertTrue(any(row["name"] == "test_replacement" and row["available"]
                                for row in ml.adapter_catalog("detection")))
            self.assertEqual(adapter.run({})["adapter"], "test_replacement")
        finally:
            ml.base._ADAPTERS["detection"].pop("test_replacement", None)
        with self.assertRaises(ml.IntelligenceError):
            ml.get_adapter("not_a_task")
        with self.assertRaises(ml.IntelligenceError):
            ml.Adapter().run({})

    def test_normalise_result_caps_and_rejects_exact_claims(self):
        result = ml.normalise_result(
            "detection", {
                "findings": [{"id": "b", "label": "arc"}, {"id": "a", "label": "line"}],
                "confidence": 5.0,
                "accuracy_status": "observed",
                "limitations": ["no exact model identification is claimed"],
            },
            adapter="test",
        )
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["confidence"], ml.MAX_CONFIDENCE)
        self.assertEqual([item["id"] for item in result["findings"]], ["a", "b"])
        self.assertEqual(result["evidence"], [])
        self.assertEqual(result["review"]["status"], "needs_review")
        self.assertFalse(result["can_mutate_spec"])
        self.assertFalse(result["identification_claim"])
        json.dumps(result, allow_nan=False)
        with self.assertRaisesRegex(ml.IntelligenceError, "exact identification"):
            ml.normalise_result(
                "detection", {"findings": [{"label": "definitely the exact model"}]},
                adapter="test")
        with self.assertRaises(ml.IntelligenceError):
            ml.normalise_result("detection", {"confidence": float("nan")},
                                adapter="test")

    def test_detection_with_and_without_scale(self):
        adapter = ml.DeterministicDetectionAdapter()
        unknown = adapter.run({"features": [circle_feature()],
                               "reference_ids": ["ref_1"]})
        finding = unknown["findings"][0]
        self.assertEqual(finding["dimensions"]["status"], "unknown")
        self.assertIsNone(finding["dimensions"]["diameter_mm"])
        self.assertLessEqual(unknown["confidence"], 0.6)
        self.assertEqual(unknown["accuracy_status"], "unknown")
        self.assertEqual(unknown["evidence"], ["ref_1"])
        self.assertFalse(finding["identification_claim"])

        scale = calibration.calibrate_scale(
            10.0, 100.0, projection="orthographic")
        calibrated = adapter.run({"features": [circle_feature()],
                                  "scale_mm_per_px": scale.scale_mm_per_px})
        dimensions = calibrated["findings"][0]["dimensions"]
        self.assertEqual(dimensions["status"], "estimated")
        self.assertAlmostEqual(dimensions["diameter_mm"], 1.0, places=4)
        self.assertEqual(calibrated["accuracy_status"], "estimated")

    def test_segmentation_instances_have_no_semantic_identity(self):
        feature = circle_feature()
        feature["type"] = "ellipse"
        feature["major_radius_px"] = 7.0
        feature["minor_radius_px"] = 4.0
        feature["rotation_deg"] = 15.0
        result = ml.DeterministicSegmentationAdapter().run(
            {"features": [feature]})
        instance = result["instances"][0]
        self.assertEqual(instance["label"], "component_candidate")
        self.assertIsNone(instance["semantic_identity"])
        self.assertEqual(instance["bounds_px"], [5.0, 5.0, 15.0, 15.0])
        self.assertEqual(instance["mask"]["kind"], "ellipse")
        self.assertFalse(instance["mask"]["pixel_mask_present"])
        self.assertLessEqual(result["confidence"], ml.MAX_CONFIDENCE)
        json.dumps(result, allow_nan=False)

    def test_multiview_insufficient_views_are_not_fabricated(self):
        adapter = ml.SimilarityAlignmentAdapter()
        insufficient = adapter.run({"views": [{"id": "only_one",
                                               "anchors": [{"id": "a", "point_px": [0, 0]}]}]})
        self.assertTrue(insufficient["available"])
        self.assertTrue(insufficient["insufficient_views"])
        self.assertIsNone(insufficient["alignment"])
        self.assertIsNone(insufficient["residual_px"])
        self.assertEqual(insufficient["accuracy_status"], "unknown")

        def view(name, dx):
            return {
                "id": name,
                "projection": "orthographic",
                "anchors": [
                    {"id": "a", "point_px": [dx, 1.0]},
                    {"id": "b", "point_px": [dx + 10.0, 1.0]},
                    {"id": "c", "point_px": [dx, 11.0]},
                ],
            }

        aligned = adapter.run({"views": [view("v1", 0.0), view("v2", 2.0)]})
        self.assertFalse(aligned["insufficient_views"])
        self.assertEqual(aligned["alignment"]["kind"], "re_alignment")
        self.assertGreaterEqual(aligned["alignment"]["resolved_count"], 2)
        self.assertIsNotNone(aligned["residual_px"])
        self.assertLessEqual(aligned["confidence"], ml.MAX_CONFIDENCE)
        self.assertEqual(aligned["accuracy_status"], "inferred")

    def test_depth_fails_honestly_without_orthographic_scale(self):
        adapter = ml.CalibratedDepthAdapter()
        missing = adapter.run({"features": [circle_feature()],
                               "view_projection": "orthographic"})
        self.assertEqual(missing["depth_bands"], [])
        self.assertFalse(missing["depth_inferred"])
        self.assertEqual(missing["accuracy_status"], "unknown")
        self.assertTrue(any("not learn depth" in text
                            for text in missing["limitations"]))

        perspective = adapter.run({"features": [circle_feature()],
                                   "scale_mm_per_px": 0.1,
                                   "view_projection": "perspective"})
        self.assertEqual(perspective["accuracy_status"], "unknown")
        self.assertEqual(perspective["depth_bands"], [])

        valid = adapter.run({"features": [circle_feature()],
                             "scale_mm_per_px": 0.1,
                             "view_projection": "orthographic"})
        self.assertTrue(valid["depth_inferred"])
        self.assertTrue(valid["depth_bands"])
        self.assertEqual(valid["accuracy_status"], "inferred")
        self.assertTrue(any("not learn depth" in text
                            for text in valid["limitations"]))

    def test_estimation_uses_calibration_scale(self):
        ellipse = {
            "id": "feat_002", "type": "ellipse", "centre_px": [20.0, 30.0],
            "major_radius_px": 8.0, "minor_radius_px": 6.0,
            "bounds_px": [12, 22, 28, 38],
        }
        payload = {"features": [circle_feature(), ellipse],
                   "scale_mm_per_px": 0.1, "targets": ["diameter"]}
        result = ml.GeometricEstimationAdapter().run(payload)
        self.assertEqual(len(result["estimates"]), 2)
        self.assertEqual(result["accuracy_status"], "estimated")
        circle = next(item for item in result["estimates"]
                      if item["feature_id"] == "feat_001")
        self.assertAlmostEqual(circle["diameter_mm"], 1.0, places=4)
        self.assertEqual(circle["centre_mm"], [1.0, 1.0])
        other = next(item for item in result["estimates"]
                     if item["feature_id"] == "feat_002")
        self.assertAlmostEqual(other["major_axis_mm"], 1.6, places=4)
        unknown = ml.GeometricEstimationAdapter().run(
            {"features": [circle_feature()]})
        self.assertEqual(unknown["accuracy_status"], "unknown")
        self.assertIsNone(unknown["estimates"][0]["diameter_mm"])

    def test_periodic_motion_and_nonfinite_rejection(self):
        samples = [{"t": round(index / 10.0, 4),
                    "angle_deg": (index / 10.0 * 90.0) % 360.0,
                    "component": "seconds"} for index in range(41)]
        result = ml.PeriodicMotionAdapter().run({"samples": samples})
        motion = result["motion"][0]
        self.assertEqual(motion["component"], "seconds")
        self.assertEqual(result["accuracy_status"], "observed")
        self.assertAlmostEqual(motion["period_seconds"], 4.0, places=2)
        self.assertAlmostEqual(motion["rpm"], 15.0, places=2)
        self.assertEqual(motion["accuracy_status"], "observed")
        empty = ml.PeriodicMotionAdapter().run({})
        self.assertEqual(empty["accuracy_status"], "unknown")
        self.assertEqual(empty["motion"], [])
        with self.assertRaises(ml.IntelligenceError):
            ml.PeriodicMotionAdapter().run({"samples": [
                {"t": 0.0, "angle_deg": float("nan"), "component": "seconds"}]})

    def test_recognition_fails_closed_without_catalogue(self):
        adapter = ml.CatalogueRecognitionAdapter()
        if adapter.available():
            self.skipTest("watchcad.watch_research is installed")
        with self.assertRaisesRegex(ml.IntelligenceError,
                                    "model catalogue unavailable"):
            adapter.run({"query": "example", "dimensions": {"diameter_mm": 39.0}})

    def test_recognition_success_resolves_known_reference(self):
        adapter = ml.CatalogueRecognitionAdapter()
        self.assertTrue(adapter.available())
        result = adapter.run({
            "query": "5711/1A-014",
            "dimensions": {"diameter_mm": 40.0},
            "reference_ids": ["ref_patek"],
        })
        self.assertEqual(result["accuracy_status"], "inferred")
        self.assertGreaterEqual(result["candidate_count"], 1)
        self.assertEqual(result["evidence"], ["ref_patek"])
        top = result["candidates"][0]
        self.assertEqual(top["model_id"], "patek-nautilus-5711")
        self.assertEqual(top["reference"], "5711/1A-014")
        self.assertGreater(top["confidence"], 0.0)
        self.assertLessEqual(top["confidence"], 0.6)
        self.assertFalse(top["identification_claim"])
        self.assertFalse(result["can_mutate_spec"])
        self.assertEqual(result["queries"], ["5711/1A-014"])
        with self.assertRaisesRegex(ml.IntelligenceError, "images"):
            adapter.run({"query": "5711/1A-014", "images": 7})

    def test_dataset_hashes_and_splits_are_deterministic(self):
        records = [
            {"id": "e1", "task": "detection", "source": "evidence",
             "findings": [{"id": "a", "bbox_px": [0, 0, 8, 8]}]},
            {"id": "e2", "task": "detection", "source": "evidence",
             "findings": [{"id": "b", "bbox_px": [20, 20, 28, 28]}]},
            {"id": "r1", "task": "detection", "source": "reviewed_corrections",
             "findings": [{"id": "c", "bbox_px": [40, 40, 48, 48]}]},
            {"id": "s1", "kind": "spec", "spec": {"case_diameter_mm": 39.0},
             "assembly": {"parts": ["case"]}},
            {"id": "s2", "source": "synthetic_cad",
             "spec": {"lug_width_mm": 20.0}},
        ]
        first = ml.build_dataset(records)
        second = ml.build_dataset(records)
        self.assertEqual(
            [(item["id"], item["sha256"], item["split"]) for item in first["records"]],
            [(item["id"], item["sha256"], item["split"]) for item in second["records"]])
        self.assertEqual(first["count"], len(first["records"]))
        self.assertEqual(sum(first["counts"][key]
                             for key in ("train", "validation", "test")), first["count"])
        self.assertEqual(first["sources"]["reviewed_corrections"], 1)
        self.assertEqual(first["sources"]["synthetic_cad"], 2)
        self.assertEqual(first["synthetic_count"], 2)
        self.assertFalse(first["training_performed"])
        json.dumps(first, allow_nan=False)
        lines = ml.export_jsonl(first).splitlines()
        self.assertEqual(len(lines), first["count"])
        self.assertTrue(all(json.loads(line)["sha256"] for line in lines))
        reduced = ml.build_dataset(records, include_synthetic=False)
        self.assertEqual(reduced["synthetic_count"], 0)
        self.assertLess(reduced["count"], first["count"])
        with self.assertRaises(ml.IntelligenceError):
            ml.build_dataset(records, split=(0.5, 0.5, 0.2))

    def test_evaluation_metrics_and_malformed_input(self):
        records = [
            {"id": "r1", "task": "detection",
             "findings": [{"id": "t1", "bbox_px": [0, 0, 10, 10],
                           "diameter_mm": 10.0}]},
            {"id": "r2", "task": "detection",
             "findings": [{"id": "t2", "bbox_px": [20, 20, 30, 30]}]},
            {"id": "r3", "task": "detection",
             "findings": [{"id": "t3", "bbox_px": [40, 40, 50, 50]}]},
        ]
        dataset = ml.build_dataset(records)
        # Dataset records are hash-sorted, so look up ids by their truth id.
        def record_id_for(truth_id: str) -> str:
            return next(record["id"] for record in dataset["records"]
                        if record["data"]["findings"][0]["id"] == truth_id)

        predictions = [
            {"id": record_id_for("t1"), "findings": [
                {"id": "p1", "bbox_px": [1, 1, 11, 11],
                 "diameter_mm": 10.5, "confidence": 0.6}]},
            {"id": record_id_for("t2"), "findings": [
                {"id": "p2", "bbox_px": [100, 100, 110, 110], "confidence": 0.2}]},
            {"id": record_id_for("t3"), "findings": []},
        ]
        report = ml.evaluate_predictions(dataset, predictions, task="detection")
        self.assertEqual(report["count"], 3)
        self.assertEqual(report["tp"], 1)
        self.assertEqual(report["fp"], 1)
        self.assertEqual(report["fn"], 2)
        self.assertAlmostEqual(report["precision"], 0.5, places=4)
        self.assertAlmostEqual(report["recall"], 1.0 / 3.0, places=4)
        self.assertAlmostEqual(report["f1"], 0.4, places=4)
        self.assertAlmostEqual(report["mae_mm"], 0.5, places=4)
        self.assertAlmostEqual(report["calibration_error"], 0.3, places=4)
        self.assertEqual(set(report["per_split"]), {"train", "validation", "test"})
        self.assertFalse(report["learned"])
        json.dumps(report, allow_nan=False)
        with self.assertRaises(ml.IntelligenceError):
            ml.evaluate_predictions(dataset, [{"id": "unknown"}])
        with self.assertRaises(ml.IntelligenceError):
            ml.evaluate_predictions(dataset, [
                {"id": record_id_for("t1"),
                 "findings": [{"confidence": float("nan")}]}])

    def test_optional_adapters_fail_closed_and_are_replaceable(self):
        http = ml.OptionalHTTPAdapter(config={"endpoint": ""})
        llm = ml.OptionalLLMAdapter(config={"url": ""})
        self.assertFalse(http.available())
        self.assertFalse(llm.available())
        self.assertNotIn("optional_http",
                         [row["name"] for row in ml.adapter_catalog("detection")])
        for adapter in (http, llm):
            with self.assertRaisesRegex(ml.IntelligenceError, "unavailable"):
                adapter.run({})

        def request(payload, *, endpoint):
            return {"findings": [{"id": "remote_1", "label": "remote candidate"}],
                    "confidence": 0.4, "accuracy_status": "inferred"}

        configured = ml.OptionalHTTPAdapter(
            config={"endpoint": "http://127.0.0.1:1"}, request=request)
        self.assertTrue(configured.available())
        ml.register_adapter(configured)
        try:
            self.assertIs(ml.get_adapter("detection", "optional_http"), configured)
            result = configured.run({})
            self.assertEqual(result["adapter"], "optional_http")
            self.assertEqual(result["findings"][0]["id"], "remote_1")
            self.assertLessEqual(result["confidence"], ml.MAX_CONFIDENCE)
        finally:
            ml.base._ADAPTERS["detection"].pop("optional_http", None)


if __name__ == "__main__":
    unittest.main()
