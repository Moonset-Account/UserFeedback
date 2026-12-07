"""Tests for the four-way opening judgment and the required tri-state."""

import json
import unittest

from seal_ruler import (
    Status,
    judge_gap,
    evaluate_opening,
    RulerCalibration,
    classify_bounds,
    Bounds,
)
from seal_ruler.errors import EndpointOutOfRange


class TestClassifyBounds(unittest.TestCase):
    def test_categories(self):
        self.assertIs(classify_bounds(Bounds(10, 20), 25), Status.WITHIN_LIMIT)
        self.assertIs(classify_bounds(Bounds(10, 20), 15), Status.POSSIBLE_EXCEED)
        self.assertIs(classify_bounds(Bounds(10, 20), 9), Status.EXCEEDS)

    def test_threshold_equality_is_compliant(self):
        # upper exactly equals G -> the longest feasible gap does NOT exceed.
        self.assertIs(
            classify_bounds(Bounds(10.0, 20.0), 20.0, tolerance=0.0),
            Status.WITHIN_LIMIT,
        )
        # lower exactly equals G while upper is above -> possible exceed.
        self.assertIs(
            classify_bounds(Bounds(10.0, 20.0), 10.0, tolerance=0.0),
            Status.POSSIBLE_EXCEED,
        )
        # Degenerate interval exactly at G -> compliant.
        self.assertIs(
            classify_bounds(Bounds(12.0, 12.0), 12.0, tolerance=0.0),
            Status.WITHIN_LIMIT,
        )
        # Degenerate interval just above G -> certain exceed.
        self.assertIs(
            classify_bounds(Bounds(12.0001, 12.0001), 12.0, tolerance=0.0),
            Status.EXCEEDS,
        )

    def test_tolerance_absorbs_float_noise(self):
        # With default relative tolerance the 1e-13 overshoot is treated as equality.
        self.assertIs(
            classify_bounds(Bounds(10.0, 20.0 + 1e-13), 20.0),
            Status.WITHIN_LIMIT,
        )


class TestJudgeWithCalibration(unittest.TestCase):
    def setUp(self):
        # One cell, true length interval [10, 20] over 100 px.
        self.cal = RulerCalibration.from_cell_lengths(
            [0.0, 100.0], [(10.0, 20.0)], name="unit-test-ruler"
        )

    def test_all_three_required_outcomes_plus_safe(self):
        j_safe = judge_gap(self.cal, 0, 100, 25)
        self.assertIs(j_safe.status, Status.WITHIN_LIMIT)
        self.assertTrue(j_safe.is_within_limit)
        self.assertAlmostEqual(j_safe.maximum_margin, 20 - 25)

        j_possible = judge_gap(self.cal, 0, 100, 15)
        self.assertIs(j_possible.status, Status.POSSIBLE_EXCEED)
        self.assertTrue(j_possible.is_possible_exceed)
        self.assertIsNotNone(j_possible.minimum_margin)
        self.assertGreater(j_possible.maximum_margin, 0)
        self.assertLess(j_possible.minimum_margin, 0)

        j_exceed = judge_gap(self.cal, 0, 100, 9)
        self.assertIs(j_exceed.status, Status.EXCEEDS)
        self.assertTrue(j_exceed.is_certain_exceed)
        self.assertGreater(j_exceed.minimum_margin, 0)

    def test_endpoints_swapped_report_ordered(self):
        j = judge_gap(self.cal, 100, 0, 15)
        self.assertEqual(j.endpoint_1, 0.0)
        self.assertEqual(j.endpoint_2, 100.0)
        self.assertIs(j.status, Status.POSSIBLE_EXCEED)

    def test_out_of_range_propagates(self):
        with self.assertRaises(EndpointOutOfRange):
            judge_gap(self.cal, -1, 100, 15)

    def test_judgment_dict_is_json_serializable_and_chinese_labels(self):
        j = judge_gap(self.cal, 0, 100, 15)
        d = j.to_dict()
        text = json.dumps(d, ensure_ascii=False)
        self.assertIn("可能超过许可开口", text)
        self.assertEqual(d["category"], "possible_exceed")
        self.assertEqual(d["calibration_name"], "unit-test-ruler")
        self.assertIsNotNone(d["distance_bounds"])
        # Status enum carries the requested Chinese wording.
        self.assertEqual(Status.EXCEEDS.chinese_label, "必然超过许可开口")
        self.assertEqual(Status.INCOMPATIBLE.chinese_label, "无法与标定尺相容")


class TestEvaluateOpeningFunctional(unittest.TestCase):
    RECORDS = [
        [0.0, 0.0, 0.2],
        [50.0, 9.8, 10.2],
        [98.0, 19.8, 20.2],
        [144.0, 29.8, 30.2],
        [188.0, 39.8, 40.2],
        [230.0, 49.8, 50.2],
        [270.0, 59.8, 60.2],
    ]
    KWARGS = dict(
        tick_records=RECORDS,
        ratio_change_limit=0.02,
        change_mode="absolute",
    )

    def test_four_verdicts_end_to_end(self):
        j_within = evaluate_opening(endpoints=(20, 250), permitted_opening=53, **self.KWARGS)
        self.assertIs(j_within.status, Status.WITHIN_LIMIT)

        j_possible = evaluate_opening(endpoints=(0, 270), permitted_opening=60, **self.KWARGS)
        self.assertIs(j_possible.status, Status.POSSIBLE_EXCEED)
        self.assertTrue(j_possible.distance.contains(60.0, tol=0.0))

        j_exceed = evaluate_opening(endpoints=(10, 260), permitted_opening=54, **self.KWARGS)
        self.assertIs(j_exceed.status, Status.EXCEEDS)

        j_bad = evaluate_opening(
            endpoints=(10, 180),
            permitted_opening=60,
            pixels=[0.0, 100.0, 200.0],
            tick_intervals=[[0.0, 0.1], [50.0, 50.2], [60.0, 60.2]],
            ratio_change_limit=0.01,
        )
        self.assertIs(j_bad.status, Status.INCOMPATIBLE)
        self.assertTrue(j_bad.is_incompatible)
        self.assertIsNone(j_bad.distance)
        self.assertTrue(j_bad.reasons)
        json.dumps(j_bad.to_dict(), ensure_ascii=False)

    def test_requires_one_data_source(self):
        with self.assertRaises(ValueError):
            evaluate_opening(endpoints=(0, 1), permitted_opening=1)

    def test_cell_intervals_path(self):
        j = evaluate_opening(
            endpoints=(0, 10),
            permitted_opening=15,
            pixels=[0.0, 10.0],
            cell_intervals=[(9.0, 11.0)],
        )
        self.assertIs(j.status, Status.WITHIN_LIMIT)  # upper 11 <= 15


if __name__ == "__main__":
    unittest.main()
