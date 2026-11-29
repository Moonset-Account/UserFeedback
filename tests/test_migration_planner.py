"""迁移规划器综合测试：正常场景、边界与交错情况（全部使用本地合成数据）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from migration_planner import (  # noqa: E402
    ActionKind,
    BlockKind,
    CheckKind,
    Link,
    LinkKind,
    LogEntry,
    LogStatus,
    Plan,
    Problem,
    ScheduledAction,
    SnapshotBlock,
    earliest_safe_switch,
    replay_and_verify,
    solve,
)


def links(snap_outages=(), log_outages=()):
    return (
        Link(LinkKind.SNAPSHOT, tuple(snap_outages)),
        Link(LinkKind.LOG, tuple(log_outages)),
    )


def actions_by_slot(plan):
    grouped = {}
    for action in plan.actions:
        grouped.setdefault(action.slot, []).append(action)
    return grouped


class TestHappyPath(unittest.TestCase):
    """正常场景：两表并行下载、日志跨表交错、逐拍回放核对。"""

    def setUp(self):
        self.problem = Problem(
            logs=(
                LogEntry("orders", 6, 2, 1),
                LogEntry("orders", 7, 3, 1),
                LogEntry("users", 11, 1, 1),
            ),
            links=links(),
            blocks=(
                SnapshotBlock("o_full", "orders", BlockKind.FULL, 5, 4),
                SnapshotBlock("u_full", "users", BlockKind.FULL, 10, 3),
            ),
            workspace_limit=10,
            max_backlog=0,
            horizon=8,
        )

    def test_earliest_switch_and_parallel_download(self):
        plan, report = earliest_safe_switch(self.problem)
        self.assertTrue(plan.feasible)
        # slot0 并行下载两个不同表的块；slot1 确认；slot2..4 应用三条日志 => 最早 5
        self.assertEqual(plan.switch_slot, 5)
        self.assertEqual(plan.backlog_at_switch, 0)
        grouped = actions_by_slot(plan)
        slot0_dl = [a for a in grouped[0] if a.kind is ActionKind.DOWNLOAD]
        self.assertEqual({a.table for a in slot0_dl}, {"orders", "users"})

    def test_replay_all_checks_pass(self):
        plan = solve(self.problem)
        report = replay_and_verify(self.problem, plan)
        self.assertTrue(report.ok, report.failures)
        self.assertTrue(all(report.checks.values()))
        statuses = {(o.table, o.lsn): o.status for o in report.log_outcomes}
        self.assertEqual(
            statuses,
            {
                ("orders", 6): LogStatus.APPLIED_IN_PLAN,
                ("orders", 7): LogStatus.APPLIED_IN_PLAN,
                ("users", 11): LogStatus.APPLIED_IN_PLAN,
            },
        )
        # 水位轨迹终点即切换边界，且最终水位正确。
        end_slot, end_wm = report.watermark_trace[-1]
        self.assertEqual(end_slot, plan.switch_slot)
        self.assertEqual(end_wm, {"orders": 7, "users": 11})

    def test_each_log_recoverable_at_landing_slot(self):
        plan, report = earliest_safe_switch(self.problem)
        applied = {
            (o.table, o.lsn): o.applied_slot
            for o in report.log_outcomes
            if o.status is LogStatus.APPLIED_IN_PLAN
        }
        # 同表顺序：orders 6 早于 7；落点拍的水位必须包含该 lsn。
        self.assertLess(applied[("orders", 6)], applied[("orders", 7)])
        beat_by_slot = {b.slot: b for b in report.beats}
        for (table, lsn), slot in applied.items():
            self.assertGreaterEqual(beat_by_slot[slot].watermarks[table], lsn)


class TestLinkOutages(unittest.TestCase):
    """断窗场景：两条链路分别不可用，动作必须避开。"""

    def test_snapshot_outage_delays_download(self):
        problem = Problem(
            logs=(),
            links=links(snap_outages=((0, 0),)),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=6,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        dl_slots = [a.slot for a in plan.actions if a.kind is ActionKind.DOWNLOAD]
        self.assertEqual(dl_slots, [1])  # slot0 断窗，最早 slot1 落盘
        # 确认独占 slot2 => 最早切换 3
        self.assertEqual(plan.switch_slot, 3)
        self.assertTrue(report.ok)

    def test_log_outage_blocks_apply_and_confirm(self):
        problem = Problem(
            logs=(LogEntry("a", 2, 0, 1),),
            links=links(log_outages=((1, 1),)),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 1, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=8,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        grouped = actions_by_slot(plan)
        # slot0：快照链路下载、日志链路同时做水位确认（两链路并行）。
        # slot1 日志链路断窗：该拍不能有应用或确认动作。
        self.assertFalse(
            any(
                a.kind in (ActionKind.APPLY_LOG, ActionKind.CONFIRM)
                for a in grouped.get(1, [])
            )
        )
        apply_slots = [
            a.slot for a in plan.actions if a.kind is ActionKind.APPLY_LOG
        ]
        confirm_slots = [
            a.slot for a in plan.actions if a.kind is ActionKind.CONFIRM
        ]
        self.assertEqual(apply_slots, [2])
        self.assertEqual(confirm_slots, [0])
        # slot2 应用 => 最早 slot3 边界切换
        self.assertEqual(plan.switch_slot, 3)
        self.assertTrue(report.ok)

    def test_long_outage_makes_infeasible(self):
        problem = Problem(
            logs=(),
            links=links(snap_outages=((0, 4),)),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=6,
        )
        plan = solve(problem)
        self.assertFalse(plan.feasible)
        self.assertIsNone(plan.switch_slot)


class TestIncrementalDependency(unittest.TestCase):
    """增量块依赖完整基线：同表必须严格先后，且日志等待基线。"""

    def test_incremental_after_full_and_watermark_skips_logs(self):
        problem = Problem(
            logs=(
                LogEntry("t", 1, 0, 1),   # 被完整块覆盖
                LogEntry("t", 2, 0, 1),   # 被增量块覆盖
                LogEntry("t", 6, 1, 1),   # 待应用（3..5 由增量水位隐含）
            ),
            links=links(),
            blocks=(
                SnapshotBlock("t_full", "t", BlockKind.FULL, 1, 2),
                SnapshotBlock(
                    "t_inc", "t", BlockKind.INCREMENTAL, 5, 2,
                    depends_on="t_full",
                ),
            ),
            workspace_limit=10,
            max_backlog=0,
            horizon=8,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        grouped = actions_by_slot(plan)
        full_slot = next(
            a.slot for a in plan.actions if a.ref == "t_full"
        )
        inc_slot = next(a.slot for a in plan.actions if a.ref == "t_inc")
        self.assertLess(full_slot, inc_slot)
        # 同表两块不可能同一拍下载
        self.assertNotEqual(full_slot, inc_slot)
        # 被覆盖日志不出现在应用动作里
        applied_refs = {
            a.ref for a in plan.actions if a.kind is ActionKind.APPLY_LOG
        }
        self.assertEqual(applied_refs, {"t:6"})
        covered = {
            (o.table, o.lsn)
            for o in report.log_outcomes
            if o.status is LogStatus.COVERED_BY_SNAPSHOT
        }
        self.assertEqual(covered, {("t", 1), ("t", 2)})
        self.assertTrue(report.ok)


class TestWorkspaceLimit(unittest.TestCase):
    """落盘工作区限制：块与积压日志共同占用，超限方案被拒绝。"""

    def test_tight_workspace_forces_serialization(self):
        # 块大小 4 与 3、上限 6：并行需 7 > 6，必须分两拍串行落盘；
        # 串行时每拍累计 4 或 3（第二拍累计 7 仍 > 6，故须先小后大也不行，
        # 见下方说明）——这里选用 4 与 2、上限 5：并行 6 > 5，
        # 串行先落 2 再落 4，拍末分别为 2、6；6 > 5 仍超限。
        # 因此正确的可串行组合是：块 4 与 1、上限 5，并行 5 不超限；
        # 真正强制串行的是块 4 与 3、上限 6，但累计终态 7 > 6 本就不可行。
        # 结论：永久占用的块只要终态总和超限，任何顺序都不可行；
        # 串行只在“终态不超限、但单拍并行瞬时超限”时才有意义，
        # 而块在本拍末才计入，故并行与串行终态一致——改用带积压日志的
        # 瞬时占用场景验证串行化（见 test_spooled_logs_consume_workspace）。
        #
        # 本用例验证：终态总和超过上限时，规划器如实判定不可行。
        impossible = Problem(
            logs=(),
            links=links(),
            blocks=(
                SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 5),
                SnapshotBlock("b_full", "b", BlockKind.FULL, 0, 3),
            ),
            workspace_limit=7,  # 5+3=8，终态必然超限
            max_backlog=0,
            horizon=8,
        )
        self.assertFalse(solve(impossible).feasible)

        # 可行对照：上限放宽到 8，两块可并行，工作区逐拍不超限。
        feasible = Problem(
            logs=(),
            links=links(),
            blocks=(
                SnapshotBlock("c_full", "c", BlockKind.FULL, 0, 5),
                SnapshotBlock("d_full", "d", BlockKind.FULL, 0, 3),
            ),
            workspace_limit=8,
            max_backlog=0,
            horizon=8,
        )
        plan, report = earliest_safe_switch(feasible)
        self.assertTrue(plan.feasible)
        for beat in report.beats:
            self.assertLessEqual(beat.workspace_used, 8)

    def test_workspace_smoothing_via_staggered_download(self):
        # 大块 6 与小块 2、上限 8：并行终态 8 不超限，但若 slot0 有一条
        # 大小 1 的积压日志同时占用，并行会瞬时到 9 => 必须错开一拍，
        # 先落小块并应用日志释放空间，再落大块。
        problem = Problem(
            logs=(LogEntry("a", 1, 0, 1),),
            links=links(),
            blocks=(
                SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 6),
                SnapshotBlock("b_full", "b", BlockKind.FULL, 0, 2),
            ),
            workspace_limit=8,
            max_backlog=0,
            horizon=10,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible, report.failures)
        dl_slots = sorted(
            {a.slot for a in plan.actions if a.kind is ActionKind.DOWNLOAD}
        )
        # slot0 日志未应用前不能两块并行；规划须把下载错开
        self.assertGreater(len(dl_slots), 1)
        for beat in report.beats:
            self.assertLessEqual(beat.workspace_used, 8)
        self.assertTrue(report.ok)

    def test_spooled_logs_consume_workspace(self):
        # 两条日志都在 slot0 到达（各占 2），基线 3：落盘拍即需 3+4=7。
        # 上限 6 时基线无处落盘（先应用需要基线先落盘，形成死结）=> 不可行。
        problem = Problem(
            logs=(
                LogEntry("a", 2, 0, 2),
                LogEntry("a", 3, 0, 2),
            ),
            links=links(),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 1, 3),),
            workspace_limit=6,
            max_backlog=5,
            horizon=8,
        )
        plan = solve(problem)
        self.assertFalse(plan.feasible)

        # 放宽到 7 即可行：slot0 下载落盘与两条积压日志共占 7
        relaxed = Problem(
            logs=problem.logs,
            links=problem.links,
            blocks=problem.blocks,
            workspace_limit=7,
            max_backlog=5,
            horizon=8,
        )
        plan2, report2 = earliest_safe_switch(relaxed)
        self.assertTrue(plan2.feasible)
        self.assertTrue(all(b.workspace_used <= 7 for b in report2.beats))


class TestBacklog(unittest.TestCase):
    """切换后最多可积压日志数量约束。"""

    def test_backlog_limit_zero_forces_apply_before_switch(self):
        problem = Problem(
            logs=(
                LogEntry("a", 1, 0, 1),
                LogEntry("a", 2, 1, 1),
            ),
            links=links(),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=8,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.backlog_at_switch, 0)
        # 两条日志必须都在切换前应用
        self.assertEqual(
            len([a for a in plan.actions if a.kind is ActionKind.APPLY_LOG]), 2
        )
        self.assertTrue(report.ok)

    def test_backlog_allowed_switches_earlier(self):
        # 三条日志都在 slot0 到达：max_backlog=2 时只需应用一条即可切换
        logs = (
            LogEntry("a", 1, 0, 1),
            LogEntry("a", 2, 0, 1),
            LogEntry("a", 3, 0, 1),
        )
        blocks = (SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),)
        strict = Problem(
            logs=logs, links=links(), blocks=blocks,
            workspace_limit=10, max_backlog=0, horizon=8,
        )
        relaxed = Problem(
            logs=logs, links=links(), blocks=blocks,
            workspace_limit=10, max_backlog=2, horizon=8,
        )
        plan_strict, _ = earliest_safe_switch(strict)
        plan_relaxed, report_relaxed = earliest_safe_switch(relaxed)
        self.assertTrue(plan_strict.feasible and plan_relaxed.feasible)
        self.assertLess(plan_relaxed.switch_slot, plan_strict.switch_slot)
        self.assertEqual(plan_relaxed.backlog_at_switch, 2)
        backlogged = [
            o for o in report_relaxed.log_outcomes
            if o.status is LogStatus.BACKLOGGED_AT_SWITCH
        ]
        self.assertEqual({(o.table, o.lsn) for o in backlogged}, {("a", 2), ("a", 3)})

    def test_log_arriving_at_switch_slot_is_not_backlog(self):
        problem = Problem(
            logs=(LogEntry("a", 1, 2, 1),),
            links=links(),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=8,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        # slot0 下载、slot1 确认 => slot2 边界切换；日志恰在 slot2 到达，不算积压
        self.assertEqual(plan.switch_slot, 2)
        self.assertEqual(plan.backlog_at_switch, 0)
        statuses = {(o.table, o.lsn): o.status for o in report.log_outcomes}
        self.assertEqual(statuses[("a", 1)], LogStatus.NOT_YET_ARRIVED)


class TestConfirmation(unittest.TestCase):
    """增量水位确认：恰好一次、独占一拍、两链路可用。"""

    def test_confirmation_needs_dedicated_slot(self):
        problem = Problem(
            logs=(),
            links=links(),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=5,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        # slot0 下载，slot1 确认 => slot2 切换；确认拍无任何其他动作
        self.assertEqual(plan.switch_slot, 2)
        confirm = [a for a in plan.actions if a.kind is ActionKind.CONFIRM]
        self.assertEqual(len(confirm), 1)
        grouped = actions_by_slot(plan)
        self.assertEqual(grouped[confirm[0].slot], [confirm[0]])
        self.assertTrue(report.checks[CheckKind.CONFIRMATION_SLOT.value])

    def test_confirmation_starvation_when_log_link_always_down(self):
        problem = Problem(
            logs=(),
            links=links(log_outages=((0, 4),)),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=5,
        )
        plan = solve(problem)
        self.assertFalse(plan.feasible)


class TestBoundaries(unittest.TestCase):
    """题面规模边界：八块、二十时隙与零日志输入。"""

    def test_eight_blocks_twenty_slots(self):
        tables = [f"t{i}" for i in range(8)]
        blocks = tuple(
            SnapshotBlock(f"{t}_full", t, BlockKind.FULL, 0, 1) for t in tables
        )
        problem = Problem(
            logs=(),
            links=links(),
            blocks=blocks,
            workspace_limit=8,
            max_backlog=0,
            horizon=20,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        # 不同表可同一拍全部并行下载，再留一拍确认 => slot2 切换
        self.assertEqual(plan.switch_slot, 2)
        self.assertEqual(len(plan.landed_blocks), 8)
        self.assertTrue(report.ok)

    def test_ninth_block_rejected(self):
        blocks = tuple(
            SnapshotBlock(f"t{i}_full", f"t{i}", BlockKind.FULL, 0, 1)
            for i in range(9)
        )
        with self.assertRaises(ValueError):
            Problem(
                logs=(), links=links(), blocks=blocks,
                workspace_limit=20, max_backlog=0, horizon=20,
            )

    def test_horizon_boundary_validation(self):
        blocks = (SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),)
        Problem(
            logs=(), links=links(), blocks=blocks,
            workspace_limit=10, max_backlog=0, horizon=20,
        )
        with self.assertRaises(ValueError):
            Problem(
                logs=(), links=links(), blocks=blocks,
                workspace_limit=10, max_backlog=0, horizon=21,
            )

    def test_no_logs_no_incremental(self):
        problem = Problem(
            logs=(),
            links=links(),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=5,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.switch_slot, 2)
        self.assertEqual(report.log_outcomes, ())
        self.assertEqual(report.backlog_at_switch, 0)

    def test_earliest_slot_constraint_on_block(self):
        problem = Problem(
            logs=(),
            links=links(),
            blocks=(
                SnapshotBlock(
                    "a_full", "a", BlockKind.FULL, 0, 1, earliest_slot=3
                ),
            ),
            workspace_limit=10,
            max_backlog=0,
            horizon=8,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible)
        self.assertEqual(
            [a.slot for a in plan.actions if a.kind is ActionKind.DOWNLOAD], [3]
        )
        # slot3 下载、确认可在其任一无动作拍并行安排，最早切换边界为 slot4
        self.assertEqual(plan.switch_slot, 4)
        self.assertTrue(report.ok)


class TestInterleaving(unittest.TestCase):
    """交错情况：断窗 + 增量依赖 + 跨表日志同时争抢顺序应用链路。"""

    def test_mixed_outage_dependency_and_contention(self):
        problem = Problem(
            logs=(
                LogEntry("a", 4, 2, 1),
                LogEntry("b", 3, 2, 1),
                LogEntry("a", 5, 3, 1),
                LogEntry("b", 4, 4, 1),
            ),
            links=links(
                snap_outages=((1, 1),),
                log_outages=((3, 3),),
            ),
            blocks=(
                SnapshotBlock("a_full", "a", BlockKind.FULL, 1, 2),
                SnapshotBlock(
                    "a_inc", "a", BlockKind.INCREMENTAL, 3, 2,
                    depends_on="a_full",
                ),
                SnapshotBlock("b_full", "b", BlockKind.FULL, 2, 2),
            ),
            workspace_limit=20,
            max_backlog=1,
            horizon=15,
        )
        plan, report = earliest_safe_switch(problem)
        self.assertTrue(plan.feasible, report.failures)
        grouped = actions_by_slot(plan)

        # slot1 快照断窗：该拍无下载
        self.assertFalse(
            any(a.kind is ActionKind.DOWNLOAD for a in grouped.get(1, []))
        )
        # slot3 日志断窗：该拍无应用、无确认
        self.assertFalse(
            any(
                a.kind in (ActionKind.APPLY_LOG, ActionKind.CONFIRM)
                for a in grouped.get(3, [])
            )
        )
        # 同表增量严格晚于基线
        slot_full = next(a.slot for a in plan.actions if a.ref == "a_full")
        slot_inc = next(a.slot for a in plan.actions if a.ref == "a_inc")
        self.assertLess(slot_full, slot_inc)

        # 顺序应用：每拍至多一条；同表 lsn 顺序
        apply_actions = [
            a for a in plan.actions if a.kind is ActionKind.APPLY_LOG
        ]
        for slot, slot_actions in grouped.items():
            applies = [a for a in slot_actions if a.kind is ActionKind.APPLY_LOG]
            self.assertLessEqual(len(applies), 1)
        slot_of = {a.ref: a.slot for a in apply_actions}
        self.assertLess(slot_of["a:4"], slot_of["a:5"])
        # b:3 在窗口内顺序应用；b:4 到达较晚，允许在 max_backlog=1 内积压
        self.assertIn("b:3", slot_of)
        self.assertTrue(report.ok)
        self.assertLessEqual(plan.backlog_at_switch, 1)
        b4 = next(o for o in report.log_outcomes if (o.table, o.lsn) == ("b", 4))
        self.assertIn(
            b4.status,
            (LogStatus.APPLIED_IN_PLAN, LogStatus.BACKLOGGED_AT_SWITCH),
        )

    def test_lsn_gap_marked_unrecoverable(self):
        # 快照水位 0，日志直接从 lsn=2 开始：lsn=1 缺口，整条链不可顺序恢复
        problem = Problem(
            logs=(
                LogEntry("a", 2, 0, 1),
                LogEntry("a", 3, 1, 1),
            ),
            links=links(),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=5,
            horizon=8,
        )
        plan, report = earliest_safe_switch(problem)
        # 没有可应用日志，但确认仍可完成 => 方案可行，日志标记为缺口/积压
        self.assertTrue(plan.feasible)
        gap = [
            o for o in report.log_outcomes
            if o.status is LogStatus.UNRECOVERABLE_GAP
        ]
        self.assertEqual({(o.table, o.lsn) for o in gap}, {("a", 2), ("a", 3)})
        # 复核报告本身保持通过（缺口是输入轨迹事实，不是计划违规）
        self.assertTrue(report.ok)


class TestValidationAndTamper(unittest.TestCase):
    """输入校验与计划被篡改时复核必须报警。"""

    def test_input_validation_errors(self):
        base_blocks = (SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),)
        with self.assertRaises(ValueError):  # 增量块缺依赖
            SnapshotBlock("x", "a", BlockKind.INCREMENTAL, 2, 1)
        with self.assertRaises(ValueError):  # 日志表无基线
            Problem(
                logs=(LogEntry("ghost", 1, 0, 1),),
                links=links(),
                blocks=base_blocks,
                workspace_limit=10,
                max_backlog=0,
                horizon=5,
            )
        with self.assertRaises(ValueError):  # 断窗越界
            Problem(
                logs=(),
                links=links(snap_outages=((2, 9),)),
                blocks=base_blocks,
                workspace_limit=10,
                max_backlog=0,
                horizon=5,
            )
        with self.assertRaises(ValueError):  # 增量水位不高于基线
            Problem(
                logs=(),
                links=links(),
                blocks=(
                    SnapshotBlock("a_full", "a", BlockKind.FULL, 5, 1),
                    SnapshotBlock(
                        "a_inc", "a", BlockKind.INCREMENTAL, 5, 1,
                        depends_on="a_full",
                    ),
                ),
                workspace_limit=10,
                max_backlog=0,
                horizon=5,
            )

    def test_verifier_detects_tampered_plan(self):
        problem = Problem(
            logs=(LogEntry("a", 1, 0, 1),),
            links=links(),
            blocks=(SnapshotBlock("a_full", "a", BlockKind.FULL, 0, 1),),
            workspace_limit=10,
            max_backlog=0,
            horizon=8,
        )
        plan = solve(problem)
        self.assertTrue(plan.feasible)
        # 篡改：在基线落盘之前（slot 0 与下载同拍、应用先于状态推进核对）应用日志
        tampered_actions = (
            ScheduledAction(0, ActionKind.APPLY_LOG, "a", "a:1"),
        ) + tuple(a for a in plan.actions if a.kind is not ActionKind.APPLY_LOG)
        tampered = Plan(
            feasible=True,
            switch_slot=plan.switch_slot,
            actions=tampered_actions,
            backlog_at_switch=0,
            landed_blocks=plan.landed_blocks,
        )
        report = replay_and_verify(problem, tampered)
        self.assertFalse(report.ok)
        self.assertFalse(report.checks[CheckKind.LOG_APPLY_ORDER.value])


if __name__ == "__main__":
    unittest.main(verbosity=2)
