"""边界与交错场景的补充测试。

- 多区间/部分字节复制的精确缺口
- 相邻处置区间的合并
- 处理中复制完成前后结论的转变
- 断开引用与物理抹除在同一对象字节上的交错判定
- 回执按处理批次留痕但不影响结论
"""

import unittest

from destruction_audit import (
    Block,
    Copy,
    GapReason,
    ObjectVersion,
    ProofStatus,
    Receipt,
    Replication,
    SliceEntry,
    reconcile,
)
from destruction_audit.model import DispositionType

from tests.test_reconciler import disconnect, erase


class TestMultiRangeReplication(unittest.TestCase):
    def test_partial_ranges_produce_exact_destination_gaps(self):
        copies = [Copy("c1"), Copy("c2")]
        block = Block("b1", 16)
        version = ObjectVersion(
            "o1", 1, 16,
            (SliceEntry(0, 16, "b1", 0, 16),),
            created_at=1, native_copy_id="c1",
        )
        # 只复制对象的 [0,4) 与 [12,16)
        replication = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1",
            ((0, 4), (12, 16)), completed_at=7,
        )
        # 源端完整抹除；目的端只抹除第一段
        receipts = [
            erase("rs", 10, "c1", "b1", 0, 16, batch="B1"),
            erase("rd", 20, "c2", "b1", 0, 4, batch="B2"),
        ]
        result = reconcile(
            copies, [block], [version],
            replications=[replication], receipts=receipts,
        )[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        c2_gaps = sorted(
            (g.start, g.end)
            for g in result.pending_gaps if g.provenance.copy_id == "c2"
        )
        # 目的端只有 [12,16) 这段复制来的字节缺少处置证明
        self.assertEqual(c2_gaps, [(12, 16)])
        # 未被复制的 [4,12) 不会在目的端产生要求
        c2_obj_coords = sorted(
            coord for g in result.pending_gaps
            if g.provenance.copy_id == "c2"
            for coord in (g.start, g.end)
        )
        self.assertNotIn(4, c2_obj_coords)

    def test_adjacent_receipt_segments_merge_to_single_proof(self):
        copies = [Copy("c1")]
        block = Block("b1", 6)
        version = ObjectVersion(
            "o1", 1, 6,
            (SliceEntry(0, 6, "b1", 0, 6),),
            created_at=1, native_copy_id="c1",
        )
        receipts = [
            erase("r1", 5, "c1", "b1", 0, 2),
            erase("r2", 8, "c1", "b1", 2, 4),
            erase("r3", 6, "c1", "b1", 4, 6),
        ]
        result = reconcile(copies, [block], [version], receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        self.assertEqual(result.pending_gaps, ())
        # 三段相邻回执合并覆盖，整体证明时刻取最晚生效 8
        self.assertEqual(result.proven_at, 8)


class TestInFlightTransition(unittest.TestCase):
    def test_pending_then_proven_after_replication_completes_and_erases(self):
        copies = [Copy("c1"), Copy("c2")]
        block = Block("b1", 8)
        version = ObjectVersion(
            "o1", 1, 8,
            (SliceEntry(0, 8, "b1", 0, 8),),
            created_at=1, native_copy_id="c1",
        )
        source_receipts = [erase("rs", 10, "c1", "b1", 0, 8)]

        flying = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1", ((0, 8),),
            completed_at=None,
        )
        pending = reconcile(
            copies, [block], [version],
            replications=[flying], receipts=source_receipts,
        )[0]
        self.assertEqual(pending.status, ProofStatus.PENDING)
        self.assertEqual(len(pending.in_flight), 1)
        self.assertTrue(
            all(g.provenance.origin == "in_flight"
                for g in pending.pending_gaps
                if g.provenance.copy_id == "c2")
        )

        # 同一复制完成（时刻 7），且目的端在时刻 12 取得自己的抹除回执
        completed = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1", ((0, 8),),
            completed_at=7,
        )
        all_receipts = source_receipts + [
            erase("rd", 12, "c2", "b1", 0, 8, batch="dest-batch")
        ]
        proven = reconcile(
            copies, [block], [version],
            replications=[completed], receipts=all_receipts,
        )[0]
        self.assertEqual(proven.status, ProofStatus.PROVEN)
        self.assertEqual(proven.in_flight, ())
        self.assertEqual(proven.proven_at, 12)


class TestInterleavedDisconnectAndErase(unittest.TestCase):
    def test_disconnect_then_erase_subranges_classify_each_gap(self):
        copies = [Copy("c1")]
        block = Block("b1", 12)
        version = ObjectVersion(
            "o1", 1, 12,
            (SliceEntry(0, 12, "b1", 0, 12),),
            created_at=1, native_copy_id="c1",
        )
        receipts = [
            # [0,4) 断开引用但未物理抹除 -> ONLY_DISCONNECT
            disconnect("d1", 5, "o1", 0, 4),
            # [4,8) 物理抹除 -> 被证明
            erase("e1", 9, "c1", "b1", 4, 8),
            # [8,12) 既无断开也无抹除 -> NO_RECEIPT
        ]
        result = reconcile(copies, [block], [version], receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        by_reason = {}
        for gap in result.pending_gaps:
            by_reason.setdefault(gap.reason, []).append((gap.start, gap.end))
        self.assertEqual(by_reason[GapReason.ONLY_DISCONNECT], [(0, 4)])
        self.assertEqual(by_reason[GapReason.NO_RECEIPT], [(8, 12)])

    def test_disconnect_plus_later_erase_on_same_range_proves(self):
        copies = [Copy("c1")]
        block = Block("b1", 4)
        version = ObjectVersion(
            "o1", 1, 4,
            (SliceEntry(0, 4, "b1", 0, 4),),
            created_at=1, native_copy_id="c1",
        )
        receipts = [
            disconnect("d1", 5, "o1", 0, 4),
            erase("e1", 11, "c1", "b1", 0, 4),
        ]
        result = reconcile(copies, [block], [version], receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        # 物理抹除生效 11 晚于副本存在 1 -> 证明时刻 11
        self.assertEqual(result.proven_at, 11)


class TestCrossCopyGapNotMasked(unittest.TestCase):
    """回归：同一对象坐标在副本 A 已抹除、副本 B 无回执时，
    绝不能因为 A 的覆盖而错误判定整体 PROVEN。"""

    def test_erased_source_masks_not_unerased_destination(self):
        copies = [Copy("c1"), Copy("c2")]
        block = Block("b1", 8)
        version = ObjectVersion(
            "o1", 1, 8,
            (SliceEntry(0, 8, "b1", 0, 8),),
            created_at=1, native_copy_id="c1",
        )
        replication = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=7
        )
        # c1 全抹除，c2 只抹除 [0,4)
        receipts = [
            erase("rs", 10, "c1", "b1", 0, 8),
            erase("rd", 12, "c2", "b1", 0, 4),
        ]
        result = reconcile(
            copies, [block], [version],
            replications=[replication], receipts=receipts,
        )[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        c2_gaps = [
            g for g in result.pending_gaps if g.provenance.copy_id == "c2"
        ]
        self.assertEqual(
            [(g.start, g.end) for g in c2_gaps], [(4, 8)]
        )
        # c1 上不应再报缺口（已完整抹除）
        c1_gaps = [
            g for g in result.pending_gaps if g.provenance.copy_id == "c1"
        ]
        self.assertEqual(c1_gaps, [])

    def test_partial_coordinate_wise_proof_aggregation(self):
        # c1 抹除 [0,4)，c2 抹除 [4,8)：两副本各缺一半 -> 两段缺口
        copies = [Copy("c1"), Copy("c2")]
        block = Block("b1", 8)
        version = ObjectVersion(
            "o1", 1, 8,
            (SliceEntry(0, 8, "b1", 0, 8),),
            created_at=1, native_copy_id="c1",
        )
        replication = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=7
        )
        receipts = [
            erase("r1", 10, "c1", "b1", 0, 4),
            erase("r2", 12, "c2", "b1", 4, 8),
        ]
        result = reconcile(
            copies, [block], [version],
            replications=[replication], receipts=receipts,
        )[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        gap_index = {
            g.provenance.copy_id: (g.start, g.end)
            for g in result.pending_gaps
        }
        # c1 缺 [4,8)，c2 缺 [0,4)
        self.assertEqual(gap_index["c1"], (4, 8))
        self.assertEqual(gap_index["c2"], (0, 4))


class TestBatchMetadataDoesNotAffectResult(unittest.TestCase):
    def test_batch_id_is_trace_only(self):
        copies = [Copy("c1")]
        block = Block("b1", 4)
        version = ObjectVersion(
            "o1", 1, 4,
            (SliceEntry(0, 4, "b1", 0, 4),),
            created_at=1, native_copy_id="c1",
        )
        with_batch = Receipt(
            "r1", DispositionType.PHYSICAL_ERASE, 9, 0, 4,
            copy_id="c1", block_id="b1", batch_id="batch-X",
        )
        without_batch = Receipt(
            "r1", DispositionType.PHYSICAL_ERASE, 9, 0, 4,
            copy_id="c1", block_id="b1",
        )
        r1 = reconcile(copies, [block], [version], receipts=[with_batch])[0]
        r2 = reconcile(copies, [block], [version], receipts=[without_batch])[0]
        self.assertEqual(r1.proven_at, r2.proven_at)
        self.assertEqual(r1.status, r2.status)


if __name__ == "__main__":
    unittest.main()
