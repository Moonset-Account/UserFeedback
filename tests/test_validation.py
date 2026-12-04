"""输入校验与边界情况。"""

import unittest

from benchmark_compare import (
    BenchmarkModel,
    Candidate,
    Observation,
)


class ValidationTest(unittest.TestCase):
    def test_integer_only_inputs(self):
        with self.assertRaises(ValueError):
            BenchmarkModel(["m"], ["r"], 0, 1.5, 0, 1, 0, 1)
        with self.assertRaises(ValueError):
            Observation("m", "r", 1.0)
        with self.assertRaises(ValueError):
            Candidate("m", "r", err_low=0.5)

    def test_negative_error_rejected(self):
        with self.assertRaises(ValueError):
            Observation("m", "r", 1, err_low=-1)
        with self.assertRaises(ValueError):
            Candidate("m", "r", err_high=-1)

    def test_invalid_ranges_rejected(self):
        with self.assertRaises(ValueError):
            BenchmarkModel(["m"], ["r"], 10, 0, 0, 1, 0, 1)
        with self.assertRaises(ValueError):
            BenchmarkModel(["m"], ["r"], 0, 1, 5, 0, 0, 1)
        with self.assertRaises(ValueError):
            BenchmarkModel(["m"], ["r"], 0, 1, 0, 1, 5, 0)

    def test_empty_machine_list_rejected(self):
        with self.assertRaises(ValueError):
            BenchmarkModel([], ["r"], 0, 1, 0, 1, 0, 1)

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValueError):
            BenchmarkModel(["m", "m"], ["r"], 0, 1, 0, 1, 0, 1)
        with self.assertRaises(ValueError):
            BenchmarkModel(["m"], ["r", "r"], 0, 1, 0, 1, 0, 1)

    def test_unknown_machine_and_round(self):
        model = BenchmarkModel(["m"], ["r"], 0, 10, 0, 5, 0, 5)
        with self.assertRaises(ValueError):
            model.analyze([Observation("nope", "r", 1)])
        with self.assertRaises(ValueError):
            model.analyze([Observation("m", "nope", 1)])
        with self.assertRaises(ValueError):
            model.plan_next([], [Candidate("nope", "r")])
        with self.assertRaises(ValueError):
            model.plan_next([], [Candidate("m", "nope")])

    def test_zero_width_domain_is_feasible(self):
        """所有范围退化为单点时仍能求解。"""
        model = BenchmarkModel(["m"], ["r"], 5, 5, 2, 2, 0, 10)
        # b=5, o=2，A 耗时必为 3
        result = model.analyze([Observation("m", "r", 3, treatment=False)])
        self.assertEqual(result.low_witness.baselines["m"], 5)
        self.assertEqual(result.low_witness.offsets["r"], 2)
        self.assertEqual((result.diff_min, result.diff_max), (0, 10))

    def test_no_observations_returns_declared_domain(self):
        model = BenchmarkModel(["m"], ["r"], 0, 10, 0, 5, -3, 7)
        result = model.analyze([])
        self.assertEqual((result.diff_min, result.diff_max), (-3, 7))
        self.assertFalse(result.identifiable)

    def test_negative_difference_supported(self):
        """版本差为负（实验版本更快）同样支持。"""
        model = BenchmarkModel(["m"], ["r"], 0, 100, 0, 20, -20, 20)
        result = model.analyze(
            [
                Observation("m", "r", 90, treatment=False),
                Observation("m", "r", 84, treatment=True),
            ]
        )
        self.assertEqual((result.diff_min, result.diff_max), (-6, -6))
        self.assertTrue(result.identifiable)


if __name__ == "__main__":
    unittest.main()
