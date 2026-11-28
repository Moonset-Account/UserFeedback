"""residency 模块的单元测试。

覆盖：只读共享计费、COW 私有页、迁移双端占用与超额、完成/回滚、
两个副本同时迁走且源端有系统进程持有同页时的回滚前后额度、
扩容候选筛选（含批内共享与拒绝）、非法事件流转。
"""

import unittest

from residency import ExpansionCandidate, ResidencyEstimator


class TestSharing(unittest.TestCase):
    """正常场景：同宿主、同内容身份、只读的页共享。"""

    def test_readonly_same_content_shared_once(self):
        est = ResidencyEstimator()
        est.add_host("H", 10)
        r = est.place_replica("r1", "H", {"p", "a"})
        self.assertEqual(r.hosts["H"].resident_pages, 2)
        self.assertEqual(r.hosts["H"].shared_pages, 0)  # 单持有者不算共享
        r = est.place_replica("r2", "H", {"p", "b"})
        h = r.hosts["H"]
        # p 共享（1 个物理页），a、b 各占 1：共 3
        self.assertEqual(h.resident_pages, 3)
        self.assertEqual(h.shared_pages, 1)
        self.assertEqual(r.total_shared_pages, 1)
        self.assertEqual(r.over_budget_hosts, ())

    def test_same_content_different_host_not_shared(self):
        est = ResidencyEstimator()
        est.add_host("H1", 10)
        est.add_host("H2", 10)
        est.place_replica("r1", "H1", {"p"})
        r = est.place_replica("r2", "H2", {"p"})
        self.assertEqual(r.hosts["H1"].resident_pages, 1)
        self.assertEqual(r.hosts["H2"].resident_pages, 1)
        self.assertEqual(r.total_shared_pages, 0)  # 跨宿主不共享


class TestCopyOnWrite(unittest.TestCase):
    """边界：写时复制按发出写的副本单独计。"""

    def test_cow_breaks_sharing_for_writer_only(self):
        est = ResidencyEstimator()
        est.add_host("H", 10)
        est.place_replica("r1", "H", {"p"})
        est.place_replica("r2", "H", {"p"})
        est.place_replica("r3", "H", {"p"})
        r = est.private_write("r1", "p")
        h = r.hosts["H"]
        # r2、r3 仍共享只读 p（1 页），r1 私有 1 页：共 2
        self.assertEqual(h.resident_pages, 2)
        self.assertEqual(h.shared_pages, 1)
        self.assertEqual(h.private_pages, 1)

    def test_all_replicas_write_leaves_only_private_pages(self):
        est = ResidencyEstimator()
        est.add_host("H", 10)
        est.place_replica("r1", "H", {"p"})
        est.place_replica("r2", "H", {"p"})
        est.private_write("r1", "p")
        r = est.private_write("r2", "p")
        h = r.hosts["H"]
        self.assertEqual(h.resident_pages, 2)   # 两个私有页
        self.assertEqual(h.shared_pages, 0)
        self.assertEqual(h.private_pages, 2)

    def test_rewrite_private_page_is_idempotent(self):
        est = ResidencyEstimator()
        est.add_host("H", 10)
        est.place_replica("r1", "H", {"p"})
        est.private_write("r1", "p")
        r = est.private_write("r1", "p")  # 重复写同一私有页
        self.assertEqual(r.hosts["H"].resident_pages, 1)
        self.assertEqual(r.hosts["H"].private_pages, 1)

    def test_write_unheld_page_raises(self):
        est = ResidencyEstimator()
        est.add_host("H", 10)
        est.place_replica("r1", "H", {"p"})
        with self.assertRaises(KeyError):
            est.private_write("r1", "q")
        with self.assertRaises(KeyError):
            est.private_write("ghost", "p")


class TestMigration(unittest.TestCase):
    """迁移窗口双端占用、完成释放源端、回滚释放目的端。"""

    def setUp(self):
        self.est = ResidencyEstimator()
        self.est.add_host("S", 10)
        self.est.add_host("D", 10)
        self.est.place_replica("r1", "S", {"p", "a"})

    def test_migration_window_double_occupancy(self):
        r = self.est.migration_start("r1", "D")
        self.assertEqual(r.hosts["S"].resident_pages, 2)  # 源端仍占用
        self.assertEqual(r.hosts["D"].resident_pages, 2)  # 目的端同时占用

    def test_migration_complete_releases_source(self):
        self.est.migration_start("r1", "D")
        r = self.est.migration_complete("r1")
        self.assertEqual(r.hosts["S"].resident_pages, 0)
        self.assertEqual(r.hosts["D"].resident_pages, 2)

    def test_rollback_during_window_cancels_destination(self):
        self.est.migration_start("r1", "D")
        r = self.est.migration_rollback("r1")
        self.assertEqual(r.hosts["S"].resident_pages, 2)
        self.assertEqual(r.hosts["D"].resident_pages, 0)

    def test_double_occupancy_can_push_destination_over_budget(self):
        est = ResidencyEstimator()
        est.add_host("S", 10)
        est.add_host("T", 1)  # 目的端预算极小
        est.place_replica("r1", "S", {"x", "y"})
        r = est.migration_start("r1", "T")
        self.assertEqual(r.over_budget_hosts, ("T",))
        self.assertEqual(r.hosts["T"].headroom, -1)
        r = est.migration_rollback("r1")  # 回滚后目的端释放，超额消失
        self.assertEqual(r.over_budget_hosts, ())
        self.assertEqual(r.hosts["T"].resident_pages, 0)

    def test_private_pages_migrate_with_replica(self):
        self.est.private_write("r1", "a")
        self.est.migration_start("r1", "D")
        r = self.est.migration_complete("r1")
        d = r.hosts["D"]
        self.assertEqual(d.resident_pages, 2)
        self.assertEqual(d.private_pages, 1)  # 私有页随副本迁移
        self.assertEqual(r.hosts["S"].resident_pages, 0)


class TestSimultaneousMigrationRollbackWithSystemHold(unittest.TestCase):
    """题面指定场景：两个副本同时迁走，源端有系统进程持有同页，
    核对回滚前后额度。"""

    def setUp(self):
        self.est = ResidencyEstimator()
        self.est.add_host("S", 3)    # 源端预算 3 页
        self.est.add_host("D1", 2)
        self.est.add_host("D2", 2)
        # 系统进程在源端持有页 p
        self.est.hold_system_page("S", "p")
        # 两个副本与系统进程共享同页 p
        self.est.place_replica("r1", "S", {"p", "a"})
        r = self.est.place_replica("r2", "S", {"p", "b"})
        h = r.hosts["S"]
        # p 被 sys+r1+r2 共享（1 页），a、b 各 1 页：共 3，恰好用满预算
        self.assertEqual(h.resident_pages, 3)
        self.assertEqual(h.shared_pages, 1)
        self.assertEqual(h.headroom, 0)
        self.assertEqual(r.over_budget_hosts, ())

    def test_quota_before_and_after_rollback(self):
        est = self.est

        # 两个副本同时开始迁走：窗口期双端占用
        r = est.migration_start("r1", "D1")
        self.assertEqual(r.hosts["D1"].resident_pages, 2)  # p, a
        self.assertEqual(r.hosts["S"].resident_pages, 3)   # 源端未释放
        r = est.migration_start("r2", "D2")
        self.assertEqual(r.hosts["D2"].resident_pages, 2)  # p, b
        self.assertEqual(r.hosts["S"].resident_pages, 3)
        self.assertEqual(r.over_budget_hosts, ())

        # 两个迁移交错完成：源端只剩系统进程持有的 p
        est.migration_complete("r1")
        r = est.migration_complete("r2")
        s = r.hosts["S"]
        self.assertEqual(s.resident_pages, 1)      # p 被系统进程钉住
        self.assertEqual(s.system_held_pages, 1)
        self.assertEqual(s.shared_pages, 0)        # 只剩 1 个持有者
        headroom_before_rollback = s.headroom
        self.assertEqual(headroom_before_rollback, 2)
        self.assertEqual(r.hosts["D1"].resident_pages, 2)
        self.assertEqual(r.hosts["D2"].resident_pages, 2)

        # 回滚 r1（已完成的迁移 => 迁回源端）：
        # p 在源端仍由系统进程持有，r1 零开销共享，只新增 a
        r = est.migration_rollback("r1")
        s = r.hosts["S"]
        self.assertEqual(s.resident_pages, 2)      # p + a
        self.assertEqual(s.shared_pages, 1)        # p 重新被共享
        self.assertEqual(s.headroom, 1)
        self.assertEqual(r.hosts["D1"].resident_pages, 0)  # 目的端释放

        # 回滚 r2：p 已有只读持有者，仍零开销，只新增 b
        r = est.migration_rollback("r2")
        s = r.hosts["S"]
        self.assertEqual(s.resident_pages, 3)      # 回到初始占用
        self.assertEqual(s.shared_pages, 1)
        self.assertEqual(s.headroom, 0)            # 额度恰好回到 0，未超额
        self.assertEqual(r.over_budget_hosts, ())
        self.assertEqual(r.hosts["D2"].resident_pages, 0)
        # 回滚前额度 2，两次回滚各消耗 1（a、b），p 始终未重复计费
        self.assertEqual(headroom_before_rollback - 2, s.headroom)

    def test_rollback_during_window_with_system_hold(self):
        # 交错情形：r1 完成、r2 仍在窗口期时回滚 r2
        est = self.est
        est.migration_start("r1", "D1")
        est.migration_start("r2", "D2")
        est.migration_complete("r1")
        r = est.migration_rollback("r2")  # 窗口期回滚：仅释放 D2
        self.assertEqual(r.hosts["D2"].resident_pages, 0)
        s = r.hosts["S"]
        # S 上：p（sys + r2 共享）+ b = 2
        self.assertEqual(s.resident_pages, 2)
        self.assertEqual(s.shared_pages, 1)
        self.assertEqual(r.hosts["D1"].resident_pages, 2)


class TestExpansionCandidates(unittest.TestCase):
    """下一批扩容候选筛选。"""

    def test_batch_filtering_with_intra_batch_sharing(self):
        est = ResidencyEstimator()
        est.add_host("H", 4)
        est.place_replica("q", "H", {"m"})  # 已驻留 1 页
        candidates = [
            ExpansionCandidate("c1", "H", {"m", "n"}),  # m 共享，新增 n => +1
            ExpansionCandidate("c2", "H", {"n", "o"}),  # n 与 c1 共享，新增 o => +1
            ExpansionCandidate("c3", "H", {"z", "w"}),  # +2 会超额 => 拒绝
            ExpansionCandidate("c4", "H", {"m"}),       # 全部共享 => +0
            ExpansionCandidate("c5", "GHOST", {"m"}),   # 未知宿主 => 拒绝
        ]
        admitted = est.filter_expansion(candidates)
        self.assertEqual([c.replica_id for c in admitted], ["c1", "c2", "c4"])
        # 试算不实际放置：宿主占用不变
        r = est.report()
        self.assertEqual(r.hosts["H"].resident_pages, 1)

    def test_empty_candidate_page_set_always_fits(self):
        est = ResidencyEstimator()
        est.add_host("H", 0)  # 零预算边界
        admitted = est.filter_expansion([ExpansionCandidate("c1", "H", set())])
        self.assertEqual(len(admitted), 1)

    def test_zero_budget_rejects_any_new_page(self):
        est = ResidencyEstimator()
        est.add_host("H", 0)
        admitted = est.filter_expansion([ExpansionCandidate("c1", "H", {"p"})])
        self.assertEqual(admitted, [])


class TestInvalidTransitions(unittest.TestCase):
    """边界：非法事件流转。"""

    def setUp(self):
        self.est = ResidencyEstimator()
        self.est.add_host("S", 10)
        self.est.add_host("D", 10)
        self.est.place_replica("r1", "S", {"p"})

    def test_complete_without_start(self):
        with self.assertRaises(ValueError):
            self.est.migration_complete("r1")

    def test_rollback_without_migration(self):
        with self.assertRaises(ValueError):
            self.est.migration_rollback("r1")

    def test_double_migration_start(self):
        self.est.migration_start("r1", "D")
        with self.assertRaises(ValueError):
            self.est.migration_start("r1", "D")

    def test_migration_to_same_host(self):
        with self.assertRaises(ValueError):
            self.est.migration_start("r1", "S")

    def test_migration_to_unknown_host(self):
        with self.assertRaises(KeyError):
            self.est.migration_start("r1", "GHOST")

    def test_duplicate_host_and_replica(self):
        with self.assertRaises(ValueError):
            self.est.add_host("S", 5)
        with self.assertRaises(ValueError):
            self.est.place_replica("r1", "S", {"q"})

    def test_place_on_unknown_host(self):
        with self.assertRaises(KeyError):
            self.est.place_replica("r2", "GHOST", {"p"})

    def test_rollback_only_once_after_complete(self):
        self.est.migration_start("r1", "D")
        self.est.migration_complete("r1")
        self.est.migration_rollback("r1")  # 迁回 S
        with self.assertRaises(ValueError):
            self.est.migration_rollback("r1")  # 无迁移可回滚

    def test_release_unheld_system_page(self):
        with self.assertRaises(KeyError):
            self.est.release_system_page("S", "p")


class TestSystemHold(unittest.TestCase):
    """系统进程持有页的计入与释放。"""

    def test_system_page_shared_with_replica(self):
        est = ResidencyEstimator()
        est.add_host("H", 10)
        est.hold_system_page("H", "p")
        r = est.place_replica("r1", "H", {"p"})
        h = r.hosts["H"]
        self.assertEqual(h.resident_pages, 1)  # 系统进程与副本共享同一物理页
        self.assertEqual(h.shared_pages, 1)
        self.assertEqual(h.system_held_pages, 1)

    def test_release_system_page(self):
        est = ResidencyEstimator()
        est.add_host("H", 10)
        est.hold_system_page("H", "p")
        r = est.release_system_page("H", "p")
        self.assertEqual(r.hosts["H"].resident_pages, 0)
        self.assertEqual(r.hosts["H"].system_held_pages, 0)


if __name__ == "__main__":
    unittest.main()
