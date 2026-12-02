"""断点矩阵测试：对每个可选断电点重启，并叠加恢复阶段的再次断电。

这是题面验收条件的主测试：

* 无故障轨迹给出全部可选断点（日志刚落盘 / 某张页刚落盘）；
* 对每个主断点 k：在 k 断电后重启并干净恢复，逐条断言不变量；
* 对恢复过程中的每个断点 j：在恢复第 j 个断点再次断电，再重启收尾；
* 对每个主断点跑“每次恢复都在首个断点断电”的重复链，验证已持久化
  CLR 永不重复生成、多次重启后收敛；
* 对代表性崩溃状态做深度优先调度枚举（带预算与状态去重），所有叶都合法；
* 所有事务均已结束的尾部断点，其最终提交映像必须与无故障参照完全相同。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_kernel.simulator import (  # noqa: E402
    DEMO_FINAL_PAGES,
    breakpoint_matrix,
    demo_initial_pages,
    demo_script,
    explore_recovery_tree,
    run_recovery_once,
    run_script_at_crash,
    trace_clean_run,
)
from recovery_kernel.verification import verify_final_state  # noqa: E402

INITIAL = demo_initial_pages()


class TestDemoTrace(unittest.TestCase):
    def test_trace_catalogs_log_and_page_breakpoints(self):
        trace = trace_clean_run(INITIAL, demo_script)
        events = trace.events
        self.assertEqual(len(events), 19)
        log_points = [e for e in events if e.phase == "log"]
        page_points = [e for e in events if e.phase == "page"]
        # 11 条日志记录（4 更新事务共 6 条 update + commit*3 + abort*1 + clr*1
        # 等等：update 共 6 条（T1 1 + T2 2 + T3 1 + T4 2），
        # 终结记录 commit T1/T2/T4 = 3，abort T3 = 1，CLR T3 = 1 => 11。
        self.assertEqual(len(log_points), 11)
        self.assertEqual(len(page_points), 8)
        # 关键断点语义。
        by_seq = {e.seq: e for e in events}
        self.assertEqual(by_seq[1].record_kind, "update")
        self.assertEqual(by_seq[3].phase, "page")
        self.assertEqual(by_seq[3].page_id, 1)
        self.assertEqual(by_seq[3].page_lsn, 2)
        self.assertEqual(by_seq[10].record_kind, "clr")
        self.assertEqual(by_seq[10].lsn, 7)
        self.assertEqual(by_seq[12].record_kind, "abort")
        self.assertEqual(by_seq[17].record_kind, "commit")
        # 干净参照的最终映像就是脚本意图。
        self.assertEqual(trace.disk.pages[1].slots, DEMO_FINAL_PAGES[1])
        self.assertEqual(trace.disk.pages[2].slots, DEMO_FINAL_PAGES[2])
        verify_final_state(trace.disk, INITIAL).assert_ok()


class TestEveryMainBreakpointRestart(unittest.TestCase):
    """对轨迹中的每个断点单独断电、重启、恢复、校验。"""

    def test_each_ordinal_recovers_to_valid_state(self):
        trace = trace_clean_run(INITIAL, demo_script)
        total = len(trace.events)
        checked = 0
        for k in range(1, total + 1):
            with self.subTest(main_breakpoint=k):
                crashed = run_script_at_crash(INITIAL, demo_script, k)
                self.assertFalse(crashed.clean, msg=f"断点 {k} 未触发断电")
                self.assertIsNotNone(crashed.crash_point)
                recovered = run_recovery_once(crashed.disk)
                self.assertTrue(recovered.clean,
                                msg=f"main#{k} 恢复未干净完成："
                                    f"{[e.point_id for e in recovered.events]}")
                result = verify_final_state(recovered.disk, INITIAL)
                result.assert_ok()
                checked += 1
        self.assertEqual(checked, total)


class TestBreakpointMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = breakpoint_matrix(INITIAL, demo_script)

    def test_matrix_scale_and_coverage(self):
        s = self.summary
        self.assertEqual(s.main_breakpoints, 19)
        # 每个主断点至少有 direct + probe + chain 三个叶；
        # 另有 55 个“恢复内单断点再断电”分支（见 smoke 计数，这里只设下界）。
        self.assertGreaterEqual(len(s.leaves), 3 * 19 + 40)
        self.assertEqual(s.chain_leaves, 19)
        self.assertGreaterEqual(s.recovery_breakpoints_covered, 40)

    def test_every_matrix_leaf_satisfies_invariants(self):
        for leaf in self.summary.leaves:
            with self.subTest(leaf=leaf.description):
                result = verify_final_state(leaf.disk, INITIAL)
                if not result.ok:
                    self.fail(
                        f"{leaf.description} 校验失败：\n" + "\n".join(result.errors)
                    )

    def test_no_duplicate_clr_in_any_leaf(self):
        for leaf in self.summary.leaves:
            counts: dict[int, int] = {}
            for r in leaf.disk.log:
                if r.kind == "clr":
                    counts[r.target_lsn] = counts.get(r.target_lsn, 0) + 1
            dupes = {t: c for t, c in counts.items() if c > 1}
            self.assertEqual(dupes, {}, msg=f"{leaf.description} 出现重复 CLR：{dupes}")


class TestRepeatedCrashChains(unittest.TestCase):
    def test_first_event_chain_at_early_breakpoint_converges_with_one_clr(self):
        # k=1：断电在第一条 update 日志之后。此后每次恢复都在其首个断点断电，
        # 应经历 “CLR 日志 -> Abort 日志 -> 页落盘” 三轮断电后收敛。
        crashed = run_script_at_crash(INITIAL, demo_script, 1)
        disk = crashed.disk
        rounds = 0
        for _ in range(12):
            attempt = run_recovery_once(disk, crash_at=1, label="chain-k1")
            if attempt.clean:
                break
            rounds += 1
        self.assertGreaterEqual(rounds, 2)  # 至少在 CLR、Abort 两个日志断点反复断电
        final = run_recovery_once(disk, label="chain-k1-final")
        self.assertTrue(final.clean)
        verify_final_state(disk, INITIAL).assert_ok()
        # T1 的唯一更新 lsn=1 只允许有一条 CLR。
        clr_targets = [r.target_lsn for r in disk.log if r.kind == "clr"]
        self.assertEqual(clr_targets.count(1), 1)
        # 最终状态等价于“T1 被撤销、其余事务从未发生”的前缀语义。
        self.assertEqual(disk.pages[1].slots[0], 100)

    def test_chain_at_clr_breakpoint_does_not_regenerate_persisted_clr(self):
        # k=10：主脚本正好在 T3 的 CLR(lsn7) 刚持久化后断电。
        crashed = run_script_at_crash(INITIAL, demo_script, 10)
        disk = crashed.disk
        self.assertEqual(disk.log[-1].kind, "clr")
        self.assertEqual(disk.log[-1].lsn, 7)
        rounds = 0
        for _ in range(12):
            attempt = run_recovery_once(disk, crash_at=1, label="chain-k10")
            if attempt.clean:
                break
            rounds += 1
        final = run_recovery_once(disk)
        self.assertTrue(final.clean)
        verify_final_state(disk, INITIAL).assert_ok()
        # T3 的更新 lsn=6 已有 CLR lsn7；恢复链接续时绝不能再生成第二条。
        clrs_for_u4 = [r for r in disk.log if r.kind == "clr" and r.target_lsn == 6]
        self.assertEqual(len(clrs_for_u4), 1)
        self.assertEqual(clrs_for_u4[0].lsn, 7)
        # T3 最终有 Abort 终结记录，p1/s2 恢复 300。
        self.assertEqual(disk.pages[1].slots[2], 300)
        self.assertTrue(any(r.kind == "abort" and r.txn_id == "T3" for r in disk.log))


class TestLateBreakpointsMatchReference(unittest.TestCase):
    def test_post_commit_breakpoints_yield_reference_image(self):
        # 断点 17=commit T4 日志刚落盘；18/19=提交后的两次页落盘。
        for k in (17, 18, 19):
            with self.subTest(late_breakpoint=k):
                crashed = run_script_at_crash(INITIAL, demo_script, k)
                recovered = run_recovery_once(crashed.disk)
                self.assertTrue(recovered.clean)
                self.assertEqual(recovered.disk.pages[1].slots, DEMO_FINAL_PAGES[1])
                self.assertEqual(recovered.disk.pages[2].slots, DEMO_FINAL_PAGES[2])
                result = verify_final_state(recovered.disk, INITIAL)
                result.assert_ok()
                # 四个事务全部有终结记录，且无新增 CLR（脚本内 T3 的 CLR 除外）。
                terminals = {r.txn_id: r.kind for r in recovered.disk.log
                             if r.kind in ("commit", "abort")}
                self.assertEqual(terminals, {
                    "T1": "commit", "T2": "commit",
                    "T3": "abort", "T4": "commit",
                })


class TestDfsSchedules(unittest.TestCase):
    def test_depth_first_tree_leaves_all_valid(self):
        total_leaves = 0
        for k in (1, 3, 10, 15):
            crashed = run_script_at_crash(INITIAL, demo_script, k)
            leaves = explore_recovery_tree(
                crashed.disk, max_leaves=400, max_depth=12
            )
            self.assertGreater(len(leaves), 0)
            total_leaves += len(leaves)
            for leaf in leaves:
                result = verify_final_state(leaf.disk, INITIAL)
                if not result.ok:
                    self.fail(
                        f"DFS k={k} path={leaf.description} 失败：\n"
                        + "\n".join(result.errors)
                    )
        self.assertGreaterEqual(total_leaves, 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
