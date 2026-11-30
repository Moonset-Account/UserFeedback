"""access_reconcile 的单元测试。

运行方式（在仓库根目录）::

    python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from access_reconcile import (  # noqa: E402
    DuplicateRecordError,
    InvalidRecordError,
    MAX_RECORDS,
    REASON_AREA_MISMATCH,
    REASON_DEVICE_ORDER,
    REASON_TIME_CONFLICT,
    Record,
    Reconciler,
    reconcile,
)


def r(serial, device, seq, af, at, tmin, tmax):
    return Record(serial, device, seq, af, at, tmin, tmax)


class TestSingleLinearChain(unittest.TestCase):
    """单设备、时间窗依次衔接的正常场景。"""

    def test_full_chain_complete(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 2),
            r(2, "g1", 2, "B", "C", 3, 5),
            r(3, "g1", 3, "C", "D", 6, 8),
        ]
        res = reconcile("A", recs)
        self.assertTrue(res.complete)
        self.assertEqual(res.possible_end_areas, ["D"])
        self.assertEqual(res.longest_prefix_serials, (1, 2, 3))
        self.assertEqual(res.prefix_end_area, "D")
        self.assertEqual(res.blocked, ())
        self.assertEqual((res.n_raw, res.n_unique), (3, 3))

    def test_equal_timestamps_are_allowed(self):
        # 时刻相等视为可衔接（非严格递增）。
        recs = [
            r(1, "g1", 1, "A", "B", 5, 5),
            r(2, "g1", 2, "B", "C", 5, 5),
        ]
        res = reconcile("A", recs)
        self.assertTrue(res.complete)
        self.assertEqual(res.possible_end_areas, ["C"])

    def test_certainty_along_full_chain(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 2),
            r(2, "g1", 2, "B", "C", 3, 5),
        ]
        checker = Reconciler("A", recs)
        checker.solve()
        c1 = checker.before_record(1, "A")
        self.assertTrue(c1.certain)
        self.assertEqual(c1.area, "A")
        self.assertTrue(c1.in_all_maximal_chains)
        c2 = checker.before_record(2, "B")
        self.assertTrue(c2.certain)
        self.assertEqual(c2.area, "B")
        # 询问错误区域。
        self.assertFalse(checker.before_record(2, "A").certain)


class TestTwoDevicesOverlapping(unittest.TestCase):
    """两台离线闸机时间窗重叠、跨设备无全局序号。"""

    def test_two_possible_endpoints(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 4),
            r(2, "g1", 2, "B", "C", 5, 9),
            r(3, "g2", 1, "B", "D", 1, 6),
        ]
        res = reconcile("A", recs)
        self.assertFalse(res.complete)
        # 极大链 [1,2] -> C 与 [1,3] -> D。
        self.assertEqual(res.possible_end_areas, ["C", "D"])
        self.assertEqual(len(res.longest_prefix_serials), 2)
        blocked = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(blocked[3], REASON_AREA_MISMATCH)

    def test_interleaving_same_device_order_respected(self):
        # g1: A->B(seq1), B->A(seq2)；g2: B->B(seq1)
        # 完整长度 3 的唯一交错链是 [g1-1, g2-1, g1-2]：
        # 若第二步先走 g1-2 到达 A，g2-1 起点 B 就再也接不上。
        recs = [
            r(10, "g1", 1, "A", "B", 0, 10),
            r(20, "g1", 2, "B", "A", 0, 10),
            r(30, "g2", 1, "B", "B", 0, 10),
        ]
        res = reconcile("A", recs)
        self.assertTrue(res.complete)
        self.assertEqual(res.possible_end_areas, ["A"])
        self.assertEqual(res.longest_prefix_serials, (10, 30, 20))

    def test_device_order_violation_blocks_seq2(self):
        # g1 seq2 起点 A，与起始区相同，但它要求 seq1 先出现，
        # 因此在空链上被设备顺序规则阻止，无法单独成链。
        recs = [
            r(1, "g1", 1, "A", "B", 0, 2),
            r(2, "g1", 2, "A", "C", 0, 2),
        ]
        res = reconcile("A", recs)
        # 最长前缀 [1] 停在 B；seq2 起点 A 不匹配，报区域原因。
        reasons = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(reasons[2], REASON_AREA_MISMATCH)
        # seq2 不能先于 seq1，合法极大链只有 [1]，终点只有 B。
        self.assertEqual(res.possible_end_areas, ["B"])

    def test_pure_device_order_block(self):
        # g1 seq1 起点 C 永远无法到达（区域不匹配），因此 g1 seq2 虽然
        # 区域与时间都满足，却因同设备前序 seq1 无法串联而被设备顺序阻止。
        recs = [
            r(1, "g2", 1, "A", "B", 0, 2),   # 把人带到 B
            r(2, "g1", 1, "C", "C", 0, 5),   # g1 seq1：起点 C，接不上
            r(3, "g1", 2, "B", "C", 0, 5),   # g1 seq2：区域/时间都满足
        ]
        res = reconcile("A", recs)
        reasons = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(reasons[2], REASON_AREA_MISMATCH)
        self.assertEqual(reasons[3], REASON_DEVICE_ORDER)


class TestTimeWindowConflicts(unittest.TestCase):
    def test_too_late_record_is_time_blocked(self):
        recs = [
            r(1, "g1", 1, "A", "B", 5, 8),
            r(2, "g1", 2, "B", "C", 0, 3),  # 上界 3 早于链最早时刻 5
        ]
        res = reconcile("A", recs)
        self.assertFalse(res.complete)
        self.assertEqual(res.longest_prefix_serials, (1,))
        reasons = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(reasons[2], REASON_TIME_CONFLICT)
        self.assertEqual(res.possible_end_areas, ["B"])

    def test_greedy_earliest_time_keeps_longest_chain(self):
        # 第一笔窗 [4,10]，第二笔下界 6：用最早时刻 4 可接上（4<=10 且 max=6）。
        recs = [
            r(1, "g1", 1, "A", "B", 4, 10),
            r(2, "g1", 2, "B", "C", 6, 10),
        ]
        self.assertTrue(reconcile("A", recs).complete)


class TestNoFabricatedEntry(unittest.TestCase):
    def test_exit_without_entry_cannot_be_explained(self):
        # 起始区 A，唯一记录是 B->C，没有任何 A->B 的入站记录，
        # 不允许凭空添加入站：空链即为最长前缀。
        recs = [r(7, "g1", 1, "B", "C", 0, 9)]
        res = reconcile("A", recs)
        self.assertFalse(res.complete)
        self.assertEqual(res.longest_prefix_serials, ())
        self.assertEqual(res.prefix_end_area, "A")
        self.assertEqual(res.possible_end_areas, ["A"])
        reasons = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(reasons[7], REASON_AREA_MISMATCH)


class TestDeduplication(unittest.TestCase):
    def test_identical_reupload_counts_once(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 4),
            r(1, "g1", 1, "A", "B", 0, 4),  # 完全相同的重复上传
            r(2, "g1", 2, "B", "C", 5, 9),
        ]
        res = reconcile("A", recs)
        self.assertEqual((res.n_raw, res.n_unique), (3, 2))
        self.assertTrue(res.complete)

    def test_conflicting_reupload_raises(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 4),
            r(1, "g1", 1, "A", "X", 0, 4),  # 同 (device, seq) 内容冲突
        ]
        with self.assertRaises(DuplicateRecordError):
            reconcile("A", recs)


class TestTieBreaking(unittest.TestCase):
    def test_lexicographically_smallest_serial_sequence(self):
        # 从 A 出发有两条等长且互斥的二连链：
        #   [10, 30]: A->B->C   与   [20, 40]: A->D->E
        recs = [
            r(10, "g1", 1, "A", "B", 0, 5),
            r(30, "g1", 2, "B", "C", 0, 5),
            r(20, "g2", 1, "A", "D", 0, 5),
            r(40, "g2", 2, "D", "E", 0, 5),
        ]
        res = reconcile("A", recs)
        self.assertEqual(len(res.longest_prefix_serials), 2)
        self.assertEqual(res.longest_prefix_serials, (10, 30))
        self.assertEqual(set(res.possible_end_areas), {"C", "E"})

    def test_lex_min_among_extensions_step_by_step(self):
        # 首笔只能选 serial 5 或 9（都从 A 出发），等长时前缀首元素取 5。
        recs = [
            r(9, "g2", 1, "A", "Z", 0, 5),
            r(5, "g1", 1, "A", "Y", 0, 5),
        ]
        res = reconcile("A", recs)
        self.assertEqual(res.longest_prefix_serials, (5,))


class TestCertainty(unittest.TestCase):
    def test_uncertain_when_record_may_not_happen(self):
        # 记录 3（B->D）只出现在极大链 [1,3] 中，而 [1,2] 不含它，
        # 因此“记录 3 之前”在所有解释下并不必然存在 -> 不确定。
        recs = [
            r(1, "g1", 1, "A", "B", 0, 4),
            r(2, "g1", 2, "B", "C", 5, 9),
            r(3, "g2", 1, "B", "D", 1, 6),
        ]
        checker = Reconciler("A", recs)
        checker.solve()
        cert = checker.before_record(3, "B")
        self.assertTrue(cert.record_usable)
        self.assertFalse(cert.in_all_maximal_chains)
        self.assertFalse(cert.certain)

    def test_certain_when_record_in_every_maximal_chain(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 4),
            r(2, "g1", 2, "B", "C", 5, 9),
            r(3, "g2", 1, "B", "D", 1, 6),
        ]
        checker = Reconciler("A", recs)
        checker.solve()
        # 记录 1 是所有合法链的必经首笔：之前确定在 A。
        cert = checker.before_record(1, "A")
        self.assertTrue(cert.in_all_maximal_chains)
        self.assertTrue(cert.certain)
        self.assertEqual(cert.area, "A")

    def test_unusable_record(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 2),
            r(2, "g2", 1, "C", "D", 0, 2),  # 起点 C 永远无法到达
        ]
        checker = Reconciler("A", recs)
        checker.solve()
        cert = checker.before_record(2, "C")
        self.assertFalse(cert.record_usable)
        self.assertFalse(cert.certain)
        self.assertEqual(cert.possible_areas, ())


class TestBoundariesAndValidation(unittest.TestCase):
    def test_empty_records(self):
        res = reconcile("A", [])
        self.assertTrue(res.complete)
        self.assertEqual(res.possible_end_areas, ["A"])
        self.assertEqual(res.longest_prefix_serials, ())
        self.assertEqual(res.prefix_end_area, "A")
        self.assertEqual(res.blocked, ())

    def test_max_eighteen_accepted(self):
        # 18 笔首尾相接的记录，验证上限边界可正常求解。
        recs = [r(i + 1, "g1", i + 1, "S", "S", 0, 100) for i in range(MAX_RECORDS)]
        res = reconcile("S", recs)
        self.assertTrue(res.complete)
        self.assertEqual(res.n_unique, MAX_RECORDS)
        self.assertEqual(len(res.longest_prefix_serials), MAX_RECORDS)

    def test_nineteen_records_rejected(self):
        recs = [r(i + 1, "g1", i + 1, "S", "S", 0, 100) for i in range(MAX_RECORDS + 1)]
        with self.assertRaises(InvalidRecordError):
            reconcile("S", recs)

    def test_inverted_window_rejected(self):
        with self.assertRaises(InvalidRecordError):
            r(1, "g1", 1, "A", "B", 9, 1)

    def test_unknown_serial_query_rejected(self):
        checker = Reconciler("A", [r(1, "g1", 1, "A", "B", 0, 2)])
        checker.solve()
        with self.assertRaises(InvalidRecordError):
            checker.before_record(999, "A")

    def test_duplicate_serial_after_dedup_rejected(self):
        recs = [
            r(1, "g1", 1, "A", "B", 0, 2),
            r(1, "g2", 1, "A", "C", 0, 2),  # 不同设备，去重后流水号仍撞号
        ]
        with self.assertRaises(InvalidRecordError):
            reconcile("A", recs)

    def test_integer_areas_and_mixed_type_sorting(self):
        # 整数区域正常工作；终点同时含 int 与 str 时排序不抛异常且稳定。
        recs = [
            r(1, "g1", 1, 0, 1, 0, 5),
            r(2, "g2", 1, 0, "X", 0, 5),
        ]
        res = reconcile(0, recs)
        self.assertEqual(set(res.possible_end_areas), {1, "X"})
        self.assertEqual(len(res.longest_prefix_serials), 1)


class TestReasonPriority(unittest.TestCase):
    def test_area_reported_before_device_order_and_time(self):
        recs = [
            r(1, "g1", 1, "A", "B", 5, 8),
            # seq2 同时：起点 C 不匹配（区域）、缺 seq1（设备顺序）、
            # 上界 0 过早（时间）。按优先级应报区域不匹配。
            r(2, "g1", 2, "C", "D", 0, 0),
        ]
        res = reconcile("A", recs)
        reasons = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(reasons[2], REASON_AREA_MISMATCH)

    def test_device_order_reported_before_time(self):
        recs = [
            r(1, "g2", 1, "A", "B", 5, 8),   # 把人带到 B，链最早时刻 5
            r(2, "g1", 1, "C", "C", 0, 5),   # g1 seq1 起点 C：永远接不上
            # g1 seq2：区域匹配 B、上界 0 也过早，但同设备 seq1 缺失，
            # 设备顺序优先于时间。
            r(3, "g1", 2, "B", "D", 0, 0),
        ]
        res = reconcile("A", recs)
        reasons = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(reasons[3], REASON_DEVICE_ORDER)

    def test_area_reported_before_time(self):
        recs = [
            r(1, "g1", 1, "A", "B", 5, 8),
            # 起点 C 不匹配，且上界 0 也过早：区域优先于时间。
            r(2, "g2", 1, "C", "D", 0, 0),
        ]
        res = reconcile("A", recs)
        reasons = {b.serial: b.reason for b in res.blocked}
        self.assertEqual(reasons[2], REASON_AREA_MISMATCH)


if __name__ == "__main__":
    unittest.main()
