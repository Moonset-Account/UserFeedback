"""分配主流程：字典序最小、跨表一致、号段路由、阻塞集合。"""

from __future__ import annotations

import unittest
from itertools import permutations, product

from deid import (
    Checkout,
    build_candidate_pool,
    build_synthetic_plan,
)
from deid.models import AssignmentRequest, TableRecord
from deid.solver import assign_pseudonyms

from _synth import assert_valid_assignment, make_request, mini_plan


def brute_force_lex_min(person_ids, candidate_lists):
    """穷举所有互异完美分配，返回字典序最小的号码元组。"""
    best = None
    for choices in product(*[candidate_lists[p] for p in person_ids]):
        if len(set(choices)) == len(choices):
            if best is None or choices < best:
                best = choices
    return best


class AssignmentTests(unittest.TestCase):
    def test_mini_plan_matches_brute_force(self) -> None:
        plan = mini_plan()
        person_tables = {
            "P1": ["t1"],
            "P2": ["t1"],
            "P3": ["t1"],
        }
        request = make_request(person_tables, plan)
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        self.assertEqual(result.changed_count, 3)
        self.assertEqual(result.retained, frozenset())

        pools = {
            pid: build_candidate_pool(plan, plan.segments, frozenset(), 100)
            for pid in person_tables
        }
        expected = brute_force_lex_min(sorted(person_tables), pools)
        self.assertIsNotNone(expected)
        self.assertEqual(
            tuple(result.mapping[pid] for pid in sorted(person_tables)), expected
        )

    def test_result_is_lexicographically_smaller_than_any_other_assignment(self) -> None:
        plan = mini_plan()
        # 3 人 x 20 候选：穷举全部互异排列（P(20,3)=6840）仍可快速完成。
        person_ids = ["P1", "P2", "P3"]
        request = make_request({pid: ["t1"] for pid in person_ids}, plan)
        result = assign_pseudonyms(request)
        pools = {
            pid: build_candidate_pool(plan, plan.segments, frozenset(), 100)
            for pid in person_ids
        }
        ordered = sorted(person_ids)
        got = tuple(result.mapping[p] for p in ordered)
        # 用排列方式再穷举一遍，确认没有更小的互异方案。
        for assignment in permutations(
            [n for pid in ordered for n in pools[pid]], len(ordered)
        ):
            if len(set(assignment)) != len(ordered):
                continue
            if all(assignment[i] in pools[ordered[i]] for i in range(len(ordered))):
                self.assertLessEqual(got, assignment)
        self.assertEqual(got, brute_force_lex_min(ordered, pools))

    def test_same_person_keeps_one_pseudonym_across_tables(self) -> None:
        plan = build_synthetic_plan()
        person_tables = {
            "E-001": ["hr", "payroll", "access"],
            "E-002": ["hr", "payroll"],
            "E-003": ["access"],
        }
        request = make_request(person_tables, plan)
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        # mapping 以人员为键，天然保证不同表中的同一人员标识一致。
        self.assertEqual(len(result.mapping), 3)
        for person in person_tables:
            self.assertIn(person, result.mapping)

    def test_routing_intersection_across_tables(self) -> None:
        plan = build_synthetic_plan()
        person_tables = {
            "P1": ["t1", "t2"],  # t1 仅 A，t2 仅 B -> 交集为空
            "P2": ["t1"],
        }
        request = make_request(
            person_tables,
            plan,
            allowed_segments={"t1": ("A",), "t2": ("B",)},
        )
        with self.assertRaises(Exception) as ctx:
            assign_pseudonyms(request)
        # P1 无任何可用号段 -> 候选不足，且必须是“无半批映射”的异常。
        self.assertIn("候选假名不足", str(ctx.exception))
        self.assertEqual(ctx.exception.blocking_persons, ["P1"])
        self.assertEqual(ctx.exception.available_pseudonyms, [])

    def test_routing_restricts_segment_and_intersection_works(self) -> None:
        plan = build_synthetic_plan()
        person_tables = {
            "P1": ["t1", "t2"],  # t1=A/B，t2=A -> 交集 A
            "P2": ["t2"],        # 仅 A
        }
        request = make_request(
            person_tables,
            plan,
            allowed_segments={"t1": ("A", "B"), "t2": ("A",)},
        )
        result = assign_pseudonyms(request)
        assert_valid_assignment(self, result, request, plan)
        for number in result.mapping.values():
            self.assertEqual(plan.segment_of(number).code, "A")

    def test_internal_samples_and_active_checkouts_are_blocked(self) -> None:
        plan = mini_plan()
        pool_a = build_candidate_pool(
            plan, (plan.segments[0],), frozenset(), 100
        )
        samples = frozenset(pool_a[:3])
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            internal_samples=samples,
            checkouts=(Checkout(person_id="OLD", pseudonym=pool_a[4], active=True),),
        )
        result = assign_pseudonyms(request)
        blocked = set(samples) | {pool_a[4]}
        for number in result.mapping.values():
            self.assertNotIn(number, blocked)
        assert_valid_assignment(self, result, request, plan)

    def test_inactive_checkout_does_not_block(self) -> None:
        plan = mini_plan()
        pool_a = build_candidate_pool(
            plan, (plan.segments[0],), frozenset(), 100
        )
        request = make_request(
            {"P1": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="GHOST", pseudonym=pool_a[0], active=False),
            ),
        )
        result = assign_pseudonyms(request)
        # 已归还的历史签出不阻塞，P1 可拿到字典序最小候选。
        self.assertEqual(result.mapping["P1"], pool_a[0])

    def test_segment_prefixes_are_distinguishable(self) -> None:
        plan = build_synthetic_plan()
        req = AssignmentRequest(
            records=(
                TableRecord(table="t", person_id="P1"),
                TableRecord(table="t", person_id="P2"),
            ),
            plan=plan,
            allowed_segments={"t": ("A", "B")},
        )
        mapping = assign_pseudonyms(req).mapping
        codes = {plan.segment_of(n).code for n in mapping.values()}
        # 无路由限制时两个号段均可识别；这里仅断言前缀可被正确解析。
        self.assertTrue(codes <= {"A", "B"} and len(codes) >= 1)

        # 显式分流：P1 走 A、P2 走 B，前缀必须能被区分开。
        req_split = AssignmentRequest(
            records=(
                TableRecord(table="ta", person_id="P1"),
                TableRecord(table="tb", person_id="P2"),
            ),
            plan=plan,
            allowed_segments={"ta": ("A",), "tb": ("B",)},
        )
        split = assign_pseudonyms(req_split).mapping
        self.assertEqual(plan.segment_of(split["P1"]).code, "A")
        self.assertEqual(plan.segment_of(split["P2"]).code, "B")


if __name__ == "__main__":
    unittest.main()
