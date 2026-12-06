"""随机合成数据的性质测试：与暴力枚举参考实现逐例对比。

全部数据本地合成，规模限制在 3x3 以内、单元格 0..9，使暴力枚举可行。
"""

from __future__ import annotations

import random
import unittest

from privacy_publish import InfeasibleError, solve_publish

from tests._brute import brute_force_optimal
from tests._helpers import assert_publish_invariants, objective_of


class TestRandomizedAgainstBruteForce(unittest.TestCase):
    def test_many_small_instances(self):
        rng = random.Random(20261207)
        trials = 120
        feasible_checked = 0
        infeasible_checked = 0
        for trial in range(trials):
            r = rng.randint(1, 3)
            c = rng.randint(1, 3)
            table = [[rng.randint(0, 9) for _ in range(c)] for _ in range(r)]
            # 随机挑 0~2 个禁止格
            all_cells = [(i, j) for i in range(r) for j in range(c)]
            rng.shuffle(all_cells)
            forbidden = [
                (i, j)
                for (i, j) in all_cells[: rng.randint(0, min(2, r * c))]
                if 5 * (table[i][j] // 5) == 0  # 只保留结构上可能的禁止格
            ]
            weights = [
                [rng.choice([0.0, 0.5, 1.0, 2.0, 10.0]) for _ in range(c)]
                for _ in range(r)
            ]

            expected_table, expected_obj = brute_force_optimal(
                table, forbidden, weights
            )
            with self.subTest(trial=trial, table=table, forbidden=forbidden):
                if expected_table is None:
                    # 禁止格使边际无法取到合法五倍数：求解器也必须判无解。
                    with self.assertRaises(InfeasibleError):
                        solve_publish(
                            table, forbidden=forbidden, weights=weights
                        )
                    infeasible_checked += 1
                    continue

                result = solve_publish(
                    table, forbidden=forbidden, weights=weights
                )
                assert_publish_invariants(
                    self, result, table, forbidden=forbidden
                )
                # 最优值与最优表（含行优先字典序决胜）完全一致
                self.assertEqual(result.table, expected_table)
                self.assertAlmostEqual(result.objective, expected_obj)
                # 目标值可由发布表直接重算
                self.assertAlmostEqual(
                    result.objective,
                    objective_of(table, result.table, weights),
                )
                feasible_checked += 1
        # 保证两类分支都真正执行过
        self.assertGreater(feasible_checked, 50)
        self.assertGreater(infeasible_checked, 0)

    def test_larger_instances_invariants_only(self):
        """稍大规模无法暴力枚举，只校验硬性不变量与目标值重算。"""
        rng = random.Random(424242)
        for trial in range(40):
            r = rng.randint(2, 5)
            c = rng.randint(2, 5)
            table = [
                [rng.randint(0, 49) for _ in range(c)] for _ in range(r)
            ]
            weights = [
                [rng.uniform(0.0, 5.0) for _ in range(c)] for _ in range(r)
            ]
            forbidden = []
            for i in range(r):
                for j in range(c):
                    if table[i][j] < 5 and rng.random() < 0.1:
                        forbidden.append((i, j))
            with self.subTest(trial=trial):
                result = solve_publish(
                    table, forbidden=forbidden, weights=weights
                )
                assert_publish_invariants(
                    self, result, table, forbidden=forbidden
                )
                self.assertAlmostEqual(
                    result.objective,
                    objective_of(table, result.table, weights),
                )

    def test_determinism(self):
        rng = random.Random(7)
        table = [[rng.randint(0, 9) for _ in range(3)] for _ in range(3)]
        weights = [[rng.random() for _ in range(3)] for _ in range(3)]
        first = solve_publish(table, weights=weights)
        for _ in range(3):
            again = solve_publish(table, weights=weights)
            self.assertEqual(again.table, first.table)
            self.assertEqual(again.row_marginals, first.row_marginals)
            self.assertEqual(again.column_marginals, first.column_marginals)
            self.assertEqual(again.total, first.total)
            self.assertAlmostEqual(again.objective, first.objective)


if __name__ == "__main__":
    unittest.main()
