"""Tests for parameter validation, subgroup checks and commitments."""

from __future__ import annotations

import unittest

from reshare.errors import ParameterError, PointError
from reshare.params import (
    Commitment,
    PublicParameters,
    combine_commitments,
    is_in_subgroup,
    lagrange_at_zero,
    lagrange_coefficients_at_zero,
)


def toy_params(**overrides):
    values = dict(
        p=47,
        q=23,
        g=2,
        old_points=(1, 2, 3),
        new_points=(4, 6, 8, 10, 12),
        old_threshold=2,
        new_threshold=3,
        selected_old_points=(1, 2, 3),
    )
    values.update(overrides)
    return PublicParameters(**values)


class PublicParameterTests(unittest.TestCase):
    def test_valid_toy_parameters(self):
        params = toy_params()
        total = sum(params.lagrange_coefficient(point) for point in (1, 2, 3))
        self.assertEqual(total % params.q, 1)

    def test_requires_primes(self):
        with self.assertRaises(ParameterError):
            toy_params(p=46)
        with self.assertRaises(ParameterError):
            toy_params(q=21)

    def test_requires_q_divides_p_minus_one(self):
        # p = 47, q = 13 is prime but 13 does not divide 46.
        with self.assertRaises(ParameterError):
            toy_params(q=13)

    def test_generator_must_have_order_q(self):
        # 5^23 mod 47 = 46, so 5 has order 46, not 23.
        with self.assertRaises(ParameterError):
            toy_params(g=5)

    def test_coordinates_must_be_nonzero_and_distinct(self):
        with self.assertRaises(PointError):
            toy_params(old_points=(0, 1, 2))
        with self.assertRaises(PointError):
            toy_params(old_points=(1, 1, 2))
        with self.assertRaises(PointError):
            toy_params(new_points=(4, 4))
        with self.assertRaises(PointError):
            toy_params(selected_old_points=(0, 1))
        with self.assertRaises(PointError):
            toy_params(selected_old_points=(1, 1))

    def test_coordinates_must_fit_the_field(self):
        with self.assertRaises(PointError):
            toy_params(new_points=(23,))
        with self.assertRaises(PointError):
            toy_params(old_points=(24, 1))

    def test_threshold_bounds(self):
        with self.assertRaises(ParameterError):
            toy_params(old_threshold=0)
        with self.assertRaises(ParameterError):
            toy_params(old_threshold=4)
        with self.assertRaises(ParameterError):
            toy_params(new_threshold=0)
        with self.assertRaises(ParameterError):
            toy_params(new_threshold=6)

    def test_selected_must_be_subset_and_at_least_old_threshold(self):
        with self.assertRaises(ParameterError):
            toy_params(selected_old_points=(1, 2, 7))
        with self.assertRaises(ParameterError):
            toy_params(selected_old_points=())

    def test_bool_is_not_an_int(self):
        with self.assertRaises(ParameterError):
            toy_params(p=True)

    def test_subgroup_membership(self):
        params = toy_params()
        for point in (1, 2, 3, 4, 23, 46):
            self.assertTrue(is_in_subgroup(params, pow(params.g, point, params.p)))
        self.assertFalse(is_in_subgroup(params, 0))
        self.assertFalse(is_in_subgroup(params, 47))
        self.assertFalse(is_in_subgroup(params, 5))  # order 46
        self.assertFalse(is_in_subgroup(params, True))


class LagrangeTests(unittest.TestCase):
    def test_coefficients_sum_to_one(self):
        params = toy_params(selected_old_points=(1, 2, 3))
        coefficients = lagrange_coefficients_at_zero((1, 2, 3), params.q)
        self.assertEqual(sum(coefficients.values()) % params.q, 1)

    def test_two_point_interpolation_reproduces_constant(self):
        q = 23
        f = (7, 5)  # 7 + 5x
        for points in ((1, 2), (1, 3), (2, 3), (5, 9)):
            reconstructed = sum(
                lagrange_at_zero(points, point, q) * (f[0] + f[1] * point)
                for point in points
            ) % q
            self.assertEqual(reconstructed, f[0])

    def test_point_outside_the_set_is_rejected(self):
        with self.assertRaises(PointError):
            lagrange_at_zero((1, 2, 3), 4, 23)


class CommitmentTests(unittest.TestCase):
    def test_evaluation_agrees_with_polynomial(self):
        params = toy_params()
        coefficients = (19, 3)
        commitment = Commitment(tuple(pow(params.g, c, params.p) for c in coefficients))
        for point in params.old_points:
            value = (coefficients[0] + coefficients[1] * point) % params.q
            self.assertEqual(
                commitment.evaluate(params, point),
                pow(params.g, value, params.p),
            )

    def test_empty_commitment_is_rejected(self):
        with self.assertRaises(ParameterError):
            Commitment(())

    def test_combine_commitments_is_elementwise_product(self):
        params = toy_params()
        c1 = Commitment((3, 5))
        c2 = Commitment((7, 9))
        combined = combine_commitments(params, (c1, c2), (1, 1))
        self.assertEqual(combined.elements, (21 % 47, 45 % 47))

    def test_combine_requires_matching_lengths_and_counts(self):
        params = toy_params()
        with self.assertRaises(ParameterError):
            combine_commitments(params, (Commitment((3,)),), ())
        with self.assertRaises(ParameterError):
            combine_commitments(params, (Commitment((3,)), Commitment((3, 5))), (1, 1))


if __name__ == "__main__":
    unittest.main()
