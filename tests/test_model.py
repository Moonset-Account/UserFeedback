"""Adapter model tests: shapes, conventions, coefficients, summation."""

import unittest
from fractions import Fraction

from adapter_packager import Adapter, LayerSpec, normalize_transpose


class AdapterConventionTest(unittest.TestCase):
    def test_plain_convention_multiplies_a_by_b(self):
        adapter = Adapter([[1, 2], [3, 4]], [[1], [1]])
        self.assertEqual(adapter.contribution_shape(), (2, 1))
        self.assertEqual(
                adapter.difference(),
                [[Fraction(3)], [Fraction(7)]],
        )

    def test_transposed_convention_matches_logical_pair(self):
        # Logical pair A (2x2), B (2x1) under plain convention; when stored
        # in transposed layout the trainer emits A.T and B.T.
        plain = Adapter([[1, 2], [3, 4]], [[1], [1]])
        transposed = Adapter([[1, 3], [2, 4]], [[1, 1]], transpose="T")
        self.assertEqual(plain.difference(), transposed.difference())

    def test_transpose_alias_spellings(self):
        for spelling in ("T", "transpose", "Transposed", "swap", "t"):
            self.assertEqual(normalize_transpose(spelling), "T")
        for spelling in ("none", "plain", "as-is", ""):
            self.assertEqual(normalize_transpose(spelling), "none")
        with self.assertRaises(ValueError):
            normalize_transpose("sideways")

    def test_coefficient_scales_the_difference(self):
        adapter = Adapter([[1], [1]], [[2, 4]], coefficient="3/2")
        self.assertEqual(
                adapter.difference(),
                [[Fraction(3), Fraction(6)], [Fraction(3), Fraction(6)]],
        )

    def test_inner_dimension_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            Adapter([[1, 2], [3, 4]], [[1, 2]])  # 2 inner vs 1 row of B

    def test_rank_is_capped_by_smallest_factor_dimension(self):
        adapter = Adapter([[1], [2], [3]], [[1, 0, 0, 0]])
        self.assertEqual(adapter.factor_rank(), 1)
        self.assertEqual(adapter.contribution_shape(), (3, 4))


class LayerTest(unittest.TestCase):
    def test_target_is_exact_sum_of_adapters(self):
        first = Adapter([[1], [2]], [[1, 0]], coefficient="2")
        second = Adapter([[1], [2]], [[0, 3]], coefficient="1/2", transpose="none")
        layer = LayerSpec("L", [first, second])
        self.assertEqual(
                layer.target_difference(),
                [[Fraction(2), Fraction("3/2")], [Fraction(4), Fraction(3)]],
        )

    def test_shape_disagreement_rejected(self):
        first = Adapter([[1], [2]], [[1, 0]])
        second = Adapter([[1], [2], [3]], [[1, 0]])
        layer = LayerSpec("L", [first, second])
        with self.assertRaises(ValueError):
            layer.target_difference()

    def test_empty_layer_rejected(self):
        with self.assertRaises(ValueError):
            LayerSpec("L", [])

    def test_negative_slot_budget_rejected(self):
        adapter = Adapter([[1]], [[1]])
        with self.assertRaises(ValueError):
            LayerSpec("L", [adapter], slot_budget=-1)


if __name__ == "__main__":
    unittest.main()
