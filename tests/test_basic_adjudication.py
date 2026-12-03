"""正常核定场景测试：三类陈述的组合、交错时序、重算。"""

import unittest

from forensics import (
    AnalysisResult,
    Case,
    SourceGroup,
    at_least_k_before,
    exactly_one,
    order_pair,
    OK,
)


def positions(permutation):
    return {event: i for i, event in enumerate(permutation)}


class BasicAdjudicationTest(unittest.TestCase):
    def build_case(self):
        # 硬性记录：A 先于 B
        g1 = SourceGroup(
            "介质一",
            [
                exactly_one(["C", "D"]),
                at_least_k_before(1, "B", ["A"]),
            ],
        )
        g2 = SourceGroup(
            "介质二",
            [order_pair("B", "C")],
        )
        g3 = SourceGroup(
            "介质三",
            [order_pair("A", "C")],
        )
        return Case(
            events=("A", "B", "C", "D"),
            hard_edges=[("A", "B")],
            groups=[g1, g2, g3],
        )

    def test_classification(self):
        result = self.build_case().analyze()
        self.assertEqual(result.status, OK)
        # 空场景（什么都没发生）违反 exactly_one(C, D)，但可由
        # “介质一是唯一不可靠组”容纳，因此没有事件必然发生或必然
        # 不发生，四个事件全部未定。
        self.assertEqual(set(result.necessary_occurred), set())
        self.assertEqual(set(result.necessary_absent), set())
        self.assertEqual(
            set(result.undetermined), {"A", "B", "C", "D"}
        )
        # 存在 C 发生、D 不发生且各时序全部满足的场景，全部可靠可行。
        self.assertTrue(result.all_reliable_feasible)
        self.assertEqual(result.min_unreliable, 0)
        self.assertGreater(result.feasible_scenarios, 0)

    def test_each_group_can_be_the_single_unreliable_one(self):
        case = self.build_case()
        result = case.analyze()
        self.assertEqual(
            set(result.possible_unreliable), {"介质一", "介质二", "介质三"}
        )

        group_stmts = {
            gid: [stmt for g in case.groups if g.group_id == gid for stmt in g.statements]
            for gid in ("介质一", "介质二", "介质三")
        }

        for gid in ("介质一", "介质二", "介质三"):
            witness = result.witnesses[f"unreliable:{gid}"]
            pos = positions(witness["permutation"])
            # 见证中：被标记组至少一条陈述被违反……
            self.assertFalse(
                all(s.satisfied_by(pos) for s in group_stmts[gid]),
                f"{gid} 的见证应当违反该组陈述",
            )
            # ……其余组的陈述全部成立。
            for other_gid, stmts in group_stmts.items():
                if other_gid == gid:
                    continue
                self.assertTrue(
                    all(s.satisfied_by(pos) for s in stmts),
                    f"{gid} 的见证不应违反 {other_gid}",
                )
            # 见证同时满足硬性记录（只检查见证中实际发生的事件）。
            for earlier, later in case.hard_edges:
                if earlier in pos and later in pos:
                    self.assertLess(pos[earlier], pos[later])

    def test_interleavings_are_enumerated(self):
        # 无硬性边，三组约束下 B 与 C 可交错；
        # 至少应同时枚举到 A,B,C 与 A,C,B 两类全序。
        g1 = SourceGroup("g1", [exactly_one(["D", "E"])])
        g2 = SourceGroup("g2", [order_pair("A", "B")])
        g3 = SourceGroup("g3", [order_pair("A", "C")])
        case = Case(
            events=("A", "B", "C", "D", "E"),
            hard_edges=(),
            groups=[g1, g2, g3],
        )
        result = case.analyze()
        self.assertEqual(result.status, OK)
        perms = [
            tuple(w["permutation"])
            for key, w in result.witnesses.items()
            if key.startswith("unreliable:")
        ]
        # 收集全部可行全序（重新独立枚举一遍做交叉验证）
        all_perms = set()
        for size in range(len(case.events) + 1):
            from itertools import combinations, permutations

            for subset in combinations(case.events, size):
                for perm in permutations(subset):
                    pos = positions(perm)
                    violated = set()
                    for g in case.groups:
                        if not all(s.satisfied_by(pos) for s in g.statements):
                            violated.add(g.group_id)
                    if len(violated) <= 1:
                        all_perms.add(perm)
        self.assertIn(("A", "B", "C"), all_perms)
        self.assertIn(("A", "C", "B"), all_perms)
        # 库统计的可行场景数必须与独立枚举一致。
        self.assertEqual(result.feasible_scenarios, len(all_perms))
        # 见证全序本身也必须在可行集合内。
        for perm in perms:
            self.assertIn(perm, all_perms)

    def test_recompute_after_trusted_timing(self):
        case = self.build_case()
        # 新增可信时序 C 先于 D。
        updated = case.with_trusted_order("C", "D")
        # 原案例不被修改。
        self.assertNotIn(("C", "D"), case.hard_edges)
        self.assertIn(("C", "D"), updated.hard_edges)

        result = updated.analyze()
        self.assertEqual(result.status, OK)
        # 空场景仍可行（由介质一作为唯一不可靠组容纳），
        # 故无必然发生/必然未发生事件，四事件均未定。
        self.assertEqual(set(result.necessary_occurred), set())
        self.assertEqual(set(result.necessary_absent), set())
        self.assertEqual(
            set(result.undetermined), {"A", "B", "C", "D"}
        )
        # 新硬序 C->D 收窄了可行空间：介质二、介质三原本就可能
        # 不可靠；介质一在空场景中仍可作为唯一不可靠组，因此三个组
        # 都仍在可能名单内，但可行场景数应比原案例更少。
        original = case.analyze()
        self.assertEqual(
            set(result.possible_unreliable),
            {"介质一", "介质二", "介质三"},
        )
        self.assertLess(
            result.feasible_scenarios, original.feasible_scenarios
        )
        # 全部可靠的场景依旧存在（C 发生、D 不发生）。
        self.assertTrue(result.all_reliable_feasible)

    def test_result_is_dataclass_with_frozen_sets(self):
        from dataclasses import FrozenInstanceError

        result = self.build_case().analyze()
        self.assertIsInstance(result, AnalysisResult)
        with self.assertRaises(FrozenInstanceError):
            result.status = "tampered"  # type: ignore[misc]
        # 集合字段均为不可变 frozenset。
        self.assertIsInstance(result.undetermined, frozenset)
        with self.assertRaises(AttributeError):
            result.undetermined.add("X")  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
