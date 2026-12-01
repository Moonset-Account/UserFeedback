"""旧映射保留与“最小化换号人数”优化目标的测试。"""

from __future__ import annotations

import unittest

from deid import Checkout, build_candidate_pool, is_structurally_valid
from deid.solver import assign_pseudonyms

from _synth import assert_valid_assignment, make_request, mini_plan


class RetentionTests(unittest.TestCase):
    def test_valid_old_mappings_are_retained(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        old_p1, old_p2 = pool[5], pool[8]
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"], "P3": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="P1", pseudonym=old_p1),
                Checkout(person_id="P2", pseudonym=old_p2),
            ),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.retained, frozenset({"P1", "P2"}))
        self.assertEqual(result.changed, frozenset({"P3"}))
        self.assertEqual(result.changed_count, 1)
        self.assertEqual(result.mapping["P1"], old_p1)
        self.assertEqual(result.mapping["P2"], old_p2)
        self.assertNotIn(result.mapping["P3"], {old_p1, old_p2})

    def test_invalid_old_mapping_cannot_be_retained_and_is_not_reused(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        valid_old = pool[3]
        corrupt = valid_old[:2] + str((int(valid_old[2]) + 1) % 10) + valid_old[3]
        self.assertFalse(is_structurally_valid(corrupt, plan))
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="P1", pseudonym=corrupt),
                Checkout(person_id="P2", pseudonym=valid_old),
            ),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.retained, frozenset({"P2"}))
        self.assertEqual(result.changed, frozenset({"P1"}))
        # 损坏的旧号仍被活动签出阻塞，任何人都不会再拿到它。
        self.assertNotIn(corrupt, result.mapping.values())

    def test_old_mapping_removed_by_routing_change_forces_switch(self) -> None:
        plan = mini_plan()
        pool_m1 = build_candidate_pool(
            plan, (plan.segments[0],), frozenset(), 100
        )
        old_p1 = pool_m1[2]  # 属于 M1 号段
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            allowed_segments={"t1": ("M2",)},
            checkouts=(Checkout(person_id="P1", pseudonym=old_p1),),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.changed, frozenset({"P1", "P2"}))
        for number in result.mapping.values():
            self.assertEqual(plan.segment_of(number).code, "M2")

    def test_old_mapping_colliding_with_internal_sample_is_not_retained(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        old_p1 = pool[4]
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            internal_samples=frozenset({old_p1}),
            checkouts=(Checkout(person_id="P1", pseudonym=old_p1),),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.changed, frozenset({"P1", "P2"}))
        self.assertNotIn(old_p1, result.mapping.values())

    def test_retention_prefers_minimum_changes_even_if_lex_choice_differs(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        # P1 持有一个“较大”的旧号；全员重选本可让 P1 拿到更小的号，
        # 但那会使换号人数从 1 增至 2，因此必须优先保留旧映射。
        big_old = pool[15]
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            checkouts=(Checkout(person_id="P1", pseudonym=big_old),),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.changed_count, 1)
        self.assertEqual(result.mapping["P1"], big_old)
        self.assertEqual(result.retained, frozenset({"P1"}))
        # 对照：去掉旧映射后，P1 确实会拿到字典序最小的候选。
        fresh = assign_pseudonyms(
            make_request({"P1": ["t1"], "P2": ["t1"]}, plan)
        )
        self.assertEqual(fresh.mapping["P1"], pool[0])
        self.assertNotEqual(fresh.mapping["P1"], big_old)

    def test_lex_min_among_same_retention_sets(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        old_p1 = pool[7]
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            checkouts=(Checkout(person_id="P1", pseudonym=old_p1),),
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.retained, frozenset({"P1"}))
        # P2 在排除旧号后取字典序最小的候选。
        expected_p2 = next(n for n in pool if n != old_p1)
        self.assertEqual(result.mapping["P2"], expected_p2)


if __name__ == "__main__":
    unittest.main()
