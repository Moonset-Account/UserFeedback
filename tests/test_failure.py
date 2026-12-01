"""候选不足场景：Hall 违例报告与“不产生半批映射”保证。"""

from __future__ import annotations

import unittest

from deid import Checkout, build_candidate_pool
from deid.solver import InsufficientCandidatesError, assign_pseudonyms

from _synth import make_request, mini_plan


class FailureTests(unittest.TestCase):
    def test_hall_violation_reports_squeezed_persons_and_numbers(self) -> None:
        plan = mini_plan()
        pool_m1 = build_candidate_pool(
            plan, (plan.segments[0],), frozenset(), 100
        )
        # 两个人员都只允许 M1 号段，且 10 个号码中 9 个被内部样本占用。
        blocked = frozenset(pool_m1[:9])
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            allowed_segments={"t1": ("M1",)},
            internal_samples=blocked,
        )
        with self.assertRaises(InsufficientCandidatesError) as ctx:
            assign_pseudonyms(request)
        error = ctx.exception
        self.assertEqual(set(error.blocking_persons), {"P1", "P2"})
        self.assertEqual(error.available_pseudonyms, [pool_m1[9]])
        # 异常即结果：调用方拿不到任何半成品 mapping。
        self.assertIsInstance(error, InsufficientCandidatesError)

    def test_person_with_zero_candidates_is_reported_alone(self) -> None:
        plan = mini_plan()
        pool_m1 = build_candidate_pool(
            plan, (plan.segments[0],), frozenset(), 100
        )
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            allowed_segments={"t1": ("M1",)},
            internal_samples=frozenset(pool_m1),  # M1 全部被占用
        )
        with self.assertRaises(InsufficientCandidatesError) as ctx:
            assign_pseudonyms(request)
        # 首个零候选人员即构成 Hall 违例（|N(S)|=0 < |S|=1）。
        self.assertEqual(ctx.exception.blocking_persons, ["P1"])
        self.assertEqual(ctx.exception.available_pseudonyms, [])

    def test_blocked_by_active_checkouts_can_trigger_failure(self) -> None:
        plan = mini_plan()
        pool_m2 = build_candidate_pool(
            plan, (plan.segments[1],), frozenset(), 100
        )
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"]},
            plan,
            allowed_segments={"t1": ("M2",)},
            checkouts=tuple(
                Checkout(person_id=f"OLD{i}", pseudonym=number)
                for i, number in enumerate(pool_m2)
            ),
        )
        with self.assertRaises(InsufficientCandidatesError) as ctx:
            assign_pseudonyms(request)
        # 所有人邻域均为空：首个人员 P1 单独即构成 Hall 违例（|N(S)|=0 < 1）。
        self.assertEqual(ctx.exception.blocking_persons, ["P1"])
        self.assertEqual(ctx.exception.available_pseudonyms, [])

    def test_failure_never_returns_partial_mapping(self) -> None:
        plan = mini_plan()
        pool_m1 = build_candidate_pool(
            plan, (plan.segments[0],), frozenset(), 100
        )
        request = make_request(
            {"P1": ["t1"], "P2": ["t1"], "P3": ["t1"]},
            plan,
            allowed_segments={"t1": ("M1",)},
            internal_samples=frozenset(pool_m1[:9]),
        )
        # 仅 1 个可用号码却有 3 人，必须整体失败。
        with self.assertRaises(InsufficientCandidatesError):
            assign_pseudonyms(request)
        # 再次确认同一输入稳定失败，不产生任何可观察的部分结果。
        with self.assertRaises(InsufficientCandidatesError):
            assign_pseudonyms(request)

    def test_duplicate_active_checkout_rejected_upfront(self) -> None:
        plan = mini_plan()
        pool = build_candidate_pool(plan, plan.segments, frozenset(), 100)
        request = make_request(
            {"P1": ["t1"]},
            plan,
            checkouts=(
                Checkout(person_id="P1", pseudonym=pool[0]),
                Checkout(person_id="P2", pseudonym=pool[0]),
            ),
        )
        with self.assertRaises(ValueError):
            assign_pseudonyms(request)


if __name__ == "__main__":
    unittest.main()
