"""同分字典序决胜的专项测试。"""

from __future__ import annotations

import unittest

from privacy_publish import solve_publish

from tests._brute import brute_force_optimal
from tests._helpers import assert_publish_invariants


class TestLexicographicTieBreak(unittest.TestCase):
    def test_genuine_tie_one_row_three_cells(self):
        # [2,2,1] 等权：发布值只能是 0/5。
        # 选一个格子向上：向上 2 的代价 +1（5-2-2=1），向上 1 的代价 +3，
        # 因此在第 1、2 格之间存在同分；行优先字典序最小应让更靠后的
        # 第 2 格（下标 1）向上 -> [0,5,0]。
        table = [[2, 2, 1]]
        result = solve_publish(table)
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.table, [[0, 5, 0]])
        expected_table, expected_obj = brute_force_optimal(table)
        self.assertEqual(result.table, expected_table)
        self.assertAlmostEqual(result.objective, expected_obj)

    def test_genuine_tie_two_by_two(self):
        # 构造两个余数相同的格子，使它们互换向上选择时费用相同。
        # 以暴力枚举的字典序最优为准，验证求解器决胜规则一致。
        table = [[2, 2], [0, 0]]
        result = solve_publish(table)
        assert_publish_invariants(self, result, table)
        expected_table, expected_obj = brute_force_optimal(table)
        self.assertEqual(result.table, expected_table)
        self.assertAlmostEqual(result.objective, expected_obj)

    def test_zero_weights_picks_all_zero_when_feasible(self):
        table = [[1, 1], [1, 1]]
        result = solve_publish(table, weights=0)
        assert_publish_invariants(self, result, table)
        # 全零发布满足所有边际（总计 0 是合法向下舍入），且字典序最小。
        self.assertEqual(result.table, [[0, 0], [0, 0]])

    def test_lex_order_row_major_not_column_major(self):
        # 3x2 表，令 (0,1) 与 (1,0) 互为同分替代：
        # 行优先字典序下 (0,1) 优先保持较小值。
        table = [[3, 3], [3, 0], [0, 0]]
        weights = [
            [1.0, 1.0],
            [1.0, 1.0],
            [1.0, 1.0],
        ]
        result = solve_publish(table, weights=weights)
        assert_publish_invariants(self, result, table)
        expected_table, expected_obj = brute_force_optimal(table, (), weights)
        self.assertEqual(result.table, expected_table)
        self.assertAlmostEqual(result.objective, expected_obj)

    def test_all_rem_equal_symmetry(self):
        # 所有非零格子余数相同：任意固定数量的向上选择同分，
        # 字典序最小意味着尽量靠后的格子向上。
        table = [[2, 2], [2, 2]]
        result = solve_publish(table)
        assert_publish_invariants(self, result, table)
        expected_table, expected_obj = brute_force_optimal(table)
        self.assertEqual(result.table, expected_table)
        self.assertAlmostEqual(result.objective, expected_obj)
        # 行优先字典序最小：若需要 k 个格子向上，应出现在展平序列末尾。
        flat = [v for row in result.table for v in row]
        ups = sum(1 for v in flat if v == 5)
        self.assertEqual(flat[: len(flat) - ups], [0] * (len(flat) - ups))
        self.assertEqual(flat[len(flat) - ups :], [5] * ups)


if __name__ == "__main__":
    unittest.main()
