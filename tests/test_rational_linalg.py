"""Tests for exact rational row-space solving and obstruction bases."""

import random
import unittest
from fractions import Fraction

from mixing_authorization.rational_linalg import (
    null_space_basis,
    orthogonal_obstruction,
    row_space_basis,
    rref,
    solve_row_combination,
)


class RationalLinearAlgebraTests(unittest.TestCase):
    def test_exact_negative_coefficients_and_fractional_solution(self):
        # Rows are two recorded microphone/source mixtures.
        matrix = ((1, 1, 0), (0, 1, 1), (1, 0, 1))
        target = (0, 0, 1)

        coefficients = solve_row_combination(matrix, target)
        self.assertEqual(
            coefficients,
            (Fraction(-1, 2), Fraction(1, 2), Fraction(1, 2)),
        )

        # Verify the reconstructed row combination exactly.
        reconstructed = tuple(
            sum(coefficients[i] * matrix[i][j] for i in range(3))
            for j in range(3)
        )
        self.assertEqual(reconstructed, target)

    def test_identity_recovers_every_coordinate_with_same_rows_available(self):
        matrix = ((1, 0), (0, 1))
        self.assertEqual(solve_row_combination(matrix, (-3, 2)), (-3, 2))
        # The same device row may participate in independent requests.
        self.assertEqual(solve_row_combination(matrix, (1, 0)), (1, 0))
        self.assertEqual(solve_row_combination(matrix, (0, 1)), (0, 1))

    def test_canonical_solution_for_rank_deficient_rows(self):
        # The second row is twice the first; canonical free coefficient is zero.
        matrix = ((1, 2), (2, 4))
        coefficients = solve_row_combination(matrix, (3, 6))
        self.assertEqual(coefficients, (3, 0))
        self.assertEqual(
            tuple(
                sum(coefficients[i] * matrix[i][j] for i in range(2))
                for j in range(2)
            ),
            (3, 6),
        )

    def test_unrecoverable_vector_returns_none_and_linear_witness(self):
        # Row space is span((1, 1, 0), (0, 0, 1)); (1, 0, 0) is outside.
        matrix = ((1, 1, 0), (2, 2, 0), (0, 0, 1))
        target = (1, 0, 0)

        self.assertIsNone(solve_row_combination(matrix, target))
        basis, witness, pairing = orthogonal_obstruction(target, matrix)

        self.assertEqual(basis, ((Fraction(-1), Fraction(1), Fraction(0)),))
        self.assertEqual(witness, (Fraction(-1), Fraction(1), Fraction(0)))
        self.assertEqual(pairing, Fraction(-1))

        # The witness annihilates every recorded row.
        for row in matrix:
            self.assertEqual(sum(a * b for a, b in zip(row, witness)), 0)

    def test_row_space_basis_is_independent_and_spans_rows(self):
        matrix = ((2, 0), (0, 3), (4, 0))
        basis = row_space_basis(matrix)
        self.assertEqual(basis, ((Fraction(1), Fraction(0)), (Fraction(0), Fraction(1))))

        reduced, pivots = rref(matrix)
        self.assertEqual(pivots, (0, 1))
        self.assertEqual(len(reduced), 3)

    def test_string_decimal_and_fraction_inputs_are_exact(self):
        matrix = (("1/2", "0.25"), (0, 1))
        coefficients = solve_row_combination(matrix, ("1", "0"))
        self.assertEqual(coefficients, (Fraction(2), Fraction(-1, 2)))

    def test_empty_row_set_only_recovers_zero(self):
        self.assertEqual(solve_row_combination((), (0, 0)), ())
        self.assertIsNone(solve_row_combination((), (1, 0)))

    def test_deterministic_random_combinations_reconstruct_exactly(self):
        rng = random.Random(20261203)
        for case in range(60):
            row_count = rng.randint(1, 5)
            column_count = rng.randint(1, 5)
            matrix = tuple(
                tuple(Fraction(rng.randint(-3, 3)) for _ in range(column_count))
                for _ in range(row_count)
            )
            true_coefficients = tuple(Fraction(rng.randint(-4, 4)) for _ in range(row_count))
            target = tuple(
                sum(
                    (true_coefficients[i] * matrix[i][j] for i in range(row_count)),
                    Fraction(0),
                )
                for j in range(column_count)
            )

            solved = solve_row_combination(matrix, target)
            self.assertIsNotNone(solved, f"case {case}: generated target must be solvable")
            reconstructed = tuple(
                sum(
                    (solved[i] * matrix[i][j] for i in range(row_count)),
                    Fraction(0),
                )
                for j in range(column_count)
            )
            self.assertEqual(reconstructed, target, f"case {case}: coefficient reconstruction")

            for null_vector in null_space_basis(matrix):
                annihilated = tuple(
                    sum(
                        (matrix[i][j] * null_vector[j] for j in range(column_count)),
                        Fraction(0),
                    )
                    for i in range(row_count)
                )
                self.assertEqual(annihilated, (Fraction(0),) * row_count)


if __name__ == "__main__":
    unittest.main()
