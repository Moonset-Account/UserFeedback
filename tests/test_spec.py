"""Spec 输入解析、有理化与校验测试。"""

import json
import unittest
from fractions import Fraction

from noise_table import Spec, InfeasibleSpecError, make_spec, to_fraction


class TestToFraction(unittest.TestCase):
    def test_supported_inputs(self):
        self.assertEqual(to_fraction(Fraction(1, 7)), Fraction(1, 7))
        self.assertEqual(to_fraction(1), Fraction(1, 1))
        self.assertEqual(to_fraction((1, 7)), Fraction(1, 7))
        self.assertEqual(to_fraction("1/7"), Fraction(1, 7))
        self.assertEqual(to_fraction("0.1"), Fraction(1, 10))
        self.assertEqual(to_fraction("1e-3"), Fraction(1, 1000))
        self.assertEqual(to_fraction(True), Fraction(1))

    def test_float_is_exact_binary(self):
        # 不传 float 语义保证；这里只锁定“精确转换”行为
        self.assertEqual(to_fraction(0.5), Fraction(1, 2))

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            to_fraction("not-a-rational")
        with self.assertRaises(ValueError):
            to_fraction((1, 2, 3))
        with self.assertRaises(TypeError):
            to_fraction([1, 2])  # type: ignore[arg-type]


class TestMakeSpec(unittest.TestCase):
    def test_counts_normalize(self):
        spec = make_spec(counts=[1, 6], max_depth=3)
        self.assertEqual(spec.targets, (Fraction(1, 7), Fraction(6, 7)))
        self.assertEqual(spec.tolerances, (Fraction(0), Fraction(0)))
        self.assertEqual(spec.num_categories, 2)
        self.assertEqual(spec.retry_label, 2)
        self.assertEqual(spec.grid_size, 8)

    def test_targets_sequence(self):
        spec = make_spec(targets=["1/3", Fraction(2, 3)], max_depth=2,
                         tolerances=["0.01", Fraction(1, 100)])
        self.assertEqual(spec.targets, (Fraction(1, 3), Fraction(2, 3)))
        self.assertEqual(spec.tolerances, (Fraction(1, 100), Fraction(1, 100)))

    def test_scalar_tolerance_broadcast(self):
        spec = make_spec(counts=[1, 1], max_depth=1, tolerances="0.05")
        self.assertEqual(spec.tolerances, (Fraction(1, 20), Fraction(1, 20)))
        spec2 = make_spec(counts=[1, 1], max_depth=1, tolerances=Fraction(1, 8))
        self.assertEqual(spec2.tolerances, (Fraction(1, 8), Fraction(1, 8)))

    def test_tolerance_length_mismatch(self):
        with self.assertRaises(ValueError):
            make_spec(targets=[Fraction(1, 2), Fraction(1, 2)], max_depth=2,
                      tolerances=[Fraction(0)])

    def test_targets_must_sum_to_one(self):
        with self.assertRaises(ValueError):
            make_spec(targets=[Fraction(1, 3), Fraction(1, 3)], max_depth=2)

    def test_negative_tolerance_and_depth(self):
        with self.assertRaises(ValueError):
            Spec(targets=(Fraction(1),), tolerances=(Fraction(-1),), max_depth=1)
        with self.assertRaises(ValueError):
            Spec(targets=(Fraction(1),), tolerances=(Fraction(0),), max_depth=-1)
        with self.assertRaises(TypeError):
            Spec(targets=(Fraction(1),), tolerances=(Fraction(0),), max_depth=1.5)  # type: ignore[arg-type]

    def test_empty_counts(self):
        with self.assertRaises(ValueError):
            make_spec(counts=[], max_depth=2)
        with self.assertRaises(ValueError):
            make_spec(counts=[0, 0], max_depth=2)

    def test_dict_roundtrip(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0.001", name="rare")
        data = spec.to_dict()
        self.assertEqual(json.dumps(data), json.dumps(json.loads(json.dumps(data))))
        again = Spec.from_dict(data)
        self.assertEqual(again.targets, spec.targets)
        self.assertEqual(again.tolerances, spec.tolerances)
        self.assertEqual(again.max_depth, 3)
        self.assertEqual(again.name, "rare")
        self.assertTrue(again.allow_retry)

    def test_infeasible_error_carries_diagnostics(self):
        err = InfeasibleSpecError("boom", diagnostics={"x": 1})
        self.assertEqual(err.diagnostics, {"x": 1})
        self.assertIn("boom", str(err))


if __name__ == "__main__":
    unittest.main()
