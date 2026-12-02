"""恢复模块单元测试：直接构造“初始页 + 已持久化日志 + 磁盘页镜像”输入。

重点覆盖题面要求的边界与接续：

* 页水位之前的记录跳过、水位之后的 update/CLR 重做；
* 链尾是一条“已持久化 CLR”时，从其 ``undo_next_lsn`` 接续，
  不为已补偿的更新第二次生成 CLR；
* 未完成事务被撤销后补写 Abort 终结记录；
* 空日志/全量水位的幂等恢复。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_kernel import (  # noqa: E402
    DiskState,
    DiskPage,
    RecoveryManager,
    make_abort,
    make_clr,
    make_commit,
    make_update,
)
from recovery_kernel.verification import verify_final_state  # noqa: E402


def build_resume_state(*, page_watermark: int, page_slots: dict) -> DiskState:
    """构造“崩溃发生在 T-A 第一条撤销步（CLR lsn5）持久化之后”的磁盘。

    日志布局（全局 LSN）：
      1  U(T-A,p7,s1) 1->10   事务前链 None
      2  U(T-B,p7,s2) 2->20   事务前链 None
      3  commit T-B
      4  U(T-A,p7,s3) 3->30   prev=1（T-A 链：U1 -> U4）
      5  CLR 补偿 U4：redo=3，undo_next=U4.prev=1，prev=4
    T-A 没有终结记录，是恢复的失败者；CLR5 已持久化但它对应的页落盘
    可能尚未发生（由 page_watermark/page_slots 描述磁盘镜像）。
    """

    u1 = make_update(1, "T-A", None, 7, 1, 1, 10)
    u2 = make_update(2, "T-B", None, 7, 2, 2, 20)
    c_b = make_commit(3, "T-B", prev_lsn=2)
    u4 = make_update(4, "T-A", prev_lsn=1, page_id=7, slot_id=3, before=3, after=30)
    clr5 = make_clr(5, "T-A", prev_lsn=4, target=u4, undo_next_lsn=u4.prev_lsn)
    disk = DiskState(
        pages={7: DiskPage(page_id=7, slots=dict(page_slots), page_lsn=page_watermark)},
        log=[u1, u2, c_b, u4, clr5],
    )
    return disk


INITIAL_7 = {7: {1: 1, 2: 2, 3: 3}}


class TestRedoWatermark(unittest.TestCase):
    def test_stale_page_redoes_updates_and_persisted_clr_then_resumes_undo(self):
        # 磁盘镜像停在水位 2：U1/U2 已反映（s1=10,s2=20），U4 与 CLR5 未反映。
        disk = build_resume_state(page_watermark=2, page_slots={1: 10, 2: 20, 3: 3})
        manager = RecoveryManager(disk)
        report = manager.recover()

        redone_lsns = [r.lsn for r in report.redone]
        self.assertEqual(redone_lsns, [4, 5])  # 水位之后的 U4 与 CLR5 被重做

        # 接续撤销：链尾是 CLR5 -> undo_next=1 -> 只需要为 U1 新建一条 CLR。
        self.assertEqual(len(report.clrs_written), 1)
        new_clr = report.clrs_written[0]
        self.assertEqual(new_clr.target_lsn, 1)
        self.assertEqual(new_clr.redo_value, 1)
        self.assertIsNone(new_clr.undo_next_lsn)
        # 新 CLR 的前链接到已持久化的链尾 CLR5。
        self.assertEqual(new_clr.prev_lsn, 5)

        # 失败者 T-A 被补写 Abort；已提交 T-B 不动。
        self.assertEqual(report.aborted_txns, ["T-A"])
        self.assertEqual(report.committed_txns, ["T-B"])
        terminal = disk.log[-1]
        self.assertEqual(terminal.kind, "abort")
        self.assertEqual(terminal.txn_id, "T-A")
        self.assertEqual(terminal.prev_lsn, new_clr.lsn)

        # 最终页：s1 由新 CLR 恢复为 1；s2 保留 T-B 的 20；
        # s3 由“早已持久化的 CLR5”恢复为 3（没有为 U4 再造 CLR）。
        self.assertEqual(disk.pages[7].slots, {1: 1, 2: 20, 3: 3})
        # 页水位跟随最后一个触及该页的记录——新 CLR(lsn6)；
        # 随后的 Abort(lsn7) 不带页，不推进页水位。
        self.assertEqual(disk.pages[7].page_lsn, new_clr.lsn)

        result = verify_final_state(disk, INITIAL_7)
        result.assert_ok()
        # U4 恰好只有 CLR5 一条补偿；U1 恰好只有新 CLR 一条。
        self.assertEqual(result.clr_counts[4], 1)
        self.assertEqual(result.clr_counts[1], 1)

    def test_current_watermark_skips_redo_but_chain_resume_still_works(self):
        # 磁盘页已随 CLR5 落盘：s3=3 且水位 5。
        disk = build_resume_state(page_watermark=5, page_slots={1: 10, 2: 20, 3: 3})
        report = RecoveryManager(disk).recover()
        # 没有任何记录超过水位 5（最后的记录就是 CLR5），重做集合为空。
        self.assertEqual(report.redone, [])
        self.assertEqual([c.target_lsn for c in report.clrs_written], [1])
        self.assertEqual(disk.pages[7].slots, {1: 1, 2: 20, 3: 3})
        verify_final_state(disk, INITIAL_7).assert_ok()

    def test_watermark_between_records_replays_only_tail(self):
        # 水位 4：U4 已随页落盘（s3=30），但 CLR5 未落盘。
        disk = build_resume_state(page_watermark=4, page_slots={1: 10, 2: 20, 3: 30})
        report = RecoveryManager(disk).recover()
        self.assertEqual([r.lsn for r in report.redone], [5])  # 只重做 CLR
        self.assertEqual(disk.pages[7].slots[3], 3)
        verify_final_state(disk, INITIAL_7).assert_ok()


class TestRecoveryBoundaries(unittest.TestCase):
    def test_empty_log_and_empty_pages(self):
        disk = DiskState(pages={}, log=[])
        report = RecoveryManager(disk).recover()
        self.assertEqual(report.redone, [])
        self.assertEqual(report.clrs_written, [])
        self.assertEqual(report.aborted_txns, [])
        # 再恢复一次仍然无记录、无异常。
        again = RecoveryManager(disk.snapshot()).recover()
        self.assertEqual(len(again.clrs_written), 0)

    def test_all_transactions_terminal_is_noop_and_idempotent(self):
        u = make_update(1, "T1", None, 1, 0, 100, 101)
        c = make_commit(2, "T1", prev_lsn=1)
        disk = DiskState(
            pages={1: DiskPage(1, {0: 101}, page_lsn=2)},
            log=[u, c],
        )
        report = RecoveryManager(disk).recover()
        self.assertEqual(report.redone, [])
        self.assertEqual(report.aborted_txns, [])
        self.assertEqual(len(disk.log), 2)
        verify_final_state(disk, {1: {0: 100}}).assert_ok()

    def test_loser_with_single_update_gets_clr_and_abort(self):
        u = make_update(1, "T9", None, 3, 0, 7, 99)
        disk = DiskState(pages={3: DiskPage(3, {0: 99}, page_lsn=1)}, log=[u])
        report = RecoveryManager(disk).recover()
        # 页水位已是 1，重做跳过 U；撤销仍需为它写 CLR。
        self.assertEqual([r.lsn for r in report.redone], [])
        self.assertEqual(len(report.clrs_written), 1)
        self.assertEqual(report.clrs_written[0].redo_value, 7)
        self.assertEqual(report.aborted_txns, ["T9"])
        self.assertEqual(disk.pages[3].slots[0], 7)
        # 日志结尾依次是 CLR(lsn2) 与 Abort(lsn3)。
        self.assertEqual([r.kind for r in disk.log], ["update", "clr", "abort"])
        verify_final_state(disk, {3: {0: 7}}).assert_ok()

    def test_crash_between_clr_persist_and_page_flush_resumes_without_dup(self):
        """显式模拟：恢复第一步 CLR 刚落盘即断电，重启后不得再造该 CLR。"""
        # 起点：只有一条未完成更新 U(lsn1)，磁盘页是旧镜像。
        u = make_update(1, "T1", None, 1, 0, 100, 101)
        disk = DiskState(pages={1: DiskPage(1, {0: 100}, page_lsn=0)}, log=[u])

        # 第一次恢复：在第 1 个断点（新 CLR 日志持久化后）断电。
        from recovery_kernel.simulator import run_recovery_once

        first = run_recovery_once(disk, crash_at=1, label="crash-after-clr")
        self.assertFalse(first.clean)
        self.assertEqual(first.crash_point.phase, "log")
        self.assertEqual([r.kind for r in disk.log], ["update", "clr"])
        clr_lsn = 2
        # 页尚未落盘。
        self.assertEqual(disk.pages[1].slots[0], 100)
        self.assertEqual(disk.pages[1].page_lsn, 0)

        # 第二次恢复：干净完成。
        second = run_recovery_once(disk, label="resume")
        self.assertTrue(second.clean, msg=[e for e in []])
        clrs = [r for r in disk.log if r.kind == "clr"]
        self.assertEqual(len(clrs), 1)  # 已持久化的 CLR 没有生成第二次
        self.assertEqual(clrs[0].lsn, clr_lsn)
        self.assertEqual(disk.pages[1].slots[0], 100)
        verify_final_state(disk, {1: {0: 100}}).assert_ok()


if __name__ == "__main__":
    unittest.main(verbosity=2)
