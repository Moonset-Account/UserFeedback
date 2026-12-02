"""PIR 客户端/双应答接口的单元测试。

覆盖：
- 题面小例的精确复现（甲新版收 101 答 14，乙旧版收 111 答 12，恢复 7）；
- 可注入随机源枚举全部 8 种位串，验证改变目标槽位后任一家
  单独收到的位串分布不变（仍是均匀全枚举）；
- 一端/两端落后的校正、双端不同落后程度的交错；
- 边界：槽位越界、同版本不同支报错、断链报错、未知快照报错。
"""

import itertools
import random
import unittest

from pir import (
    ArchiveServer,
    ChangeEntry,
    ChangeLog,
    InconsistentBranchError,
    PirClient,
    UncorrectableSnapshotError,
)

# 题面数据：旧版三个单字节值 10、7、1；新版第三个值改为 4。
OLD_RECORDS = (10, 7, 1)
NEW_RECORDS = (10, 7, 4)
ROOT = "snap-v0"
NEW = "snap-v1"


def make_changelog() -> ChangeLog:
    log = ChangeLog(ROOT)
    log.add_entry(ChangeEntry(parent_id=ROOT, child_id=NEW, slot=3,
                              old_byte=1, new_byte=4))
    return log


def make_server(name, snapshot_id, records) -> ArchiveServer:
    srv = ArchiveServer(name)
    srv.load_snapshot(snapshot_id, records)
    srv.advance(snapshot_id)
    return srv


class ExampleTest(unittest.TestCase):
    """题面小例：查第二槽，甲在新版收 101 答 14，乙在旧版收 111 答 12。"""

    def setUp(self):
        self.log = make_changelog()
        self.a = make_server("甲", NEW, NEW_RECORDS)
        self.b = make_server("乙", ROOT, OLD_RECORDS)

    def test_example_recovers_7(self):
        client = PirClient(self.log, n_slots=3, rng=lambda n: [1, 0, 1])
        result = client.query(slot=2, target_snapshot_id=NEW,
                              server_a=self.a, server_b=self.b)
        self.assertEqual(result, 7)

    def test_example_wire_values(self):
        client = PirClient(self.log, n_slots=3, rng=lambda n: [1, 0, 1])
        client.query(slot=2, target_snapshot_id=NEW,
                     server_a=self.a, server_b=self.b)
        # 甲收到原始随机位 101，在新版上答 10 ^ 4 = 14。
        self.assertEqual(self.a.request_log[0]["bits"], (1, 0, 1))
        self.assertEqual(self.a.request_log[0]["answer"], 14)
        self.assertEqual(self.a.request_log[0]["used"], NEW)
        # 乙收到仅第二槽翻转后的 111，在旧版上答 10 ^ 7 ^ 1 = 12。
        self.assertEqual(self.b.request_log[0]["bits"], (1, 1, 1))
        self.assertEqual(self.b.request_log[0]["answer"], 12)
        self.assertEqual(self.b.request_log[0]["used"], ROOT)

    def test_example_all_masks_enumerated(self):
        """用可注入随机源枚举全部 8 种位串，每种都应恢复出 7。"""
        all_masks = list(itertools.product((0, 1), repeat=3))
        for mask in all_masks:
            a = make_server("甲", NEW, NEW_RECORDS)
            b = make_server("乙", ROOT, OLD_RECORDS)
            client = PirClient(self.log, n_slots=3, rng=lambda n, m=mask: list(m))
            self.assertEqual(
                client.query(slot=2, target_snapshot_id=NEW,
                             server_a=a, server_b=b),
                7,
                msg=f"随机位 {mask} 下恢复失败",
            )


class DistributionTest(unittest.TestCase):
    """改变目标槽位后，任一家单独收到的位串分布仍相同。"""

    def test_mask_distribution_independent_of_slot(self):
        all_masks = sorted(itertools.product((0, 1), repeat=3))
        # 循环产出全部 8 种位串的可注入随机源
        cycle = itertools.cycle(all_masks)
        rng = lambda n: list(next(cycle))

        seen_per_slot = []
        for slot in (1, 2, 3):
            a = make_server("甲", NEW, NEW_RECORDS)
            b = make_server("乙", ROOT, OLD_RECORDS)
            client = PirClient(make_changelog(), n_slots=3, rng=rng)
            for _ in range(len(all_masks)):
                client.query(slot=slot, target_snapshot_id=NEW,
                             server_a=a, server_b=b)
            seen_a = sorted(entry["bits"] for entry in a.request_log)
            seen_b = sorted(entry["bits"] for entry in b.request_log)
            seen_per_slot.append((seen_a, seen_b))

        # 每个目标槽位下：甲、乙各自看到的都是全部 8 种位串各一次（均匀）。
        for seen_a, seen_b in seen_per_slot:
            self.assertEqual(seen_a, all_masks)
            self.assertEqual(seen_b, all_masks)
        # 改变目标槽位，两家各自看到的分布完全相同。
        for i in range(1, len(seen_per_slot)):
            self.assertEqual(seen_per_slot[i], seen_per_slot[0])


class CorrectionTest(unittest.TestCase):
    """版本校正：一端落后、两端落后、不同程度的交错。"""

    def setUp(self):
        self.log = make_changelog()

    def test_both_up_to_date(self):
        a = make_server("甲", NEW, NEW_RECORDS)
        b = make_server("乙", NEW, NEW_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=random.Random(42))
        for slot, expect in ((1, 10), (2, 7), (3, 4)):
            self.assertEqual(
                client.query(slot=slot, target_snapshot_id=NEW,
                             server_a=a, server_b=b),
                expect,
            )

    def test_both_lagging(self):
        a = make_server("甲", ROOT, OLD_RECORDS)
        b = make_server("乙", ROOT, OLD_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=random.Random(1))
        for slot, expect in ((1, 10), (2, 7), (3, 4)):
            self.assertEqual(
                client.query(slot=slot, target_snapshot_id=NEW,
                             server_a=a, server_b=b),
                expect,
            )

    def test_mixed_lag_all_slots(self):
        """甲新乙旧（题面交错情形），三个槽位都要恢复正确。"""
        a = make_server("甲", NEW, NEW_RECORDS)
        b = make_server("乙", ROOT, OLD_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=random.Random(7))
        for slot, expect in ((1, 10), (2, 7), (3, 4)):
            self.assertEqual(
                client.query(slot=slot, target_snapshot_id=NEW,
                             server_a=a, server_b=b),
                expect,
            )

    def test_query_old_snapshot(self):
        """目标就是旧快照时，无需校正也能恢复旧值。"""
        a = make_server("甲", ROOT, OLD_RECORDS)
        b = make_server("乙", ROOT, OLD_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=random.Random(3))
        for slot, expect in ((1, 10), (2, 7), (3, 1)):
            self.assertEqual(
                client.query(slot=slot, target_snapshot_id=ROOT,
                             server_a=a, server_b=b),
                expect,
            )

    def test_multi_step_chain(self):
        """多步父链：v0 -> v1 -> v2，落后两个版本也能校正。"""
        log = ChangeLog(ROOT)
        log.add_entry(ChangeEntry(ROOT, NEW, slot=3, old_byte=1, new_byte=4))
        log.add_entry(ChangeEntry(NEW, "snap-v2", slot=1, old_byte=10, new_byte=20))
        v2_records = (20, 7, 4)
        a = make_server("甲", "snap-v2", v2_records)
        b = make_server("乙", ROOT, OLD_RECORDS)
        client = PirClient(log, n_slots=3, rng=random.Random(9))
        for slot, expect in ((1, 20), (2, 7), (3, 4)):
            self.assertEqual(
                client.query(slot=slot, target_snapshot_id="snap-v2",
                             server_a=a, server_b=b),
                expect,
            )


class ErrorTest(unittest.TestCase):
    """边界与错误情形。"""

    def setUp(self):
        self.log = make_changelog()

    def test_slot_out_of_range(self):
        a = make_server("甲", NEW, NEW_RECORDS)
        b = make_server("乙", NEW, NEW_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=lambda n: [0] * n)
        for bad_slot in (0, 4, -1):
            with self.assertRaises(ValueError):
                client.query(slot=bad_slot, target_snapshot_id=NEW,
                             server_a=a, server_b=b)

    def test_same_version_different_branches(self):
        """版本号相同但分属两支，必须报错。"""
        log = ChangeLog(ROOT)
        log.add_entry(ChangeEntry(ROOT, "branch-a", slot=1,
                                  old_byte=10, new_byte=11))
        log.add_entry(ChangeEntry(ROOT, "branch-b", slot=1,
                                  old_byte=10, new_byte=12))
        a = make_server("甲", "branch-a", (11, 7, 1))
        b = make_server("乙", "branch-b", (12, 7, 1))
        client = PirClient(log, n_slots=3, rng=lambda n: [1, 0, 1])
        with self.assertRaises(InconsistentBranchError):
            client.query(slot=2, target_snapshot_id="branch-a",
                         server_a=a, server_b=b)

    def test_server_ahead_of_target_is_broken_chain(self):
        """应答方超前于目标快照（目标不是其后代）=> 无法沿父链校正。"""
        a = make_server("甲", NEW, NEW_RECORDS)
        b = make_server("乙", NEW, NEW_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=lambda n: [1, 0, 1])
        with self.assertRaises(UncorrectableSnapshotError):
            client.query(slot=2, target_snapshot_id=ROOT,
                         server_a=a, server_b=b)

    def test_unknown_used_snapshot(self):
        """应答方报告了日志中不存在的快照标识。"""
        a = make_server("甲", "ghost", NEW_RECORDS)
        b = make_server("乙", NEW, NEW_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=lambda n: [1, 0, 1])
        with self.assertRaises(UncorrectableSnapshotError):
            client.query(slot=2, target_snapshot_id=NEW,
                         server_a=a, server_b=b)

    def test_unknown_target_snapshot(self):
        a = make_server("甲", NEW, NEW_RECORDS)
        b = make_server("乙", NEW, NEW_RECORDS)
        client = PirClient(self.log, n_slots=3, rng=lambda n: [1, 0, 1])
        with self.assertRaises(UncorrectableSnapshotError):
            client.query(slot=2, target_snapshot_id="no-such-snap",
                         server_a=a, server_b=b)

    def test_change_entry_validation(self):
        with self.assertRaises(ValueError):
            ChangeEntry(ROOT, "x", slot=0, old_byte=1, new_byte=2)
        with self.assertRaises(ValueError):
            ChangeEntry(ROOT, "x", slot=1, old_byte=256, new_byte=2)


if __name__ == "__main__":
    unittest.main()
