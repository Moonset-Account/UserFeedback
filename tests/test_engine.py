"""执行引擎测试：正常提交、同页异槽交错、正常终止的 CLR 链与 WAL 顺序。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_kernel import (  # noqa: E402
    DatabaseEngine,
    FaultInjector,
    build_disk,
)
from recovery_kernel.verification import verify_final_state  # noqa: E402


def make_engine(initial=None, injector=None):
    disk = build_disk(initial or {1: {0: 100, 1: 200}})
    return disk, DatabaseEngine(disk, injector)


class TestEngineCommit(unittest.TestCase):
    def test_commit_update_flush_sequence_and_values(self):
        disk, eng = make_engine({1: {0: 100}})
        inj = eng.faults
        eng.begin("T1")
        u = eng.update("T1", 1, 0, 101)
        self.assertEqual(u.before, 100)
        self.assertEqual(u.after, 101)
        self.assertIsNone(u.prev_lsn)
        # 日志记录已持久化，但页尚未落盘：磁盘镜像仍是旧值、旧水位。
        self.assertEqual(disk.pages[1].slots[0], 100)
        self.assertEqual(disk.pages[1].page_lsn, 0)
        # 缓冲页已是新值且水位推进到该 LSN。
        self.assertEqual(eng.slot_value(1, 0), 101)
        self.assertEqual(eng.cache[1].page_lsn, u.lsn)

        eng.flush_page(1)
        self.assertEqual(disk.pages[1].slots[0], 101)
        self.assertEqual(disk.pages[1].page_lsn, u.lsn)

        c = eng.commit("T1")
        self.assertEqual(c.prev_lsn, u.lsn)
        self.assertEqual(c.lsn, u.lsn + 1)

        # 断点顺序：log(update) -> page flush -> log(commit)
        kinds = [(e.phase, e.kind) for e in inj.events]
        self.assertEqual(kinds, [
            ("log", "log_record"),
            ("page", "page_flush"),
            ("log", "log_record"),
        ])
        self.assertEqual([e.record_kind for e in inj.events if e.phase == "log"],
                         ["update", "commit"])

        result = verify_final_state(disk, {1: {0: 100}})
        result.assert_ok()
        self.assertEqual(disk.pages[1].slots[0], 101)

    def test_two_txns_sequentially_update_different_slots_same_page(self):
        initial = {1: {0: 100, 1: 200, 2: 300}}
        disk, eng = make_engine(initial)
        eng.begin("T1")
        eng.update("T1", 1, 0, 111)
        eng.begin("T2")
        eng.update("T2", 1, 1, 222)
        # 两次更新后只落一次盘：页水位应是第二条记录的 LSN=2，两个槽都新。
        eng.flush_page(1)
        page = disk.pages[1]
        self.assertEqual(page.page_lsn, 2)
        self.assertEqual(page.slots, {0: 111, 1: 222, 2: 300})
        eng.commit("T1")
        eng.commit("T2")
        result = verify_final_state(disk, initial)
        result.assert_ok()
        self.assertEqual(page.slots, {0: 111, 1: 222, 2: 300})


class TestEngineGracefulAbort(unittest.TestCase):
    def test_abort_chain_restores_values_and_writes_clrs_in_reverse(self):
        initial = {1: {0: 10, 1: 20, 2: 30}}
        disk, eng = make_engine(initial)
        inj = eng.faults
        eng.begin("T3")
        u1 = eng.update("T3", 1, 0, 11)   # lsn1, prev=None
        u2 = eng.update("T3", 1, 1, 22)   # lsn2, prev=1
        u3 = eng.update("T3", 1, 2, 33)   # lsn3, prev=2
        eng.flush_page(1)                 # wm=3，三个槽都是新值
        self.assertEqual(disk.pages[1].slots, {0: 11, 1: 22, 2: 33})

        terminal = eng.abort("T3")
        self.assertEqual(terminal.kind, "abort")

        clrs = [r for r in disk.log if r.kind == "clr"]
        self.assertEqual([c.target_lsn for c in clrs], [3, 2, 1])  # 逆序补偿
        by_target = {c.target_lsn: c for c in clrs}
        self.assertEqual(by_target[3].redo_value, 30)
        self.assertEqual(by_target[3].undo_next_lsn, 2)
        self.assertEqual(by_target[2].redo_value, 20)
        self.assertEqual(by_target[2].undo_next_lsn, 1)
        self.assertEqual(by_target[1].redo_value, 10)
        self.assertIsNone(by_target[1].undo_next_lsn)
        # CLR 的事务前链首尾相接：第一条 CLR.prev=链尾 u3.lsn=3，
        # 其后每条 CLR 指向上一条 CLR。
        self.assertEqual(clrs[0].prev_lsn, 3)
        self.assertEqual(clrs[1].prev_lsn, clrs[0].lsn)
        self.assertEqual(clrs[2].prev_lsn, clrs[1].lsn)
        self.assertEqual(terminal.prev_lsn, clrs[2].lsn)

        # 最终页恢复为初始值，水位推进到最后一条 CLR。
        page = disk.pages[1]
        self.assertEqual(page.slots, {0: 10, 1: 20, 2: 30})
        self.assertEqual(page.page_lsn, clrs[2].lsn)

        # 每一步的断点顺序必须是 CLR 日志先于该页落盘。
        seq = [(e.seq, e.phase, e.point_id) for e in inj.events]
        abort_phase = [e for e in inj.events if e.seq >= 5]  # 3 updates + 1 flush 之后
        pattern = [(e.phase, e.record_kind or e.kind) for e in abort_phase]
        self.assertEqual(
            pattern,
            [
                ("log", "clr"), ("page", "page_flush"),
                ("log", "clr"), ("page", "page_flush"),
                ("log", "clr"), ("page", "page_flush"),
                ("log", "abort"),
            ],
        )

        result = verify_final_state(disk, initial)
        result.assert_ok()

    def test_abort_without_updates_only_writes_terminal(self):
        disk, eng = make_engine({1: {0: 1}})
        eng.begin("T-empty")
        term = eng.abort("T-empty")
        self.assertEqual(term.kind, "abort")
        self.assertEqual([r.kind for r in disk.log], ["abort"])
        result = verify_final_state(disk, {1: {0: 1}})
        result.assert_ok()


class TestFaultInjection(unittest.TestCase):
    def test_crash_after_log_persist_keeps_record_but_not_page(self):
        initial = {1: {0: 100}}
        disk = build_disk(initial)
        inj = FaultInjector(crash_at=1)  # 第一个断点 = update 日志刚持久化
        eng = DatabaseEngine(disk, inj)
        eng.begin("T1")
        with self.assertRaises(Exception) as ctx:
            eng.update("T1", 1, 0, 101)
        self.assertEqual(ctx.exception.point.phase, "log")
        # 日志记录已在稳定日志中。
        self.assertEqual([r.kind for r in disk.log], ["update"])
        # 页从未落盘：磁盘镜像保持初始旧值与水位 0。
        self.assertEqual(disk.pages[1].slots[0], 100)
        self.assertEqual(disk.pages[1].page_lsn, 0)

    def test_crash_after_page_flush_keeps_new_image(self):
        initial = {1: {0: 100}}
        disk = build_disk(initial)
        inj = FaultInjector(crash_at=2)  # 1=update log, 2=page flush
        eng = DatabaseEngine(disk, inj)
        eng.begin("T1")
        eng.update("T1", 1, 0, 101)
        with self.assertRaises(Exception):
            eng.flush_page(1)
        self.assertEqual(disk.pages[1].slots[0], 101)
        self.assertEqual(disk.pages[1].page_lsn, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
