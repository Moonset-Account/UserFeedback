"""Tests for the exact rational simplex solver."""
import random
import unittest
from fractions import Fraction
from itertools import combinations

from capacity_bounds.simplex import INFEASIBLE, OPTIMAL, UNBOUNDED, maximize

F = Fraction


def _solve_square(M, rhs):
    """Exact Gaussian elimination; returns solution or None if singular."""
    n = len(M)
    aug = [list(M[i]) + [rhs[i]] for i in range(n)]
    for col in range(n):
        piv = next((r for r in range(col, n) if aug[r][col] != 0), None)
        if piv is None:
            return None
        aug[col], aug[piv] = aug[piv], aug[col]
        pv = aug[col][col]
        aug[col] = [v / pv for v in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0:
                f = aug[r][col]
                aug[r] = [a - f * b for a, b in zip(aug[r], aug[col])]
    return [aug[i][n] for i in range(n)]


def _brute_force(c, A, b):
    """Exact optimum by enumerating all vertices (ground truth for tests)."""
    n = len(c)
    rows = [([F(v) for v in row], F(bb)) for row, bb in zip(A, b)]
    for i in range(n):  # x_i >= 0  <=>  -e_i x <= 0
        rows.append(([F(-1) if j == i else F(0) for j in range(n)], F(0)))
    best = None
    for combo in combinations(range(len(rows)), n):
        sol = _solve_square([rows[i][0] for i in combo], [rows[i][1] for i in combo])
        if sol is None:
            continue
        if all(sum(r[j] * sol[j] for j in range(n)) <= bb for r, bb in rows):
            val = sum(F(c[j]) * sol[j] for j in range(n))
            if best is None or val > best:
                best = val
    return best


class TestKnownCases(unittest.TestCase):
    def test_known_optimum_exact(self):
        # max x + y  s.t. x + 2y <= 4, 4x + 2y <= 12  ->  10/3 at (8/3, 2/3)
        status, value, x = maximize([1, 1], [[1, 2], [4, 2]], [4, 12])
        self.assertEqual(status, OPTIMAL)
        self.assertEqual(value, F(10, 3))
        self.assertEqual(x, [F(8, 3), F(2, 3)])

    def test_equality_as_inequality_pair(self):
        # x + y == 1, maximize x -> 1
        status, value, x = maximize([1, 0], [[1, 1], [-1, -1]], [1, -1])
        self.assertEqual(status, OPTIMAL)
        self.assertEqual(value, F(1))
        self.assertEqual(x[0] + x[1], F(1))

    def test_infeasible(self):
        # x <= 1 and x >= 2
        status, value, x = maximize([1], [[1], [-1]], [1, -2])
        self.assertEqual(status, INFEASIBLE)
        self.assertIsNone(value)
        self.assertIsNone(x)

    def test_unbounded(self):
        # maximize x with x >= 0 only
        status, _, _ = maximize([1], [[-1]], [0])
        self.assertEqual(status, UNBOUNDED)

    def test_degenerate_zero_rhs(self):
        # x <= 0 forces x = 0; maximize x + y with y <= 5 -> 5
        status, value, x = maximize(
            [1, 1], [[1, 0], [0, 1]], [0, 5]
        )
        self.assertEqual(status, OPTIMAL)
        self.assertEqual(value, F(5))
        self.assertEqual(x, [F(0), F(5)])

    def test_no_constraints(self):
        status, value, x = maximize([-2, -3], [], [])
        self.assertEqual(status, OPTIMAL)
        self.assertEqual(value, F(0))
        self.assertEqual(x, [F(0), F(0)])


class TestCrossCheckAgainstBruteForce(unittest.TestCase):
    def test_random_small_lps(self):
        rng = random.Random(20261201)
        for trial in range(120):
            n = rng.randint(2, 4)
            m = rng.randint(1, 5)
            c = [rng.randint(-5, 5) for _ in range(n)]
            A = [[rng.randint(-4, 4) for _ in range(n)] for _ in range(m)]
            b = [rng.randint(-6, 10) for _ in range(m)]
            for i in range(n):  # keep the polytope bounded
                row = [0] * n
                row[i] = 1
                A.append(row)
                b.append(16)
            status, value, x = maximize(c, A, b)
            best = _brute_force(c, A, b)
            if best is None:
                self.assertEqual(
                    status, INFEASIBLE, f"trial {trial}: expected infeasible"
                )
            else:
                self.assertEqual(status, OPTIMAL, f"trial {trial}")
                self.assertEqual(value, best, f"trial {trial}: wrong optimum")
                # returned vertex must itself be feasible and attain the value
                self.assertTrue(all(v >= 0 for v in x))
                for row, bb in zip(A, b):
                    self.assertLessEqual(
                        sum(F(a) * v for a, v in zip(row, x)), F(bb)
                    )
                self.assertEqual(sum(F(cc) * v for cc, v in zip(c, x)), value)


if __name__ == "__main__":
    unittest.main()
