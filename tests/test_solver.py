"""约束改写与求解器的单元测试：下界中位数公式、计数约束等价性、枚举精确性。"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from median_gate.model import lower_median_index  # noqa: E402
from median_gate.solver import (  # noqa: E402
    find_assignments,
    initial_domains,
    median_constraints,
    possible_ranks,
)
from support import brute_worlds, lower_median  # noqa: E402


class LowerMedianIndexTests(unittest.TestCase):
    def test_lower_median_index_values(self):
        # n=1 -> 0；n=2 偶数取较低（较小者）-> 0；n=3 -> 1；
        # n=4 两个中间位为下标 1、2，较低 -> 1；n=5 -> 2；n=6 -> 2。
        self.assertEqual([lower_median_index(n) for n in range(1, 9)],
                         [0, 0, 1, 1, 2, 2, 3, 3])

    def test_invalid_size(self):
        with self.assertRaises(ValueError):
            lower_median_index(0)
        with self.assertRaises(ValueError):
            lower_median_index(-2)


class MedianConstraintEquivalenceTests(unittest.TestCase):
    """两条计数约束必须与直接计算 lower-median 完全等价（随机穷举核对）。"""

    def check_case(self, n: int, domain_size: int, answer_rank: int):
        members = [f"m{i}" for i in range(n)]
        constraints = median_constraints(members, answer_rank, domain_size)
        domains = initial_domains(members, domain_size)

        # 枚举所有赋值，分别用“计数约束求解”和“直接排序取 lower median”判定。
        import itertools

        mismatch = []
        for combo in itertools.product(range(domain_size), repeat=n):
            rank_world = dict(zip(members, combo))
            # 用单位域 + find_assignments 的叶子剪枝来判定约束是否满足：
            narrowed = {p: 1 << r for p, r in rank_world.items()}
            accepted_by_constraints = bool(
                find_assignments(narrowed, constraints, limit=1)
            )
            direct = lower_median(list(combo)) == answer_rank
            if accepted_by_constraints != direct:
                mismatch.append((combo, accepted_by_constraints, direct))
        self.assertEqual(mismatch, [], f"n={n}, D={domain_size}, r={answer_rank}: {mismatch[:3]}")

    def test_all_small_shapes(self):
        for n in range(1, 7):
            for d in range(1, 5):
                for r in range(d):
                    self.check_case(n, d, r)


class SolverExactnessTests(unittest.TestCase):
    def test_enumeration_matches_brute_force(self):
        persons = ["a", "b", "c"]
        domain = [0, 1, 2]
        groups = {"g": ("a", "b", "c")}
        # 一条 n=4? 这里 3 人中位数=1；再加重叠约束。
        queries = [("g", 1)]
        constraints = []
        for gid, answer in queries:
            rank = domain.index(answer)
            constraints.extend(median_constraints(groups[gid], rank, len(domain)))

        rank_solutions = find_assignments(
            initial_domains(persons, len(domain)), constraints
        )
        # 3 人、域 {0,1,2}、中位数=1：
        # 不含 2 时为 (1,1,1) 或恰一个 0 两个 1（4 个）；
        # 含一个 2 时，另两个取自 {0,1} 且不能同为 0，共 3 个位置 * 3 种搭配 = 9；
        # 合计 13 个。
        self.assertEqual(len(rank_solutions), 13)

        value_worlds = [
            {p: domain[r] for p, r in sol.items()} for sol in rank_solutions
        ]
        oracle = brute_worlds(persons, domain, groups, queries)
        self.assertEqual(
            sorted(map(repr, value_worlds)), sorted(map(repr, oracle))
        )

    def test_possible_ranks_exact_with_overlap(self):
        persons = ["a", "b", "c", "d"]
        domain_size = 3
        groups = {
            "bc": ("b", "c"),
            "cd": ("c", "d"),
            "abcd": ("a", "b", "c", "d"),
        }
        answers = {"bc": 0, "cd": 0, "abcd": 1}
        constraints = []
        for gid, ans in answers.items():
            constraints.extend(
                median_constraints(groups[gid], ans, domain_size)
            )
        domains = initial_domains(persons, domain_size)
        for p in persons:
            ranks = possible_ranks(p, domains, constraints)
            # 与穷举世界对照
            worlds = brute_worlds(
                persons, list(range(domain_size)), groups, list(answers.items())
            )
            expected = {w[p] for w in worlds}
            self.assertEqual(ranks, frozenset(expected))

    def test_canonical_order_is_lexicographic(self):
        persons = ["a", "b"]
        domain_size = 3
        # n=2 lower median = min；答案 1 => min(a,b)=1
        constraints = median_constraints(("a", "b"), 1, domain_size)
        sols = find_assignments(
            initial_domains(persons, domain_size), constraints, order=persons
        )
        pairs = [(s["a"], s["b"]) for s in sols]
        # min=1 的有序对，按 (a,b) 字典序：(1,1),(1,2),(2,1)
        self.assertEqual(pairs, [(1, 1), (1, 2), (2, 1)])
        first_two = find_assignments(
            initial_domains(persons, domain_size),
            constraints,
            order=persons,
            limit=2,
        )
        self.assertEqual([(s["a"], s["b"]) for s in first_two], [(1, 1), (1, 2)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
