"""同批换号组（cochange groups）的并查集语义测试。"""

from __future__ import annotations

import unittest

from deid import Checkout, build_candidate_pool, is_structurally_valid
from deid.solver import assign_pseudonyms

from _synth import assert_valid_assignment, make_request, mini_plan


class CochangeTests(unittest.TestCase):
    def test_group_retained_together_when_all_old_mappings_valid(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"], "P3": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="P1", pseudonym=pool[2]),
                Checkout(person_id="P2", pseudonym=pool[5]),
            ),
            cochange_groups=(frozenset({"P1", "P2"}),),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.retained, frozenset({"P1", "P2"}))
        self.assertEqual(result.changed, frozenset({"P3"}))

    def test_group_switches_together_when_one_mapping_invalid(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        corrupt = pool[4][:2] + str((int(pool[4][2]) + 1) % 10) + pool[4][3:]
        self.assertFalse(is_structurally_valid(corrupt, plan))
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"], "P3": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="P1", pseudonym=corrupt),
                Checkout(person_id="P2", pseudonym=pool[5]),
            ),
            cochange_groups=(frozenset({"P1", "P2"}),),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        # P1 旧号失效 -> 整个组件必须一起换号；P3 无旧映射本来就要换。
        self.assertEqual(result.retained, frozenset())
        self.assertEqual(result.changed, frozenset({"P1", "P2", "P3"}))
        # 任何人都不得复用损坏旧号（活动签出仍阻塞）与 P2 的旧号。
        self.assertNotIn(corrupt, result.mapping.values())
        self.assertNotIn(pool[5], result.mapping.values())

    def test_overlapping_groups_union_transitively(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        corrupt = pool[6][:2] + str((int(pool[6][2]) + 1) % 10) + pool[6][3:]
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"], "P3": ["t1"], "P4": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="P1", pseudonym=pool[1]),
                Checkout(person_id="P2", pseudonym=pool[2]),
                Checkout(person_id="P3", pseudonym=corrupt),
            ),
            # {P1,P2} 与 {P2,P3} 合并为 {P1,P2,P3}；P3 失效 -> 全部换号。
            cochange_groups=(
                frozenset({"P1", "P2"}),
                frozenset({"P2", "P3"}),
            ),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.retained, frozenset())
        self.assertEqual(
            result.changed, frozenset({"P1", "P2", "P3", "P4"})
        )

    def test_unknown_person_in_group_rejected(self) -> None:
        plan = mini_plan()
        request = make_request(
            {"P1": ["t1"]},
            plan,
            cochange_groups=(frozenset({"P1", "GHOST"}),),
        )
        with self.assertRaises(ValueError):
            assign_pseudonyms(request)

    def test_lex_min_after_group_switch(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        corrupt = pool[3][:2] + str((int(pool[3][2]) + 1) % 10) + pool[3][3:]
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="P1", pseudonym=corrupt),
                Checkout(person_id="P2", pseudonym=pool[8]),
            ),
            cochange_groups=(frozenset({"P1", "P2"}),),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        # 两人都换号，按人员顺序取字典序最小的互异组合。
        self.assertEqual(result.mapping["P1"], pool[0])
        self.assertEqual(result.mapping["P2"], pool[1])


if __name__ == "__main__":
    unittest.main()
