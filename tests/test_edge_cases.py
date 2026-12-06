"""边界条件与输入校验测试。"""

from __future__ import annotations

import unittest

from privacy_publish import InfeasibleError, Lock, solve_publish

from tests._helpers import assert_publish_invariants


class TestEdgeCases(unittest.TestCase):
    def test_one_by_one_variants(self):
        for x in range(0, 12):
            with self.subTest(x=x):
                result = solve_publish([[x]])
                assert_publish_invariants(self, result, [[x]])
                base = 5 * (x // 5)
                if x % 5 == 0:
                    self.assertEqual(result.table, [[x]])
                else:
                    down_cost = x - base            # 向下到 base 的误差
                    up_cost = base + 5 - x           # 向上到 base+5 的误差
                    expected = base if down_cost <= up_cost else base + 5
                    self.assertEqual(result.table, [[expected]])

    def test_single_row_and_single_column(self):
        row_table = [[1, 2, 3, 4]]
        result = solve_publish(row_table)
        assert_publish_invariants(self, result, row_table)
        self.assertEqual(len(result.column_marginals), 4)

        col_table = [[1], [2], [3], [4]]
        result = solve_publish(col_table)
        assert_publish_invariants(self, result, col_table)
        self.assertEqual(len(result.row_marginals), 4)

    def test_large_values(self):
        table = [[123, 456], [789, 1000]]
        result = solve_publish(table)
        assert_publish_invariants(self, result, table)
        for i in range(2):
            for j in range(2):
                x = table[i][j]
                base = 5 * (x // 5)
                self.assertIn(result.table[i][j], (base, base + 5))

    def test_all_forbidden_feasible_when_small(self):
        # 所有原值之和小于 5 时，全零发布的各边际都是合法向下舍入，可行。
        table = [[1, 1], [1, 1]]
        forbidden = [(0, 0), (0, 1), (1, 0), (1, 1)]
        result = solve_publish(table, forbidden=forbidden)
        assert_publish_invariants(
            self, result, table, forbidden=forbidden
        )
        self.assertEqual(result.table, [[0, 0], [0, 0]])
        self.assertEqual(result.total, 0)

    def test_all_forbidden_infeasible_when_marginal_cannot_round(self):
        # 全部禁止格强制全零，但某行原边际 >=5，0 不是其合法五倍数舍入。
        table = [[1, 2], [3, 4]]
        forbidden = [(0, 0), (0, 1), (1, 0), (1, 1)]
        with self.assertRaises(InfeasibleError):
            solve_publish(table, forbidden=forbidden)

    def test_forbidden_mixed_with_large_value_infeasible(self):
        table = [[1, 5], [3, 4]]
        with self.assertRaises(InfeasibleError):
            solve_publish(table, forbidden=[(0, 1)])

    def test_exact_five_forbidden_always_infeasible(self):
        for x in (5, 10, 15, 100):
            with self.subTest(x=x):
                with self.assertRaises(InfeasibleError):
                    solve_publish([[x]], forbidden=[(0, 0)])


class TestInputValidation(unittest.TestCase):
    def test_non_rectangular_table_rejected(self):
        with self.assertRaises(ValueError):
            solve_publish([[1, 2], [3]])

    def test_empty_table_rejected(self):
        with self.assertRaises(ValueError):
            solve_publish([])
        with self.assertRaises(ValueError):
            solve_publish([[]])

    def test_negative_and_non_integer_rejected(self):
        with self.assertRaises(ValueError):
            solve_publish([[-1, 2]])
        with self.assertRaises(ValueError):
            solve_publish([[1.5, 2]])
        with self.assertRaises(ValueError):
            solve_publish([["1", 2]])

    def test_bool_rejected_as_cell_value(self):
        with self.assertRaises(ValueError):
            solve_publish([[True, 2]])

    def test_weights_shape_mismatch(self):
        with self.assertRaises(ValueError):
            solve_publish([[1, 2]], weights=[[1.0]])

    def test_negative_weights_rejected(self):
        with self.assertRaises(ValueError):
            solve_publish([[1, 2]], weights=[[-1.0, 1.0]])

    def test_forbidden_out_of_range(self):
        with self.assertRaises(ValueError):
            solve_publish([[1, 2]], forbidden=[(0, 5)])
        with self.assertRaises(ValueError):
            solve_publish([[1, 2]], forbidden=[(2, 0)])

    def test_lock_out_of_range(self):
        with self.assertRaises(ValueError):
            solve_publish([[1, 2]], locks=[Lock.cell(0, 9, 0)])
        with self.assertRaises(ValueError):
            solve_publish([[1, 2]], locks=[Lock.row(5, 0)])
        with self.assertRaises(ValueError):
            solve_publish([[1, 2]], locks=[Lock.column(5, 0)])

    def test_unknown_lock_kind(self):
        with self.assertRaises(ValueError):
            solve_publish([[1]], locks=[{"kind": "nope", "value": 0}])

    def test_unknown_lock_shorthand(self):
        with self.assertRaises(ValueError):
            solve_publish([[1]], locks=[("nope", 0)])


if __name__ == "__main__":
    unittest.main()
