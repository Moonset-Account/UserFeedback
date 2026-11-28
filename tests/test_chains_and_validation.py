"""链枚举结果、中文标签与输入校验测试。"""

from __future__ import annotations

import unittest

from terminal_audit_review.models import (
    GapKind,
    HeadSignature,
    MaintenanceRecord,
    ReviewInput,
    TailSignature,
    gap_label,
)
from terminal_audit_review.review import review

from tests._helpers import COUNTER_MAX, head, maintenance, make_input, tail


class ChainResultTest(unittest.TestCase):
    def test_full_lifecycle_chain(self) -> None:
        # A 盘两条尾签（含一次正常回绕）-> 核准换盘 -> B 盘延续。
        t_a0 = tail("A", 0, COUNTER_MAX, "a9")
        t_a1 = tail("A", 1, 0, "a10", prev="a9")
        h_b = head("B", "A", "a10", "E1")
        record = maintenance("E1", "A", "B", "a10", h_b)
        t_b0 = tail("B", 0, 1, "b1", prev="head-B")

        result = review(
            make_input(
                tails=[t_a0, t_a1, t_b0],
                heads=[h_b],
                records=[record],
            )
        )

        self.assertEqual(1, len(result.chains))
        chain = result.chains[0]
        # 节点顺序：A 两条尾签 -> B 首签 -> B 第一条尾签。
        self.assertEqual(4, len(chain.node_ids))
        self.assertEqual(3, len(chain.gap_ids))
        gaps_by_edge = {
            (g.predecessor_id, g.successor_id): g for g in result.gaps
        }
        ordered_kinds = [
            gaps_by_edge[tuple(edge_id.split("->"))].kind
            for edge_id in chain.gap_ids
        ]
        self.assertEqual(
            ordered_kinds,
            [
                GapKind.NORMAL_WRAP,
                GapKind.APPROVED_REPLACEMENT,
                GapKind.CONTINUOUS,
            ],
        )
        self.assertEqual(1, len(chain.open_gap_ids))

    def test_empty_input_yields_empty_result(self) -> None:
        result = review(make_input())
        self.assertEqual((), result.chains)
        self.assertEqual((), result.gaps)
        self.assertEqual((), result.findings)

    def test_counter_out_of_range_is_findings_only(self) -> None:
        t_bad = tail("A", 0, COUNTER_MAX + 1, "ax")
        result = review(make_input(tails=[t_bad]))
        self.assertTrue(
            any(f.code == "counter_out_of_range" for f in result.findings)
        )
        # 单节点仍被保留，不产生缺口。
        self.assertEqual(1, len(result.chains))

    def test_gap_labels_are_chinese(self) -> None:
        self.assertEqual("已核准换盘", gap_label(GapKind.APPROVED_REPLACEMENT))
        self.assertEqual("证据不足", gap_label(GapKind.INSUFFICIENT_EVIDENCE))
        self.assertEqual("确定计数缺失", gap_label(GapKind.DEFINITE_LOSS))
        self.assertIn("正常回绕", gap_label(GapKind.NORMAL_WRAP))
        self.assertIn("连续", gap_label(GapKind.CONTINUOUS))


class InputValidationTest(unittest.TestCase):
    def test_counter_max_must_be_positive(self) -> None:
        with self.assertRaises(ValueError):
            ReviewInput(tails=(), heads=(), maintenance_records=(), counter_max=0)

    def test_tail_requires_identity_and_digest(self) -> None:
        with self.assertRaises(ValueError):
            TailSignature(
                disk_id="", partition_seq=0, counter=0, digest="d-x"
            )
        with self.assertRaises(ValueError):
            TailSignature(
                disk_id="A", partition_seq=0, counter=0, digest=""
            )

    def test_head_requires_nonzero_fields(self) -> None:
        with self.assertRaises(ValueError):
            HeadSignature(
                new_disk_id="B",
                counter=0,
                anchor_digest="d-h",
                old_tail_digest="d-t",
                old_disk_id="",
                maintenance_event_id="E1",
            )

    def test_maintenance_requires_two_distinct_signers(self) -> None:
        with self.assertRaises(ValueError):
            MaintenanceRecord(
                event_id="E1",
                old_disk_id="A",
                new_disk_id="B",
                old_tail_digest="d-t",
                new_head_digest="d-h",
                signer_a="alice",
                signer_b="alice",
            )

    def test_maintenance_rejects_same_disk_replacement(self) -> None:
        with self.assertRaises(ValueError):
            MaintenanceRecord(
                event_id="E1",
                old_disk_id="A",
                new_disk_id="A",
                old_tail_digest="d-t",
                new_head_digest="d-h",
                signer_a="alice",
                signer_b="bob",
            )


if __name__ == "__main__":
    unittest.main()
