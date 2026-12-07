"""与独立暴力枚举器的随机/穷举交叉验证（合成小数据，离线）。"""

import random
import unittest

from pseudonym_allocator import allocate

from tests._helpers import (
    assert_optimal,
    brute_force_optimum,
    validate_solution,
)

AUTHOR_POOL = ["A", "B", "C", "D"]


class TestBruteForceCrossCheck(unittest.TestCase):
    def test_exhaustive_two_paragraphs(self):
        # 穷举两段、每段 1..3 名作者的全部组合，全部禁止对配置各抽样
        rng = random.Random(20261208)
        checked = 0
        for size0 in (1, 2, 3):
            for size1 in (1, 2, 3):
                row0 = AUTHOR_POOL[:size0]
                for _ in range(40):
                    row1 = rng.sample(AUTHOR_POOL, size1)
                    nodes0 = [(0, a) for a in row0]
                    nodes1 = [(1, a) for a in row1]
                    candidates = [
                        (u, v) for u in nodes0 for v in nodes1
                    ]
                    k = rng.randint(0, min(3, len(candidates)))
                    forbidden = rng.sample(candidates, k)
                    sol = allocate([row0, row1], forbidden_pairs=forbidden)
                    validate_solution(sol, [row0, row1], forbidden)
                    best, _ = brute_force_optimum(
                        [row0, row1], forbidden_pairs=forbidden
                    )
                    self.assertEqual(sol.total_cost, best)
                    checked += 1
        self.assertGreater(checked, 100)

    def test_random_three_paragraphs_with_links_and_weights(self):
        rng = random.Random(42)
        for _ in range(60):
            rows = [
                rng.sample(AUTHOR_POOL, rng.randint(1, 3)) for _ in range(3)
            ]
            all_nodes = [(p, a) for p, row in enumerate(rows) for a in row]
            cross = [
                (u, v)
                for u in all_nodes
                for v in all_nodes
                if u[0] < v[0]
            ]
            rng.shuffle(cross)
            known = [tuple(x) for x in cross[: rng.randint(0, 2)]]
            rest = [
                x
                for x in cross
                if tuple(x) not in {tuple(y) for y in known}
            ]
            forbidden = [tuple(x) for x in rest[: rng.randint(0, 3)]]
            weights = [rng.randint(0, 4), rng.randint(0, 4)]
            sol = allocate(
                rows,
                forbidden_pairs=forbidden,
                known_links=known,
                change_cost=weights,
            )
            if not sol.feasible:
                # 暴力器同样应判定不可行
                best, _ = brute_force_optimum(
                    rows, forbidden, known, weights
                )
                self.assertIsNone(best)
                continue
            validate_solution(sol, rows, forbidden, known, weights)
            best, _ = brute_force_optimum(rows, forbidden, known, weights)
            self.assertEqual(sol.total_cost, best)

    def test_weighted_zero_cost_behaves_like_free_renames(self):
        paragraphs = [["A", "B"], ["A", "B"], ["A", "B"]]
        forbidden = [
            ((0, "A"), (2, "A")),
            ((0, "B"), (2, "B")),
        ]
        sol = assert_optimal(
            paragraphs, forbidden_pairs=forbidden, change_cost=0
        )
        self.assertEqual(sol.total_cost, 0)
        # 零成本时 changes 仍如实记录换名动作，只是 cost 为 0
        self.assertTrue(all(c.cost == 0 for c in sol.changes))


if __name__ == "__main__":
    unittest.main()
