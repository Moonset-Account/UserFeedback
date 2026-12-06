"""正常场景测试：基础舍入、边际守恒、权重与禁止格。"""

from __future__ import annotations

import unittest

from privacy_publish import InfeasibleError, Lock, solve_publish

from tests._brute import brute_force_optimal
from tests._helpers import assert_publish_invariants, objective_of


class TestBasicPublishing(unittest.TestCase):
    def test_single_cell_rounds_down_or_up_with_marginals(self):
        # 1x1：原值 3，可发布 0（误差 3）或 5（误差 2），等权下向上更优。
        result = solve_publish([[3]])
        assert_publish_invariants(self, result, [[3]])
        self.assertEqual(result.table, [[5]])
        self.assertEqual(result.row_marginals, [5])
        self.assertEqual(result.column_marginals, [5])
        self.assertEqual(result.total, 5)
        self.assertEqual(result.objective, 2.0)

    def test_single_cell_round_down_when_remainder_small(self):
        # 原值 2：向下到 0 误差 2，向上到 5 误差 3，取向下。
        result = solve_publish([[2]])
        assert_publish_invariants(self, result, [[2]])
        self.assertEqual(result.table, [[0]])
        self.assertEqual(result.objective, 2.0)

    def test_single_cell_exact_multiple_fixed(self):
        result = solve_publish([[10]])
        assert_publish_invariants(self, result, [[10]])
        self.assertEqual(result.table, [[10]])
        self.assertEqual(result.objective, 0.0)

    def test_two_by_two_handcrafted(self):
        table = [[1, 2], [3, 4]]
        result = solve_publish(table)
        assert_publish_invariants(self, result, table)
        # 手算最优：[[0,0],[5,5]]，误差 1+2+2+1=6
        self.assertEqual(result.table, [[0, 0], [5, 5]])
        self.assertAlmostEqual(result.objective, 6.0)

    def test_all_multiples_of_five_unchanged(self):
        table = [[5, 10], [0, 15]]
        result = solve_publish(table)
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.table, [[5, 10], [0, 15]])
        self.assertEqual(result.row_marginals, [15, 15])
        self.assertEqual(result.column_marginals, [5, 25])
        self.assertEqual(result.total, 30)
        self.assertEqual(result.objective, 0.0)

    def test_zeros_table(self):
        table = [[0, 0], [0, 0]]
        result = solve_publish(table)
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.table, [[0, 0], [0, 0]])
        self.assertEqual(result.total, 0)

    def test_weights_steer_rounding(self):
        # 行 [4,4]，锁定行边际为 5，强制恰好一个格子向上、另一个向下。
        # 两种发布 [5,0] 与 [0,5] 的等权误差相同；权重决定哪个格子向上。
        table = [[4, 4]]
        lock = [Lock.row(0, 5)]

        # 第二个格子权重高：优先让它向上（误差从 4 降为 1），得到 [0,5]。
        weights = [[1.0, 100.0]]
        result = solve_publish(table, weights=weights, locks=lock)
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.table, [[0, 5]])
        self.assertAlmostEqual(
            result.objective, objective_of(table, result.table, weights)
        )

        # 第一个格子权重高：它向上，得到 [5,0]。
        weights2 = [[100.0, 1.0]]
        result2 = solve_publish(table, weights=weights2, locks=lock)
        assert_publish_invariants(self, result2, table)
        self.assertEqual(result2.table, [[5, 0]])

    def test_scalar_and_default_weights(self):
        table = [[1, 2], [3, 4]]
        r1 = solve_publish(table)
        r2 = solve_publish(table, weights=1)
        r3 = solve_publish(table, weights=[[1] * 2 for _ in range(2)])
        self.assertEqual(r1.table, r2.table)
        self.assertEqual(r2.table, r3.table)
        self.assertAlmostEqual(r1.objective, r2.objective)

    def test_zero_weights_lex_order_wins(self):
        # 权重全 0 时所有可行解同分，应取行优先字典序最小。
        table = [[1, 1], [1, 1]]
        result = solve_publish(table, weights=0)
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.table, [[0, 0], [0, 0]])


class TestForbiddenCells(unittest.TestCase):
    def test_forbidden_small_value_publishes_zero(self):
        table = [[1, 2], [3, 4]]
        result = solve_publish(table, forbidden=[(0, 0)])
        assert_publish_invariants(self, result, table, forbidden=[(0, 0)])
        self.assertEqual(result.table[0][0], 0)

    def test_forbidden_multiple_forbidden(self):
        table = [[1, 2], [3, 4]]
        result = solve_publish(
            table, forbidden=[(0, 0), (1, 1)], weights=1
        )
        assert_publish_invariants(
            self, result, table, forbidden=[(0, 0), (1, 1)]
        )
        self.assertEqual(result.table[0][0], 0)
        self.assertEqual(result.table[1][1], 0)

    def test_forbidden_value_five_or_more_infeasible(self):
        with self.assertRaises(InfeasibleError):
            solve_publish([[5, 2], [3, 4]], forbidden=[(0, 0)])
        with self.assertRaises(InfeasibleError):
            solve_publish([[7]], forbidden=[(0, 0)])

    def test_forbidden_zero_value_is_fine(self):
        result = solve_publish([[0, 1]], forbidden=[(0, 0)])
        assert_publish_invariants(self, result, [[0, 1]], forbidden=[(0, 0)])
        self.assertEqual(result.table[0][0], 0)


class TestMatchBruteForce(unittest.TestCase):
    def test_handcrafted_matches_brute_force(self):
        cases = [
            ([[1, 2], [3, 4]], []),
            ([[3, 2]], []),
            ([[1, 2], [3, 4]], [(0, 0)]),
            ([[4, 4], [4, 4]], [(1, 1)]),
            ([[0, 5], [10, 3]], []),
        ]
        weights = [[1.0, 1.0], [1.0, 1.0]]
        for table, forbidden in cases:
            with self.subTest(table=table, forbidden=forbidden):
                w = [row[:] for row in weights[: len(table)]]
                w = [row[: len(table[0])] for row in w]
                result = solve_publish(
                    table, forbidden=forbidden, weights=w
                )
                expected_table, expected_obj = brute_force_optimal(
                    table, forbidden, w
                )
                self.assertIsNotNone(expected_table)
                self.assertEqual(result.table, expected_table)
                self.assertAlmostEqual(result.objective, expected_obj)


if __name__ == "__main__":
    unittest.main()
