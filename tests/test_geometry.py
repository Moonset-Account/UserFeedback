"""geometry 模块测试：精确有理数投影 + 独立参考实现交叉验证。"""

import itertools
import random
import unittest
from fractions import Fraction

from coordinator.geometry import (
    InfeasibleConstraints,
    _dot,
    _solve_linear_system,
    is_feasible,
    project_halfspaces,
    span_coefficients,
    squared_projection_distance,
    to_rational,
)


def reference_project(base, weights, bounds):
    """独立参考求解器：显式投影到活动约束定义的仿射子空间。

    与生产代码的 KKT 块消元不同，这里对每个活动子集走法方程路线：
      1. 解 Gram 系统 (A_W A_W^T) lambda = b_W - A_W z；
      2. 仿射投影 x = z + A_W^T lambda；
      3. 校验 lambda >= 0 且 x 满足全部半空间，取距离最小者。
    枚举不到可行点即不可行。返回 (可行?, 投影点, 距离平方)。
    """
    z = [to_rational(v) for v in base]
    a = [[to_rational(v) for v in row] for row in weights]
    b = [to_rational(v) for v in bounds]
    dim = len(z)
    best = None

    for size in range(len(a) + 1):
        for subset in itertools.combinations(range(len(a)), size):
            gram = [
                [
                    sum(a[p][i] * a[q][i] for i in range(dim))
                    for q in subset
                ]
                for p in subset
            ]
            rhs = [
                b[j] - sum(a[j][i] * z[i] for i in range(dim))
                for j in subset
            ]
            lambdas = _solve_linear_system(gram, rhs)
            if lambdas is None:
                continue  # 活动法向量线性相关
            if any(lam < 0 for lam in lambdas):
                continue
            x = z[:]
            for lam, j in zip(lambdas, subset):
                x = [xi + lam * a[j][i] for i, xi in enumerate(x)]
            if any(_dot(a[j], x) < b[j] for j in range(len(a))):
                continue
            dist_sq = sum(
                (xi - zi) * (xi - zi) for xi, zi in zip(x, z)
            )
            if best is None or dist_sq < best[1]:
                best = (x, dist_sq)
    if best is None:
        return False, None, None
    return True, best[0], best[1]


class RationalConversionTests(unittest.TestCase):
    def test_to_rational_supports_int_fraction_string(self):
        self.assertEqual(to_rational(3), Fraction(3))
        self.assertEqual(to_rational("2/7"), Fraction(2, 7))
        self.assertEqual(to_rational(Fraction(1, 2)), Fraction(1, 2))

    def test_to_rational_rejects_bool(self):
        with self.assertRaises(TypeError):
            to_rational(True)


class LinearAlgebraTests(unittest.TestCase):
    def test_square_solve(self):
        matrix = [[Fraction(2), Fraction(1)], [Fraction(1), Fraction(-1)]]
        self.assertEqual(
            _solve_linear_system(matrix, [Fraction(1), Fraction(-2)]),
            [Fraction(-1, 3), Fraction(5, 3)],
        )

    def test_singular_returns_none(self):
        matrix = [[Fraction(1), Fraction(2)], [Fraction(2), Fraction(4)]]
        self.assertIsNone(
            _solve_linear_system(matrix, [Fraction(1), Fraction(3)])
        )

    def test_span_coefficients(self):
        rows = [[Fraction(1), Fraction(0), Fraction(2)], [Fraction(0),
                                                           Fraction(1),
                                                           Fraction(-1)]]
        coeffs = span_coefficients(rows, [Fraction(2), Fraction(-3),
                                          Fraction(7)])
        self.assertIsNotNone(coeffs)
        self.assertEqual(
            [coeffs[0] * rows[0][i] + coeffs[1] * rows[1][i] for i in range(3)],
            [Fraction(2), Fraction(-3), Fraction(7)],
        )

    def test_not_in_span(self):
        self.assertIsNone(
            span_coefficients([[Fraction(1), Fraction(0)]],
                              [Fraction(0), Fraction(1)])
        )
        self.assertEqual(span_coefficients([], [Fraction(0), Fraction(0)]), [])
        self.assertIsNone(span_coefficients([], [Fraction(0), Fraction(1)]))


class ExactProjectionTests(unittest.TestCase):
    def test_no_constraints_returns_base(self):
        self.assertEqual(
            project_halfspaces([1, -2, "1/3"], [], []),
            [Fraction(1), Fraction(-2), Fraction(1, 3)],
        )

    def test_degenerate_full_span_instance_regression(self):
        # 满维活动集 + 相关被违反约束的退化实例（曾使迭代式活动集法循环）。
        base = [1, 3, 3]
        weights = [
            [1, 2, 0], [-2, -1, 2], [-3, 1, 2], [1, -3, 1], [3, 0, -2],
        ]
        bounds = [4, 3, 4, 2, 4]
        x = project_halfspaces(base, weights, bounds)
        self.assertEqual(x, [Fraction(15), Fraction(8), Fraction(41, 2)])
        for row, bound in zip(weights, bounds):
            self.assertGreaterEqual(_dot(row, x), to_rational(bound))
        ok, ref_x, ref_dist = reference_project(base, weights, bounds)
        self.assertTrue(ok)
        self.assertEqual(x, ref_x)
        self.assertEqual(
            squared_projection_distance(base, weights, bounds), ref_dist
        )

    def test_already_feasible_is_identity(self):
        x = project_halfspaces([5], [[1]], [3])
        self.assertEqual(x, [Fraction(5)])
        self.assertEqual(squared_projection_distance([5], [[1]], [3]),
                         Fraction(0))

    def test_single_halfspace_exact(self):
        # 基准 0 投影到 x >= 3：解为 3，距离平方 9。
        self.assertEqual(project_halfspaces([0], [[1]], [3]), [Fraction(3)])
        self.assertEqual(
            squared_projection_distance([0], [[1]], [3]), Fraction(9)
        )
        # 有理数法向量：(1/2)x >= 1 即 x >= 2，基准 0 投到 2。
        self.assertEqual(
            project_halfspaces([0], [["1/2"]], [1]), [Fraction(2)]
        )

    def test_two_halfspaces_joint_solution_exact(self):
        # C1: x+y >= 3；C2: -2x-y >= 1；基准原点。
        x = project_halfspaces([0, 0], [[1, 1], [-2, -1]], [3, 1])
        self.assertEqual(x, [Fraction(-4), Fraction(7)])
        self.assertEqual(
            squared_projection_distance([0, 0], [[1, 1], [-2, -1]], [3, 1]),
            Fraction(65),
        )
        self.assertTrue(_dot([1, 1], x) >= 3)
        self.assertTrue(_dot([-2, -1], x) >= 1)

    def test_box_like_constraints(self):
        # -1 <= x_i <= 1，基准 (3, -3) => 投影 (1, -1)。
        weights = [[1, 0], [-1, 0], [0, 1], [0, -1]]
        bounds = [-1, -1, -1, -1]
        x = project_halfspaces([3, -3], weights, bounds)
        self.assertEqual(x, [Fraction(1), Fraction(-1)])

    def test_infeasible_parallel_opposed(self):
        with self.assertRaises(InfeasibleConstraints):
            project_halfspaces([0], [[1], [-1]], [2, 1])
        self.assertFalse(is_feasible([[1], [-1]], [2, 1], 1))
        self.assertTrue(is_feasible([[1], [-1]], [2, -3], 1))

    def test_infeasible_three_way(self):
        # x+y >= 3、x <= 0、y <= 0 联合不可行。
        weights = [[1, 1], [-1, 0], [0, -1]]
        bounds = [3, 0, 0]
        with self.assertRaises(InfeasibleConstraints):
            project_halfspaces([0, 0], weights, bounds)
        self.assertFalse(is_feasible(weights, bounds, 2))

    def test_dimension_mismatch_raises(self):
        with self.assertRaises(ValueError):
            project_halfspaces([0, 0], [[1]], [1])
        with self.assertRaises(ValueError):
            project_halfspaces([0, 0], [[1, 0]], [1, 2])


class ReferenceCrossCheckTests(unittest.TestCase):
    """对随机小型有理实例，与独立仿射投影参考实现逐实例比对。"""

    def test_random_instances_match_reference(self):
        rng = random.Random(20261208)
        feasible_count = 0
        infeasible_count = 0
        for _ in range(80):
            dim = rng.randint(1, 4)
            m = rng.randint(0, 6)
            base = [rng.randint(-4, 4) for _ in range(dim)]
            weights = [
                [rng.randint(-3, 3) for _ in range(dim)] for _ in range(m)
            ]
            bounds = [rng.randint(-4, 4) for _ in range(m)]
            ok, bf_x, bf_dist_sq = reference_project(base, weights, bounds)
            if ok:
                feasible_count += 1
                x = project_halfspaces(base, weights, bounds)
                self.assertEqual(x, bf_x)
                self.assertEqual(
                    squared_projection_distance(base, weights, bounds),
                    bf_dist_sq,
                )
                for row, bound in zip(weights, bounds):
                    self.assertGreaterEqual(_dot(row, x), to_rational(bound))
            else:
                infeasible_count += 1
                with self.assertRaises(InfeasibleConstraints):
                    project_halfspaces(base, weights, bounds)
                self.assertFalse(is_feasible(weights, bounds, dim))
        # 固定种子下两类情形都应确实出现，否则测试没有覆盖到分支。
        self.assertGreater(feasible_count, 30)
        self.assertGreater(infeasible_count, 5)

    def test_box_instances_match_reference(self):
        rng = random.Random(77)
        for _ in range(25):
            dim = rng.randint(1, 3)
            base = [rng.randint(-5, 5) for _ in range(dim)]
            weights, bounds = [], []
            for i in range(dim):
                cap = rng.randint(0, 3)
                row_pos = [Fraction(1 if j == i else 0) for j in range(dim)]
                row_neg = [Fraction(-1 if j == i else 0) for j in range(dim)]
                weights.extend([row_pos, row_neg])
                bounds.extend([-cap, -cap])
            ok, bf_x, _ = reference_project(base, weights, bounds)
            self.assertTrue(ok)
            self.assertEqual(project_halfspaces(base, weights, bounds), bf_x)


if __name__ == "__main__":
    unittest.main()
