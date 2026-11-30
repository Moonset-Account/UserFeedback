"""销毁证明核对的端到端场景测试（本地合成数据）。

场景覆盖：
1. 单库原生副本完整物理抹除 -> PROVEN 及最早可证明时刻
2. 多份分段回执的区间合并
3. 跨库已完成复制：源端完整回执不足以证明，目的端须有自己的回执
4. 处理中复制：源端全销毁仍 PENDING，in_flight 指出未来副本来源
5. 从历史版本读取的复制：目的端副本证明独立于源端迟到回执
6. 去重块多对象引用：断开一条引用与物理抹除区分
7. 回执到达次序打乱不改变有效时间
8. 回执生效早于副本存在时刻的钳制与告警
9. 多对象互不干扰
10. 核对器级别的拓扑/回执校验
"""

import random
import unittest

from destruction_audit import (
    Block,
    Copy,
    DestructionProofReconciler,
    DispositionType,
    GapReason,
    ObjectVersion,
    ProofStatus,
    Receipt,
    Replication,
    SliceEntry,
    reconcile,
)


def erase(receipt_id, effective_at, copy_id, block_id, start, end, batch=None):
    return Receipt(
        receipt_id=receipt_id,
        disposition=DispositionType.PHYSICAL_ERASE,
        effective_at=effective_at,
        start=start,
        end=end,
        copy_id=copy_id,
        block_id=block_id,
        batch_id=batch,
    )


def disconnect(receipt_id, effective_at, object_id, start, end, batch=None):
    return Receipt(
        receipt_id=receipt_id,
        disposition=DispositionType.DISCONNECT_REFERENCE,
        effective_at=effective_at,
        start=start,
        end=end,
        object_id=object_id,
        batch_id=batch,
    )


def simple_version(object_id, version_no, size, block_id, native_copy,
                   created_at, block_length=None):
    """整块映射的便捷构造：对象 [0,size) -> 块 [0,size)。"""
    block_length = block_length or size
    return ObjectVersion(
        object_id=object_id,
        version_no=version_no,
        size=size,
        slices=(SliceEntry(0, size, block_id, 0, size),),
        created_at=created_at,
        native_copy_id=native_copy,
    ), Block(block_id, block_length)


class TestBasicProof(unittest.TestCase):
    def setUp(self):
        self.block = Block("b1", 8)
        self.version = ObjectVersion(
            "o1", 1, 8,
            (SliceEntry(0, 8, "b1", 0, 8),),
            created_at=1, native_copy_id="c1",
        )
        self.copies = [Copy("c1")]

    def test_full_erase_gives_earliest_provable_time(self):
        receipts = [erase("r1", 12, "c1", "b1", 0, 8, batch="batch-A")]
        result = reconcile(self.copies, [self.block], [self.version],
                           receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        # 可证明时刻 = max(回执生效 12, 副本存在 1) = 12
        self.assertEqual(result.proven_at, 12)
        self.assertEqual(result.pending_gaps, ())
        self.assertEqual(result.in_flight, ())

    def test_no_receipt_is_pending_with_native_provenance(self):
        result = reconcile(self.copies, [self.block], [self.version])[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        self.assertIsNone(result.proven_at)
        self.assertEqual(len(result.pending_gaps), 1)
        gap = result.pending_gaps[0]
        self.assertEqual((gap.start, gap.end), (0, 8))
        self.assertEqual(gap.reason, GapReason.NO_RECEIPT)
        self.assertEqual(gap.provenance.copy_id, "c1")
        self.assertEqual(gap.provenance.origin, "native")
        self.assertEqual(gap.provenance.present_at, 1)

    def test_partial_receipts_merge_into_covered_and_gap(self):
        receipts = [
            erase("r1", 5, "c1", "b1", 0, 3),
            erase("r2", 9, "c1", "b1", 3, 6),
        ]
        result = reconcile(self.copies, [self.block], [self.version],
                           receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        self.assertEqual(len(result.pending_gaps), 1)
        self.assertEqual(
            (result.pending_gaps[0].start, result.pending_gaps[0].end), (6, 8)
        )
        self.assertEqual(result.pending_gaps[0].reason, GapReason.NO_RECEIPT)

    def test_overlapping_receipts_proven_time_is_latest_effective(self):
        # 同一物理实例上多张回执，证明时刻取覆盖所需的最晚生效时间
        receipts = [
            erase("r1", 4, "c1", "b1", 0, 5),
            erase("r2", 11, "c1", "b1", 4, 8),
        ]
        result = reconcile(self.copies, [self.block], [self.version],
                           receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        self.assertEqual(result.proven_at, 11)


class TestCrossCopyReplication(unittest.TestCase):
    def setUp(self):
        self.copies = [Copy("c1"), Copy("c2")]
        self.block = Block("b1", 8)
        self.version = simple_version("o1", 1, 8, "b1", "c1", 1)[0]
        # 已完成的整对象复制，完成时刻 7
        self.replication = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=7
        )

    def test_destination_needs_its_own_receipt(self):
        # 只有源端 c1 的完整销毁回执
        receipts = [erase("r-src", 10, "c1", "b1", 0, 8)]
        result = reconcile(self.copies, [self.block], [self.version],
                           replications=[self.replication],
                           receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        gap_copies = {gap.provenance.copy_id for gap in result.pending_gaps}
        self.assertEqual(gap_copies, {"c2"})
        gap = next(g for g in result.pending_gaps if g.provenance.copy_id == "c2")
        self.assertEqual((gap.start, gap.end), (0, 8))
        self.assertEqual(gap.provenance.origin, "replication")
        self.assertEqual(gap.provenance.replication_id, "rp1")
        self.assertEqual(gap.provenance.source_copy_id, "c1")
        self.assertEqual(gap.provenance.present_at, 7)

    def test_both_copies_erased_proves_with_latest_time(self):
        receipts = [
            erase("r-src", 10, "c1", "b1", 0, 8),
            erase("r-dst", 20, "c2", "b1", 0, 8),
        ]
        result = reconcile(self.copies, [self.block], [self.version],
                           replications=[self.replication],
                           receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        # 两个副本都证明后，整体最早可证明时刻取较晚者
        self.assertEqual(result.proven_at, 20)

    def test_partial_destination_receipt_reports_exact_gap(self):
        receipts = [
            erase("r-src", 10, "c1", "b1", 0, 8),
            erase("r-dst", 20, "c2", "b1", 0, 5),
        ]
        result = reconcile(self.copies, [self.block], [self.version],
                           replications=[self.replication],
                           receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        c2_gaps = [g for g in result.pending_gaps
                   if g.provenance.copy_id == "c2"]
        self.assertEqual(len(c2_gaps), 1)
        self.assertEqual((c2_gaps[0].start, c2_gaps[0].end), (5, 8))


class TestInFlightAndHistoricalReads(unittest.TestCase):
    def setUp(self):
        self.copies = [Copy("c1"), Copy("c2")]
        # 块长 16：v1 用前 8 字节，v2（现行）用后 8 字节映射同一对象区间
        self.block = Block("b1", 16)
        self.v1 = ObjectVersion(
            "o1", 1, 8,
            (SliceEntry(0, 8, "b1", 0, 8),),
            created_at=1, native_copy_id="c1",
        )
        self.v2 = ObjectVersion(
            "o1", 2, 8,
            (SliceEntry(0, 8, "b1", 8, 16),),
            created_at=4, native_copy_id="c1",
        )

    def test_in_flight_replication_leaves_object_pending(self):
        # 复制仍在处理中（completed_at=None），读取历史版本 v1
        in_flight = Replication(
            "rp-fly", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=None
        )
        # 源端发来完整销毁回执（针对 v2 现行字节 b1[8:16]）
        receipts = [erase("r-src", 30, "c1", "b1", 8, 16)]
        result = reconcile(self.copies, [self.block], [self.v1, self.v2],
                           replications=[in_flight], receipts=receipts)[0]
        self.assertEqual(result.status, ProofStatus.PENDING)

        # 结构化 in_flight 摘要指出未来副本来源
        self.assertEqual(len(result.in_flight), 1)
        info = result.in_flight[0]
        self.assertEqual(info.replication_id, "rp-fly")
        self.assertEqual(info.dest_copy_id, "c2")
        self.assertEqual(info.source_version_no, 1)
        self.assertEqual(info.ranges, ((0, 8),))

        # 待处理区间中必须出现目的库 c2 的 in_flight 来源，
        # 即使源端 c1 的现行字节已被完整抹除
        fly_gaps = [
            gap for gap in result.pending_gaps
            if gap.provenance.origin == "in_flight"
        ]
        self.assertEqual(len(fly_gaps), 1)
        gap = fly_gaps[0]
        self.assertEqual((gap.start, gap.end), (0, 8))
        self.assertEqual(gap.provenance.copy_id, "c2")
        self.assertIsNone(gap.provenance.present_at)
        self.assertEqual(gap.provenance.replication_id, "rp-fly")
        self.assertEqual(gap.reason, GapReason.NO_RECEIPT)

    def test_historical_version_replica_has_independent_proof(self):
        # 复制在时刻 7 完成，读取的是历史 v1（块 b1[0:8]）
        replication = Replication(
            "rp-old", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=7
        )
        # 源端较晚（时刻 30）才发来完整销毁回执：
        #  - 现行 v2 字节 b1[8:16] 在 c1 被抹除
        #  - 历史 v1 字节 b1[0:8] 在 c1 也被抹除
        # 但 c2 的副本（b1[0:8]，时刻 7 落地）仍需自己的证明
        receipts = [
            erase("r-late-1", 30, "c1", "b1", 0, 8),
            erase("r-late-2", 30, "c1", "b1", 8, 16),
        ]
        result = reconcile(
            self.copies, [self.block], [self.v1, self.v2],
            replications=[replication], receipts=receipts,
        )[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        c2_gaps = [g for g in result.pending_gaps
                   if g.provenance.copy_id == "c2"]
        # 目的端缺口独立列出，承载历史版本读取的字节，存在时刻为 7
        self.assertTrue(c2_gaps)
        for gap in c2_gaps:
            self.assertEqual(gap.provenance.present_at, 7)
            self.assertEqual(gap.provenance.replication_id, "rp-old")
            self.assertEqual(gap.provenance.origin, "replication")

        # 补上目的端自己的回执（针对 c2 上 b1[0:8]）后才能 PROVEN
        receipts.append(erase("r-dst", 40, "c2", "b1", 0, 8))
        proven = reconcile(
            self.copies, [self.block], [self.v1, self.v2],
            replications=[replication], receipts=receipts,
        )[0]
        self.assertEqual(proven.status, ProofStatus.PROVEN)
        # 各坐标证明时刻：c1 为 30，c2 为 max(40, 7)=40 -> 整体取 40
        self.assertEqual(proven.proven_at, 40)

    def test_replica_of_bytes_absent_from_head_still_requires_proof(self):
        # 现行 v2 完全不再引用 b1[0:8]，但历史 v1 的这些字节已复制到 c2；
        # 源端把 v2 现行字节全部抹除后，c2 上的历史副本仍造成 PENDING。
        replication = Replication(
            "rp-old", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=7
        )
        # 仅抹除现行 v2 使用的 b1[8:16]，源端历史区间 b1[0:8] 也一并抹除
        receipts = [
            erase("r-head", 30, "c1", "b1", 8, 16),
            erase("r-old-src", 31, "c1", "b1", 0, 8),
        ]
        result = reconcile(
            self.copies, [self.block], [self.v1, self.v2],
            replications=[replication], receipts=receipts,
        )[0]
        self.assertEqual(result.status, ProofStatus.PENDING)
        c2_gaps = [g for g in result.pending_gaps
                   if g.provenance.copy_id == "c2"]
        self.assertTrue(c2_gaps)
        for gap in c2_gaps:
            self.assertEqual(gap.provenance.origin, "replication")
            self.assertEqual(gap.provenance.present_at, 7)


class TestDeduplicationAndDisconnect(unittest.TestCase):
    def setUp(self):
        # 两个对象各自持有独立块实例（不同库），便于精确区分
        # “断开引用”与“物理抹除”；共享同块的场景另见 shared 测试。
        self.copies = [Copy("c1"), Copy("c2")]
        self.b1 = Block("b1", 8)
        self.b2 = Block("b2", 8)
        self.o1 = simple_version("o1", 1, 8, "b1", "c1", 1)[0]
        self.o2 = simple_version("o2", 1, 8, "b2", "c2", 2)[0]

    def test_disconnect_does_not_substitute_physical_erase(self):
        receipts = [
            disconnect("d1", 9, "o1", 0, 8),
            erase("e2", 12, "c2", "b2", 0, 8),
        ]
        results = {
            r.object_id: r
            for r in reconcile(self.copies, [self.b1, self.b2],
                               [self.o1, self.o2], receipts=receipts)
        }
        # o1 只断开了引用，物理块仍在 -> ONLY_DISCONNECT 缺口
        r1 = results["o1"]
        self.assertEqual(r1.status, ProofStatus.PENDING)
        self.assertEqual(len(r1.pending_gaps), 1)
        self.assertEqual(r1.pending_gaps[0].reason, GapReason.ONLY_DISCONNECT)
        self.assertEqual(
            (r1.pending_gaps[0].start, r1.pending_gaps[0].end), (0, 8)
        )
        # o2 的物理块被抹除 -> PROVEN
        r2 = results["o2"]
        self.assertEqual(r2.status, ProofStatus.PROVEN)
        self.assertEqual(r2.proven_at, 12)

    def test_shared_block_erase_proves_both_referrers(self):
        # 去重块 b1 被两个现行对象在同一库引用：物理实例只有一份，
        # 一次物理抹除让两个引用对象都可证明。
        copies = [Copy("c1")]
        block = Block("b1", 8)
        o1 = simple_version("o1", 1, 8, "b1", "c1", 1)[0]
        o2 = simple_version("o2", 1, 8, "b1", "c1", 1)[0]
        receipts = [erase("e1", 15, "c1", "b1", 0, 8)]
        results = reconcile(copies, [block], [o1, o2], receipts=receipts)
        for result in results:
            self.assertEqual(result.status, ProofStatus.PROVEN)
            self.assertEqual(result.proven_at, 15)

    def test_shared_block_disconnect_one_referrer_leaves_other_intact(self):
        # 共享块上只断开 o1 的引用：o1 仍需物理抹除，o2 完全无处置
        copies = [Copy("c1")]
        block = Block("b1", 8)
        o1 = simple_version("o1", 1, 8, "b1", "c1", 1)[0]
        o2 = simple_version("o2", 1, 8, "b1", "c1", 1)[0]
        receipts = [disconnect("d1", 9, "o1", 0, 8)]
        results = {
            r.object_id: r
            for r in reconcile(copies, [block], [o1, o2], receipts=receipts)
        }
        self.assertEqual(
            results["o1"].pending_gaps[0].reason, GapReason.ONLY_DISCONNECT
        )
        self.assertEqual(
            results["o2"].pending_gaps[0].reason, GapReason.NO_RECEIPT
        )

    def test_mixed_disconnect_and_erase_on_subranges(self):
        receipts = [
            disconnect("d1", 9, "o1", 0, 4),       # 只断开前半段引用
            erase("e1", 14, "c1", "b1", 0, 4),     # 前半段物理抹除
        ]
        r1 = next(
            r for r in reconcile(self.copies, [self.b1], [self.o1],
                                 receipts=receipts)
        )
        self.assertEqual(r1.status, ProofStatus.PENDING)
        reasons = [g.reason for g in r1.pending_gaps]
        # 前半段已物理抹除；后半段 [4,8) 无任何回执
        self.assertEqual(reasons, [GapReason.NO_RECEIPT])
        self.assertEqual(
            (r1.pending_gaps[0].start, r1.pending_gaps[0].end), (4, 8)
        )


class TestOrderIndependenceAndClamping(unittest.TestCase):
    def setUp(self):
        self.copies = [Copy("c1"), Copy("c2")]
        self.block = Block("b1", 8)
        self.version = simple_version("o1", 1, 8, "b1", "c1", 1)[0]
        self.replication = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=7
        )
        self.receipts = [
            erase("r1", 10, "c1", "b1", 0, 4),
            erase("r2", 16, "c1", "b1", 4, 8),
            erase("r3", 25, "c2", "b1", 0, 8),
        ]

    def test_shuffled_receipt_order_keeps_effective_times(self):
        baseline = reconcile(
            self.copies, [self.block], [self.version],
            replications=[self.replication], receipts=self.receipts,
        )[0]
        rng = random.Random(20261201)
        for _ in range(10):
            shuffled = self.receipts[:]
            rng.shuffle(shuffled)
            result = reconcile(
                self.copies, [self.block], [self.version],
                replications=[self.replication], receipts=shuffled,
            )[0]
            self.assertEqual(result.status, baseline.status)
            self.assertEqual(result.proven_at, baseline.proven_at)
            self.assertEqual(
                [g.to_dict() for g in result.pending_gaps],
                [g.to_dict() for g in baseline.pending_gaps],
            )
        self.assertEqual(baseline.status, ProofStatus.PROVEN)
        self.assertEqual(baseline.proven_at, 25)

    def test_effective_time_before_presence_is_clamped_with_warning(self):
        # c2 副本时刻 7 才存在，回执声称时刻 3 生效 -> 钳制到 7
        receipts = [
            erase("r1", 10, "c1", "b1", 0, 8),
            erase("r-early", 3, "c2", "b1", 0, 8),
        ]
        result = reconcile(
            self.copies, [self.block], [self.version],
            replications=[self.replication], receipts=receipts,
        )[0]
        self.assertEqual(result.status, ProofStatus.PROVEN)
        self.assertEqual(result.proven_at, 10)  # max(10, clamp(3->7))
        self.assertTrue(
            any("r-early" in warning and "存在时刻" in warning
                for warning in result.warnings)
        )

    def test_duplicate_receipt_id_rejected(self):
        with self.assertRaises(ValueError):
            DestructionProofReconciler(
                copies=self.copies, blocks=[self.block],
                versions=[self.version], replications=[self.replication],
                receipts=[
                    erase("same", 5, "c1", "b1", 0, 1),
                    erase("same", 6, "c1", "b1", 1, 2),
                ],
            )


class TestTopologyValidation(unittest.TestCase):
    def test_unknown_copy_in_version_rejected(self):
        block = Block("b1", 4)
        version = simple_version("o1", 1, 4, "b1", "ghost", 1)[0]
        with self.assertRaises(ValueError):
            DestructionProofReconciler(
                copies=[Copy("c1")], blocks=[block], versions=[version]
            )

    def test_unknown_block_in_receipt_rejected(self):
        block = Block("b1", 4)
        version = simple_version("o1", 1, 4, "b1", "c1", 1)[0]
        with self.assertRaises(ValueError):
            DestructionProofReconciler(
                copies=[Copy("c1")], blocks=[block], versions=[version],
                receipts=[erase("r1", 5, "c1", "nope", 0, 2)],
            )

    def test_replication_range_beyond_source_size_rejected(self):
        block = Block("b1", 4)
        version = simple_version("o1", 1, 4, "b1", "c1", 1)[0]
        bad = Replication(
            "rp1", "c1", "o1", 1, "c2", "o1", ((0, 8),), completed_at=5
        )
        with self.assertRaises(ValueError):
            DestructionProofReconciler(
                copies=[Copy("c1"), Copy("c2")], blocks=[block],
                versions=[version], replications=[bad],
            )

    def test_same_source_and_dest_copy_rejected(self):
        block = Block("b1", 4)
        version = simple_version("o1", 1, 4, "b1", "c1", 1)[0]
        bad = Replication(
            "rp1", "c1", "o1", 1, "c1", "o1", ((0, 4),), completed_at=5
        )
        with self.assertRaises(ValueError):
            DestructionProofReconciler(
                copies=[Copy("c1")], blocks=[block], versions=[version],
                replications=[bad],
            )

    def test_reconcile_unknown_object_raises(self):
        block = Block("b1", 4)
        version = simple_version("o1", 1, 4, "b1", "c1", 1)[0]
        reconciler = DestructionProofReconciler(
            copies=[Copy("c1")], blocks=[block], versions=[version]
        )
        with self.assertRaises(ValueError):
            reconciler.reconcile_object("missing")


class TestMultipleObjectsIndependence(unittest.TestCase):
    def test_results_isolated_per_object(self):
        copies = [Copy("c1"), Copy("c2")]
        b1, b2 = Block("b1", 4), Block("b2", 4)
        o1 = simple_version("o1", 1, 4, "b1", "c1", 1)[0]
        o2 = simple_version("o2", 1, 4, "b2", "c2", 2)[0]
        receipts = [erase("r1", 6, "c1", "b1", 0, 4)]
        results = {
            r.object_id: r
            for r in reconcile(copies, [b1, b2], [o1, o2], receipts=receipts)
        }
        self.assertEqual(results["o1"].status, ProofStatus.PROVEN)
        self.assertEqual(results["o1"].proven_at, 6)
        self.assertEqual(results["o2"].status, ProofStatus.PENDING)
        self.assertEqual(
            results["o2"].pending_gaps[0].provenance.copy_id, "c2"
        )


if __name__ == "__main__":
    unittest.main()
