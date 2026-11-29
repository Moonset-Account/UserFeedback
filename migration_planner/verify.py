"""独立回放与复核：不信任规划器内部状态，按计划逐拍重算。

复核内容（每项一条 CheckResult）：
  1. 所有动作时隙落在 [0, switch_slot)；
  2. 断窗内不调度对应链路动作；
  3. 快照链路同表每拍至多一个下载、全局块数不超过八个；
  4. 下载依赖：增量块只能在其完整基线落盘之后下载，且不早于 earliest_slot；
  5. 工作区：每拍末“已落盘块 + 已到达未应用日志”不超过 workspace_limit；
  6. 日志应用：每拍至多一条、基线已落盘、lsn 恰好为当前水位 + 1、日志已到达；
  7. 确认动作：恰好一次、独占一拍且两链路当时均可用；
  8. 切换前全部块落盘，积压条数 <= max_backlog；
  9. 每条日志的可恢复性结论与重放水位一致（含 lsn 缺口检测）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .model import (
    ActionKind,
    LinkKind,
    LogEntry,
    LogStatus,
    Problem,
    SnapshotBlock,
)
from .planner import Plan, ScheduledAction


class CheckKind(str, Enum):
    ACTION_SLOT_RANGE = "action_slot_range"
    LINK_OUTAGE = "link_outage"
    DOWNLOAD_PARALLELISM = "download_parallelism"
    DOWNLOAD_DEPENDENCY = "download_dependency"
    WORKSPACE_LIMIT = "workspace_limit"
    LOG_APPLY_ORDER = "log_apply_order"
    CONFIRMATION_SLOT = "confirmation_slot"
    SWITCH_READINESS = "switch_readiness"
    LOG_RECOVERABILITY = "log_recoverability"


@dataclass(frozen=True)
class LogOutcome:
    """单条日志的回放结论。"""

    table: str
    lsn: int
    arrival_slot: int
    status: LogStatus
    applied_slot: int | None
    detail: str = ""


@dataclass(frozen=True)
class BeatRecord:
    """一个时隙的回放快照。"""

    slot: int
    snapshot_link_up: bool
    log_link_up: bool
    downloads: tuple[str, ...]
    applied: tuple[str, ...]
    confirmed: bool
    watermarks: dict[str, int]
    workspace_used: int
    workspace_limit: int
    backlog: int


@dataclass(frozen=True)
class ReplayReport:
    ok: bool
    switch_slot: int
    beats: tuple[BeatRecord, ...]
    watermark_trace: tuple[tuple[int, dict[str, int]], ...]  # (slot, 各表水位)
    log_outcomes: tuple[LogOutcome, ...]
    backlog_at_switch: int
    failures: tuple[str, ...]
    checks: dict[str, bool] = field(default_factory=dict)


def replay_and_verify(problem: Problem, plan: Plan) -> ReplayReport:
    """按 plan 逐拍回放 problem，独立重算并给出复核报告。"""

    failures: list[str] = []
    checks: dict[CheckKind, bool] = {kind: True for kind in CheckKind}

    def fail(kind: CheckKind, message: str) -> None:
        checks[kind] = False
        failures.append(f"[{kind.value}] {message}")

    if not plan.feasible:
        return ReplayReport(
            ok=False,
            switch_slot=-1,
            beats=(),
            watermark_trace=(),
            log_outcomes=(),
            backlog_at_switch=0,
            failures=(plan.reason or "规划器返回不可行",),
            checks={k.value: False for k in CheckKind},
        )

    switch_slot = plan.switch_slot  # type: ignore[assignment]
    block_by_id = problem.block_by_id
    actions_by_slot: dict[int, list[ScheduledAction]] = {}
    for action in plan.actions:
        actions_by_slot.setdefault(action.slot, []).append(action)

    landed: set[str] = set()
    watermarks: dict[str, int] = {t: -1 for t in problem.table_blocks}
    applied_set: set[tuple[str, int]] = set()
    applied_slot_of: dict[tuple[str, int], int] = {}
    arrived_mask_tables: dict[str, set[int]] = {
        t: set() for t in problem.table_logs
    }
    beats: list[BeatRecord] = []
    confirm_slots: list[int] = []
    backlog_at_switch = 0

    # 每拍重放
    for t in range(switch_slot):
        snap_up = not problem.snapshot_down(LinkKind.SNAPSHOT, t)
        log_up = not problem.snapshot_down(LinkKind.LOG, t)
        actions = actions_by_slot.get(t, [])
        downloads = [a for a in actions if a.kind is ActionKind.DOWNLOAD]
        applies = [a for a in actions if a.kind is ActionKind.APPLY_LOG]
        confirms = [a for a in actions if a.kind is ActionKind.CONFIRM]

        # --- 检查 1：时隙范围 ---
        for action in actions:
            if not (0 <= action.slot < switch_slot <= problem.horizon):
                fail(
                    CheckKind.ACTION_SLOT_RANGE,
                    f"动作 {action.kind.value}:{action.ref} 时隙 {action.slot} 越界",
                )

        # --- 检查 2：断窗 ---
        if downloads and not snap_up:
            fail(CheckKind.LINK_OUTAGE, f"时隙 {t} 快照链路断窗却下载 {[a.ref for a in downloads]}")
        if (applies or confirms) and not log_up:
            fail(CheckKind.LINK_OUTAGE, f"时隙 {t} 日志链路断窗却调度 {[a.ref for a in actions]}")
        if confirms and not snap_up:
            fail(CheckKind.LINK_OUTAGE, f"时隙 {t} 确认时快照链路不可用")

        # --- 检查 3：并行度（同表每拍至多一块） ---
        dl_tables = [block_by_id[a.ref].table for a in downloads]
        if len(dl_tables) != len(set(dl_tables)):
            fail(
                CheckKind.DOWNLOAD_PARALLELISM,
                f"时隙 {t} 同一表下载了多个块: {[a.ref for a in downloads]}",
            )
        if len(landed) + len(downloads) > problem.max_blocks:
            fail(
                CheckKind.DOWNLOAD_PARALLELISM,
                f"时隙 {t} 累计快照块数超过 {problem.max_blocks}",
            )

        # --- 检查 4：下载依赖与最早时隙 ---
        for action in downloads:
            block = block_by_id[action.ref]
            if t < block.earliest_slot:
                fail(
                    CheckKind.DOWNLOAD_DEPENDENCY,
                    f"块 {block.block_id} 在时隙 {t} 早于 earliest_slot={block.earliest_slot} 下载",
                )
            if block.depends_on is not None and block.depends_on not in landed:
                fail(
                    CheckKind.DOWNLOAD_DEPENDENCY,
                    f"增量块 {block.block_id} 下载时基线 {block.depends_on} 尚未落盘",
                )

        # --- 检查 6：日志应用顺序（先于状态变更核对） ---
        if len(applies) > 1:
            fail(CheckKind.LOG_APPLY_ORDER, f"时隙 {t} 应用了 {len(applies)} 条日志，顺序应用要求至多一条")
        for action in applies:
            table, lsn_text = action.ref.rsplit(":", 1)
            lsn = int(lsn_text)
            full = problem.table_full.get(table)
            if full is None or full.block_id not in landed:
                fail(
                    CheckKind.LOG_APPLY_ORDER,
                    f"时隙 {t} 应用 {table}#{lsn} 时完整基线未落盘",
                )
                continue
            if watermarks[table] + 1 != lsn:
                fail(
                    CheckKind.LOG_APPLY_ORDER,
                    f"时隙 {t} 应用 {table}#{lsn}，但该表当前水位为 {watermarks[table]}，"
                    f"下一条应为 {watermarks[table] + 1}",
                )
            entry = next(
                (e for e in problem.table_logs.get(table, ()) if e.lsn == lsn), None
            )
            if entry is None:
                fail(CheckKind.LOG_APPLY_ORDER, f"日志 {table}#{lsn} 不在输入轨迹中")
            elif entry.arrival_slot > t:
                fail(
                    CheckKind.LOG_APPLY_ORDER,
                    f"时隙 {t} 应用尚未到达的 {table}#{lsn}（到达时隙 {entry.arrival_slot}）",
                )

        # --- 检查 7：确认动作 ---
        confirm_slots.extend(t for _ in confirms)
        if confirms:
            if len(confirms) > 1:
                fail(CheckKind.CONFIRMATION_SLOT, f"时隙 {t} 存在多个确认动作")
            if downloads or applies:
                fail(CheckKind.CONFIRMATION_SLOT, f"时隙 {t} 确认动作未独占该时隙")

        # ===== 状态推进 =====
        for action in downloads:
            block = block_by_id[action.ref]
            landed.add(block.block_id)
            watermarks[block.table] = max(watermarks[block.table], block.watermark)
        for action in applies:
            table, lsn_text = action.ref.rsplit(":", 1)
            lsn = int(lsn_text)
            key = (table, lsn)
            applied_set.add(key)
            applied_slot_of[key] = t
            watermarks[table] = max(watermarks[table], lsn)
        for table, entries in problem.table_logs.items():
            for entry in entries:
                if entry.arrival_slot <= t:
                    arrived_mask_tables[table].add(entry.lsn)

        # --- 检查 5：工作区（拍末） ---
        landed_bytes = sum(block_by_id[b].size for b in landed)
        spool_bytes = 0
        backlog_now = 0
        for table, entries in problem.table_logs.items():
            for entry in entries:
                if entry.arrival_slot <= t and (table, entry.lsn) not in applied_set:
                    # 已被快照水位覆盖的日志无需缓存，不计工作区。
                    if entry.lsn <= problem.final_watermark(table):
                        continue
                    spool_bytes += entry.size
                    backlog_now += 1
        used = landed_bytes + spool_bytes
        if used > problem.workspace_limit:
            fail(
                CheckKind.WORKSPACE_LIMIT,
                f"时隙 {t} 拍末工作区 {used} 超过上限 {problem.workspace_limit}",
            )

        beats.append(
            BeatRecord(
                slot=t,
                snapshot_link_up=snap_up,
                log_link_up=log_up,
                downloads=tuple(a.ref for a in downloads),
                applied=tuple(a.ref for a in applies),
                confirmed=bool(confirms),
                watermarks=dict(watermarks),
                workspace_used=used,
                workspace_limit=problem.workspace_limit,
                backlog=backlog_now,
            )
        )

    # --- 检查 7 续：确认恰好一次 ---
    if len(confirm_slots) != 1:
        fail(
            CheckKind.CONFIRMATION_SLOT,
            f"增量水位确认次数为 {len(confirm_slots)}，要求恰好一次且独占时隙",
        )

    # --- 检查 8：切换就绪 ---
    if set(landed) != {b.block_id for b in problem.blocks}:
        missing = {b.block_id for b in problem.blocks} - landed
        fail(CheckKind.SWITCH_READINESS, f"切换时仍有快照块未拉取落盘: {sorted(missing)}")

    backlog_at_switch = 0
    for table, entries in problem.table_logs.items():
        wm = problem.final_watermark(table)
        for entry in entries:
            if entry.arrival_slot < switch_slot and entry.lsn > wm:
                if (table, entry.lsn) not in applied_set:
                    backlog_at_switch += 1
    if backlog_at_switch != plan.backlog_at_switch:
        fail(
            CheckKind.SWITCH_READINESS,
            f"重算积压 {backlog_at_switch} 与计划记录 {plan.backlog_at_switch} 不一致",
        )
    if backlog_at_switch > problem.max_backlog:
        fail(
            CheckKind.SWITCH_READINESS,
            f"切换时积压 {backlog_at_switch} 超过 max_backlog={problem.max_backlog}",
        )

    # --- 检查 9：逐条日志可恢复性 ---
    outcomes: list[LogOutcome] = []
    for table in sorted(problem.table_logs):
        entries = problem.table_logs[table]
        final_wm = problem.final_watermark(table)
        # 缺口检测：待应用日志链必须从 final_wm+1 连续。
        pending_entries = [e for e in entries if e.lsn > final_wm]
        gap_after: int | None = None
        expected = final_wm + 1
        for entry in pending_entries:
            if gap_after is None and entry.lsn != expected:
                gap_after = expected - 1
                break
            expected = entry.lsn + 1

        for entry in entries:
            key = (table, entry.lsn)
            if entry.lsn <= final_wm:
                outcomes.append(
                    LogOutcome(
                        table,
                        entry.lsn,
                        entry.arrival_slot,
                        LogStatus.COVERED_BY_SNAPSHOT,
                        None,
                        f"已被快照水位 {final_wm} 覆盖",
                    )
                )
            elif key in applied_set:
                slot = applied_slot_of[key]
                # 落点恢复核对：应用拍的水位必须恰好推进到该 lsn。
                beat = next(b for b in beats if b.slot == slot)
                if beat.watermarks.get(table) < entry.lsn:
                    fail(
                        CheckKind.LOG_RECOVERABILITY,
                        f"{table}#{entry.lsn} 声称在时隙 {slot} 应用，但拍末水位未推进",
                    )
                outcomes.append(
                    LogOutcome(
                        table,
                        entry.lsn,
                        entry.arrival_slot,
                        LogStatus.APPLIED_IN_PLAN,
                        slot,
                        "在计划落点顺序应用并推进发布水位",
                    )
                )
            elif entry.arrival_slot >= switch_slot:
                outcomes.append(
                    LogOutcome(
                        table,
                        entry.lsn,
                        entry.arrival_slot,
                        LogStatus.NOT_YET_ARRIVED,
                        None,
                        f"切换时隙 {switch_slot} 之后才到达",
                    )
                )
            elif gap_after is not None and entry.lsn > gap_after:
                outcomes.append(
                    LogOutcome(
                        table,
                        entry.lsn,
                        entry.arrival_slot,
                        LogStatus.UNRECOVERABLE_GAP,
                        None,
                        f"前序 lsn {gap_after + 1} 缺失，落点无法顺序恢复",
                    )
                )
            else:
                outcomes.append(
                    LogOutcome(
                        table,
                        entry.lsn,
                        entry.arrival_slot,
                        LogStatus.BACKLOGGED_AT_SWITCH,
                        None,
                        f"切换时隙 {switch_slot} 仍积压（受 max_backlog 约束）",
                    )
                )

    # 水位轨迹：记录边界起点（slot 0 之前，水位 -1）及每次变化后的边界时刻。
    initial = {t: -1 for t in problem.table_blocks}
    trace: list[tuple[int, dict[str, int]]] = [(-1, dict(initial))]
    last = initial
    for beat in beats:
        if beat.watermarks != last:
            trace.append((beat.slot + 1, dict(beat.watermarks)))
            last = beat.watermarks
    if trace[-1][0] != switch_slot:
        trace.append((switch_slot, dict(watermarks)))

    return ReplayReport(
        ok=not failures,
        switch_slot=switch_slot,
        beats=tuple(beats),
        watermark_trace=tuple(trace),
        log_outcomes=tuple(outcomes),
        backlog_at_switch=backlog_at_switch,
        failures=tuple(failures),
        checks={k.value: v for k, v in checks.items()},
    )
