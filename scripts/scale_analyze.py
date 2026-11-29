import os
import sys

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from migration_planner import (  # noqa: E402
    BlockKind,
    Link,
    LinkKind,
    LogEntry,
    Problem,
    SnapshotBlock,
)

blocks = []
logs = []
for ti in range(4):
    table = f"t{ti}"
    blocks.append(SnapshotBlock(f"{table}_full", table, BlockKind.FULL, 2, 2))
    blocks.append(
        SnapshotBlock(
            f"{table}_inc", table, BlockKind.INCREMENTAL, 5, 2,
            depends_on=f"{table}_full", earliest_slot=2,
        )
    )
    for lsn in (6, 7, 8, 9):
        logs.append(LogEntry(table, lsn, arrival_slot=2 + lsn - 6, size=1))

strict = Problem(
    logs=tuple(logs),
    links=(
        Link(LinkKind.SNAPSHOT, ((4, 4), (10, 10))),
        Link(LinkKind.LOG, ((5, 5), (12, 12))),
    ),
    blocks=tuple(blocks),
    workspace_limit=30,
    max_backlog=0,
    horizon=20,
)
pending = []
for t in sorted(strict.table_logs):
    pending.extend(strict.pending_logs(t))
print("待应用日志总数:", len(pending))
log_down = strict.link_unavailable[LinkKind.LOG]
# 每条日志只能在其到达之后应用；取每条日志各自的可用窗口求总容量上界。
total_capacity = 0
per_log = []
for e in sorted(pending, key=lambda x: x.arrival_slot):
    usable = [
        t for t in range(e.arrival_slot, strict.horizon)
        if t not in log_down
    ]
    per_log.append((e.table, e.lsn, e.arrival_slot, len(usable)))
# 全局上界：日志链路在 [最早到达, horizon) 内的可用拍数
earliest = min(e.arrival_slot for e in pending)
global_usable = [
    t for t in range(earliest, strict.horizon) if t not in log_down
]
print("最早到达:", earliest, "全局可用应用拍:", global_usable, "数量:", len(global_usable))
print("结论: 需要", len(pending), "条顺序应用，但日志链路至多提供",
      len(global_usable), "个应用拍；且确认还需独占一个日志链路空闲拍。")
