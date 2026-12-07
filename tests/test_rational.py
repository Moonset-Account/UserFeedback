"""Tests for the exact rational primitives."""

import unittest
from fractions import Fraction

from blocksolve.rational import (
    determinant_exact,
    is_zero_block,
    mat_mul,
    solve_linear,
)


class TestRationalSolve(unittest.TestCase):
    def test_scalar_equation(self):
        x = solve_linear([[6]], [[1]])
        self.assertEqual(x, [[Fraction(1, 6)]])

    def test_2x2_known_fractions(self):
        # 2x + y = 1/2 ; x + 3y = 1/3  (RHS as integers? use Fractions)
        a = [[2, 1], [1, 3]]
        b = [[Fraction(1, 2)], [Fraction(1, 3)]]
        x = solve_linear(a, b)
        # determinant 5; x = (3*1/2 - 1*1/3)/5 = (3/2-1/3)/5 = (7/6)/5 = 7/30
        # y = (2*1/3 - 1*1/2)/5 = (2/3-1/2)/5 = (1/6)/5 = 1/30
        self.assertEqual(x[0][0], Fraction(7, 30))
        self.assertEqual(x[1][0], Fraction(1, 30))

    def test_multiple_rhs_columns(self):
        a = [[2, 0], [0, 4]]
        b = [[2, 8], [4, 12]]
        x = solve_linear(a, b)
        self.assertEqual(x, [[Fraction(1), Fraction(4)], [Fraction(1), Fraction(3)]])

    def test_single_flat_vector_rhs(self):
        x = solve_linear([[2, 1], [0, 3]], [1, 2])
        # 3 y = 2 -> y=2/3; 2x + 2/3 = 1 -> x = 1/6
        self.assertEqual(x[0][0], Fraction(1, 6))
        self.assertEqual(x[1][0], Fraction(2, 3))

    def test_pivoting_needed(self):
        # First pivot is zero; row swap must keep exact result.
        a = [[0, 1], [1, 0]]
        b = [[5], [7]]
        x = solve_linear(a, b)
        self.assertEqual(x[0][0], 7)
        self.assertEqual(x[1][0], 5)

    def test_singular_raises(self):
        from blocksolve.errors import SingularDiagonalError

        with self.assertRaises(SingularDiagonalError):
            solve_linear([[1, 1], [2, 2]], [[1], [2]])


class TestDeterminantAndBlocks(unittest.TestCase):
    def test_determinants(self):
        self.assertEqual(determinant_exact([[2]]), 2)
        self.assertEqual(determinant_exact([[2, 1], [1, 3]]), 5)
        self.assertEqual(determinant_exact([[1, 2, 3], [0, 1, 4], [5, 6, 0]]), 1)
        self.assertEqual(determinant_exact([[1, 1], [2, 2]]), 0)

    def test_is_zero_block(self):
        self.assertTrue(is_zero_block(None))
        self.assertTrue(is_zero_block([[0, 0], [0, 0]]))
        self.assertTrue(is_zero_block([[0]]))
        self.assertFalse(is_zero_block([[0, 0], [0, 1]]))
        self.assertFalse(is_zero_block([[0, 2]]))

    def test_mat_mul_exact(self):
        a = [[1, 2], [3, 4]]
        b = [[Fraction(1, 2), 0], [0, Fraction(1, 3)]]
        c = mat_mul(a, b)
        self.assertEqual(c[0], [Fraction(1, 2), Fraction(2, 3)])
        self.assertEqual(c[1], [Fraction(3, 2), Fraction(4, 3)])

    def test_mat_mul_dimension_check(self):
        with self.assertRaises(ValueError):
            mat_mul([[1, 2]], [[1], [2], [3]])


if __name__ == "__main__":
    unittest.main()
