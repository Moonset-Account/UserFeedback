"""强约束核定测试：验证必然发生 / 必然未发生的区分能力。"""

import unittest
from itertools import combinations, permutations

from forensics import (
    Case,
    SourceGroup,
    at_least_k_before,
    exactly_one,
    order_pair,
)


def independent_enumeration(case):
    """独立于库实现的可行场景枚举，用于交叉核对核定结论。"""
    feasible = []
    for size in range(len(case.events) + 1):
        for subset in combinations(case.events, size):
            for perm in permutations(subset):
                pos = {e: i for i, e in enumerate(perm)}
                hard_ok = all(
                    not (u in pos and v in pos) or pos[u] < pos[v]
                    for u, v in case.hard_edges
                )
                if not hard_ok:
                    continue
                violated = set()
                for g in case.groups:
                    if not all(
                        s.satisfied_by(pos) for s in g.statements
                    ):
                        violated.add(g.group_id)
                if len(violated) <= 1:
                    feasible.append(perm)
    return feasible


class ForcedOutcomeTest(unittest.TestCase):
    def test_classification_matches_independent_enumeration(self):
        g1 = SourceGroup("g1", [exactly_one(["A"])])
        g2 = SourceGroup(
            "g2",
            [
                exactly_one(["B", "C"]),
                at_least_k_before(1, "B", ["A"]),
            ],
        )
        g3 = SourceGroup("g3", [order_pair("A", "C")])
        case = Case(
            events=("A", "B", "C"),
            hard_edges=[("A", "B")],
            groups=[g1, g2, g3],
        )
        result = case.analyze()
        self.assertEqual(result.status, "ok")

        feasible = independent_enumeration(case)
        must_occur = set(case.events)
        must_absent = set(case.events)
        for perm in feasible:
            must_occur &= set(perm)
            must_absent -= set(perm)

        self.assertEqual(result.feasible_scenarios, len(feasible))
        self.assertEqual(set(result.necessary_occurred), must_occur)
        self.assertEqual(set(result.necessary_absent), must_absent)
        self.assertEqual(
            set(result.undetermined),
            set(case.events) - must_occur - must_absent,
        )

    def test_hard_edges_can_make_statements_unsatisfiable(self):
        # 硬链 A->D->E。g1 要求 D 之前至少完成清单 [A, E] 中的 2 项，
        # 但 E 硬性在 D 之后，D 之前至多只有 A，该陈述恒假。
        g1 = SourceGroup(
            "g1", [at_least_k_before(2, "D", ["A", "E"])]
        )
        g2 = SourceGroup("g2", [exactly_one(["B"])])
        case = Case(
            events=("A", "B", "D", "E"),
            hard_edges=[("A", "D"), ("D", "E")],
            groups=[g1, g2],
        )
        result = case.analyze()
        self.assertEqual(result.status, "evidence_contradiction")
        self.assertEqual(len(result.unsatisfiable_statements), 1)
        stmt = result.unsatisfiable_statements[0]
        self.assertEqual(stmt.kind, "at_least_k_before")
        self.assertEqual(stmt.target, "D")
        # 证据矛盾时不输出核定分类。
        self.assertEqual(set(result.undetermined), set())

    def test_cross_group_violation_matches_independent_enumeration(self):
        # g1、g2 方向互斥；g3 独立。含 A、D 的全序恰好违反其中一组，
        # 仍属可行（单组不可靠）；库的分类必须与独立枚举完全一致。
        g1 = SourceGroup("g1", [order_pair("A", "D")])
        g2 = SourceGroup("g2", [order_pair("D", "A")])
        g3 = SourceGroup("g3", [exactly_one(["B"])])
        case = Case(
            events=("A", "B", "D"),
            hard_edges=(),
            groups=[g1, g2, g3],
        )
        result = case.analyze()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.unsatisfiable_statements, ())

        feasible = independent_enumeration(case)
        self.assertEqual(result.feasible_scenarios, len(feasible))

        must_occur = set(case.events)
        must_absent = set(case.events)
        for perm in feasible:
            must_occur &= set(perm)
            must_absent -= set(perm)
        self.assertEqual(set(result.necessary_occurred), must_occur)
        self.assertEqual(set(result.necessary_absent), must_absent)
        self.assertEqual(
            set(result.undetermined),
            set(case.events) - must_occur - must_absent,
        )
        # g1、g2 都可能是唯一不可靠组，g3 也可能（B 缺席时）。
        self.assertEqual(
            set(result.possible_unreliable), {"g1", "g2", "g3"}
        )

    def test_forced_occurred_with_singleton_exactly_one_plus_corollary(self):
        # g1: exactly_one([A]) —— A 缺席即违反 g1；
        # g2: exactly_one([B]) 且 order_pair(A, B) —— B 缺席违反 g2；
        # g3: at_least_k_before(1, B, [A]) —— B 发生而 A 缺席时违反 g3。
        # 于是：
        #   A 缺席的场景必违反 g1；若 B 同时发生还违反 g3，
        #   若 B 缺席则违反 g2，无论如何都至少违反两组 -> 不可行。
        # 故 A 必然发生。B 本身仍可缺席（仅违反 g2 一组），为未定。
        g1 = SourceGroup("g1", [exactly_one(["A"])])
        g2 = SourceGroup(
            "g2", [exactly_one(["B"]), order_pair("A", "B")]
        )
        g3 = SourceGroup(
            "g3", [at_least_k_before(1, "B", ["A"])]
        )
        case = Case(events=("A", "B"), hard_edges=(), groups=[g1, g2, g3])
        result = case.analyze()
        self.assertEqual(result.status, "ok")
        self.assertIn("A", result.necessary_occurred)
        self.assertNotIn("B", result.necessary_occurred)
        feasible = independent_enumeration(case)
        self.assertEqual(result.feasible_scenarios, len(feasible))
        for perm in feasible:
            self.assertIn("A", perm)


if __name__ == "__main__":
    unittest.main()
