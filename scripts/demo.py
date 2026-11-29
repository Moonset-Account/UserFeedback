"""端到端演示：最早安全切换方案 + 每表水位回放 + 逐条日志落点核对。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from migration_planner import (
    ActionKind,
    BlockKind,
    Link,
    LinkKind,
    LogEntry,
    LogStatus,
    Problem,
    SnapshotBlock,
    earliest_safe_switch,
)

problem = Problem(
    logs=(
        LogEntry("orders", 6, 2, 1),
        LogEntry("orders", 7, 3, 1),
        LogEntry("users", 11, 1, 1),
    ),
    links=(
        Link(LinkKind.SNAPSHOT, outages=()),
        Link(LinkKind.LOG, outages=()),
    ),
    blocks=(
        SnapshotBlock("o_full", "orders", BlockKind.FULL, watermark=5, size=4),
        SnapshotBlock("u_full", "users", BlockKind.FULL, watermark=10, size=3),
    ),
    workspace_limit=10,
    max_backlog=0,
    horizon=8,
)

plan, report = earliest_safe_switch(problem)
print(f"最早安全切换时隙: {plan.switch_slot}（切换时积压 {plan.backlog_at_switch} 条）")
print("计划动作:")
for action in plan.actions:
    print(f"  slot {action.slot}: {action.kind.value:9s} {action.table:6s} {action.ref}")

print("\n逐拍回放（链路 / 动作 / 各表发布水位 / 工作区 / 积压）:")
for beat in report.beats:
    acts = beat.downloads + beat.applied + (("confirm",) if beat.confirmed else ())
    print(
        f"  slot {beat.slot}: 快照链路={'UP' if beat.snapshot_link_up else 'DOWN'} "
        f"日志链路={'UP' if beat.log_link_up else 'DOWN'} 动作={acts or '-'} "
        f"水位={beat.watermarks} 工作区={beat.workspace_used}/{beat.workspace_limit} "
        f"积压={beat.backlog}"
    )

print("\n水位轨迹 (边界时隙, 各表水位):")
for boundary, wm in report.watermark_trace:
    print(f"  边界 {boundary}: {wm}")

print("\n逐条日志落点核对:")
for outcome in report.log_outcomes:
    status_text = {
        LogStatus.COVERED_BY_SNAPSHOT: "被快照覆盖",
        LogStatus.APPLIED_IN_PLAN: f"在 slot {outcome.applied_slot} 顺序应用并恢复",
        LogStatus.BACKLOGGED_AT_SWITCH: "切换时积压",
        LogStatus.NOT_YET_ARRIVED: "切换后到达",
        LogStatus.UNRECOVERABLE_GAP: "lsn 缺口不可恢复",
    }[outcome.status]
    print(f"  {outcome.table}#{outcome.lsn} (到达 slot {outcome.arrival_slot}): {status_text}")

print("\n九类复核:", {k: ("通过" if v else "失败") for k, v in report.checks.items()})
print("总体复核:", "通过" if report.ok else "失败")
