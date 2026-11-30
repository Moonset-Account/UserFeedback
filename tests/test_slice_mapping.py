"""切片/组合映射的块内偏移换算测试。

对象由多个块、且块内非零偏移的切片拼装而成，验证对象坐标与块坐标的
双向换算、以及按块范围生效的回执能否正确落到对象区间。
"""

import unittest

from destruction_audit import (
    Block,
    Copy,
    GapReason,
    ObjectVersion,
    ProofStatus,
    SliceEntry,
    reconcile,
)

from tests.test_reconciler import erase


class TestSliceMapping(unittest.TestCase):
    def build(self):
        # b1 长 16，对象只引用其中 [4,10) 共 6 字节，映射到对象 [0,6)
        # b2 长 8，对象引用 [2,6) 共 4 字节，映射到对象 [6,10)
        copies = [Copy("c1")]
        blocks = [Block("b1", 16), Block("b2", 8)]
        version = ObjectVersion(
            "o1", 1, 10,
            (
                SliceEntry(0, 6, "b1", 4, 10),
                SliceEntry(6, 10, "b2", 2, 6),
            ),
            created_at=2, native_copy_id="c1",
        )
        return copies, blocks, version

    def test_no_receipt_gaps_cover_full_object_with_block_provenance(self):
        copies, blocks, version = self.build()
        result = reconcile(copies, blocks, [version])[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        # 两段相邻、同库同原因的缺口被合并为覆盖整个对象的 (0,10)
        spans = sorted((g.start, g.end) for g in result.pending_gaps)
        self.assertEqual(spans, [(0, 10)])
        self.assertTrue(
            all(g.reason is GapReason.NO_RECEIPT for g in result.pending_gaps)
        )
        self.assertEqual(
            {g.provenance.copy_id for g in result.pending_gaps}, {"c1"}
        )

    def test_block_scoped_receipt_maps_to_correct_object_range(self):
        copies, blocks, version = self.build()
        receipts = [
            # 抹除 b1 的 [4,10)，恰好覆盖对象 [0,6)
            erase("r1", 8, "c1", "b1", 4, 10),
            # b2 只抹除 [2,4)，对应对象 [6,8)；[4,6) 即对象 [8,10) 仍缺
            erase("r2", 9, "c1", "b2", 2, 4),
        ]
        result = reconcile(copies, blocks, [version], receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        self.assertEqual(len(result.pending_gaps), 1)
        gap = result.pending_gaps[0]
        self.assertEqual((gap.start, gap.end), (8, 10))
        self.assertEqual(gap.reason, GapReason.NO_RECEIPT)

    def test_fully_covered_mapped_slices_prove_with_latest_time(self):
        copies, blocks, version = self.build()
        receipts = [
            erase("r1", 8, "c1", "b1", 4, 10),
            erase("r2", 15, "c1", "b2", 2, 6),
        ]
        result = reconcile(copies, blocks, [version], receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        # 副本存在时刻 2；两段证明时刻分别为 8、15 -> 整体取 15
        self.assertEqual(result.proven_at, 15)

    def test_receipt_partly_outside_slice_window_is_clipped(self):
        copies, blocks, version = self.build()
        receipts = [
            # 回执范围比切片窗口宽，交集只应取 [4,10)
            erase("r1", 8, "c1", "b1", 0, 16),
            erase("r2", 9, "c1", "b2", 2, 6),
        ]
        result = reconcile(copies, blocks, [version], receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        self.assertEqual(result.proven_at, 9)


if __name__ == "__main__":
    unittest.main()
