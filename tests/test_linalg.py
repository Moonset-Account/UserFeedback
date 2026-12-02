"""Exact linear-algebra tests: rank, column basis, span solving."""

import unittest
from fractions import Fraction

from adapter_packager import rank, select_independent_columns, solve_in_span
from adapter_packager.linalg import linear_combination

from tests._support import mat


class RankTest(unittest.TestCase):
    def test_empty_and_zero_matrices(self):
        self.assertEqual(rank([]), 0)
        self.assertEqual(rank(mat([0, 0], [0, 0])), 0)

    def test_rank_of_full_and_deficient(self):
        self.assertEqual(rank(mat([1, 0], [0, 1])), 2)
        self.assertEqual(rank(mat([1, 2], [2, 4])), 1)
        self.assertEqual(rank(mat([1, 2, 3], [4, 5, 6], [7, 8, 9])), 2)

    def test_fractional_entries_are_exact(self):
        # Rows are proportional only over the rationals.
        self.assertEqual(rank(mat(["1/3", "2/5"], ["5/6", "4/5"])), 2)
        self.assertEqual(rank(mat(["1/3", "2/9"], ["1/2", "1/3"])), 1)


class ColumnBasisTest(unittest.TestCase):
    def test_reports_independent_source_columns_in_order(self):
        matrix = mat([1, 0, 1, 0],
                     [0, 1, 1, 0],
                     [0, 0, 0, 1])
        basis = select_independent_columns(matrix)
        self.assertEqual(basis.pivot_columns, (0, 1, 3))
        self.assertEqual(basis.dimension, 3)
        self.assertEqual(basis.source_columns, 4)
        # Stored vectors are the original columns, unnormalised.
        self.assertEqual(basis.vectors[0], (Fraction(1), Fraction(0), Fraction(0)))
        self.assertEqual(basis.vectors[2], (Fraction(0), Fraction(0), Fraction(1)))

    def test_redundant_column_is_skipped_but_later_one_kept(self):
        matrix = mat([1, 2, 0],
                     [1, 2, 1])
        basis = select_independent_columns(matrix)
        self.assertEqual(basis.pivot_columns, (0, 2))

    def test_zero_matrix_has_empty_basis(self):
        basis = select_independent_columns(mat([0, 0], [0, 0]))
        self.assertEqual(basis.pivot_columns, ())
        self.assertEqual(basis.vectors, ())


class SolveInSpanTest(unittest.TestCase):
    def test_recovers_known_coefficients(self):
        basis = [
                [Fraction(2), Fraction(0)],
                [Fraction(0), Fraction(1)],
        ]
        target = [Fraction(6), Fraction(-4)]
        coefficients = solve_in_span(basis, target)
        self.assertEqual(coefficients, [Fraction(3), Fraction(-4)])
        self.assertEqual(linear_combination(basis, coefficients), target)

    def test_fractional_coefficients_exact(self):
        basis = [[Fraction(3), Fraction(1)], [Fraction(1), Fraction(0)]]
        target = [Fraction(1), Fraction(2)]
        coefficients = solve_in_span(basis, target)
        self.assertEqual(linear_combination(basis, coefficients), target)

    def test_out_of_span_raises(self):
        basis = [[Fraction(1), Fraction(0)], [Fraction(0), Fraction(0)]]
        with self.assertRaises(ValueError):
            solve_in_span(basis, [Fraction(0), Fraction(1)])

    def test_zero_target_with_empty_basis(self):
        self.assertEqual(solve_in_span([], [Fraction(0), Fraction(0)]), [])
        with self.assertRaises(ValueError):
            solve_in_span([], [Fraction(1), Fraction(0)])


if __name__ == "__main__":
    unittest.main()
