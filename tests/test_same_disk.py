"""同盘连续性、正常回绕边界与确定计数缺失测试。"""

from __future__ import annotations

import unittest

from terminal_audit_review.models import GapKind
from terminal_audit_review.review import review

from tests._helpers import COUNTER_MAX, gap_map, make_input, tail


class SameDiskTest(unittest.TestCase):
    def test_continuous_chain_has_no_open_gap(self) -> None:
        tails = [
            tail("A", 0, 0, "a0"),
            tail("A", 1, 1, "a1", prev="a0"),
            tail("A", 2, 2, "a2", prev="a1"),
        ]
        result = review(make_input(tails=tails))

        self.assertEqual(len(result.chains), 1)
        self.assertEqual(len(result.gaps), 2)
        self.assertTrue(all(not g.is_open for g in result.gaps))
        self.assertEqual(
            [g.kind for g in result.gaps],
            [GapKind.CONTINUOUS, GapKind.CONTINUOUS],
        )
        self.assertEqual((), result.chains[0].open_gap_ids)

    def test_normal_wrap_at_counter_max(self) -> None:
        tails = [
            tail("A", 0, 8, "a8"),
            tail("A", 1, 9, "a9", prev="a8"),
            tail("A", 2, 0, "a10", prev="a9"),
            tail("A", 3, 1, "a11", prev="a10"),
        ]
        result = review(make_input(tails=tails, counter_max=COUNTER_MAX))
        kinds = [g.kind for g in result.gaps]

        self.assertEqual(
            kinds,
            [
                GapKind.CONTINUOUS,
                GapKind.NORMAL_WRAP,
                GapKind.CONTINUOUS,
            ],
        )
        wrap_gap = result.gaps[1]
        self.assertIn("正常回绕", wrap_gap.reason)
        self.assertFalse(wrap_gap.is_open)

    def test_wrap_only_allowed_at_max(self) -> None:
        # 计数器 4 -> 0 不是在最大值处的回绕，判确定缺失。
        tails = [
            tail("A", 0, 4, "a4"),
            tail("A", 1, 0, "a5", prev="a4"),
        ]
        result = review(make_input(tails=tails))
        self.assertEqual(1, len(result.gaps))
        gap = result.gaps[0]
        self.assertEqual(GapKind.DEFINITE_LOSS, gap.kind)
        self.assertIn("倒退", gap.reason)

    def test_counter_regression_is_definite_loss(self) -> None:
        tails = [
            tail("A", 0, 5, "a5"),
            tail("A", 1, 2, "a6", prev="a5"),
        ]
        result = review(make_input(tails=tails))
        gap = result.gaps[0]
        self.assertEqual(GapKind.DEFINITE_LOSS, gap.kind)
        self.assertTrue(gap.is_open)

    def test_counter_skip_reports_missing_count(self) -> None:
        tails = [
            tail("A", 0, 3, "a3"),
            tail("A", 1, 7, "a4", prev="a3"),
        ]
        result = review(make_input(tails=tails))
        gap = result.gaps[0]
        self.assertEqual(GapKind.DEFINITE_LOSS, gap.kind)
        self.assertIn("缺失 3 个计数", gap.reason)

    def test_broken_anchor_chain_is_definite_loss(self) -> None:
        tails = [
            tail("A", 0, 3, "a3"),
            # 计数器连续，但 prev_digest 指向了不存在的分区。
            tail("A", 1, 4, "a4", prev="aX"),
        ]
        result = review(make_input(tails=tails))
        gap = result.gaps[0]
        self.assertEqual(GapKind.DEFINITE_LOSS, gap.kind)
        self.assertIn("摘要锚点断裂", gap.reason)

    def test_missing_prev_digest_is_definite_loss_with_finding(self) -> None:
        tails = [
            tail("A", 0, 3, "a3"),
            tail("A", 1, 4, "a4", prev=None),
        ]
        result = review(make_input(tails=tails))
        self.assertEqual(GapKind.DEFINITE_LOSS, result.gaps[0].kind)
        self.assertTrue(
            any(f.code == "missing_prev_digest" for f in result.findings)
        )

    def test_partition_seq_orders_edges_not_counter(self) -> None:
        # 输入顺序故意打乱，partition_seq 决定先后。
        tails = [
            tail("A", 2, 2, "a2", prev="a1"),
            tail("A", 0, 0, "a0"),
            tail("A", 1, 1, "a1", prev="a0"),
        ]
        result = review(make_input(tails=tails))
        edges = list(gap_map(result).keys())
        self.assertEqual(edges[0][0].split(":")[-1], "d-a0")
        self.assertEqual(edges[0][1].split(":")[-1], "d-a1")
        self.assertEqual(edges[1][1].split(":")[-1], "d-a2")


if __name__ == "__main__":
    unittest.main()
