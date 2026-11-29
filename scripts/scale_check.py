import os
import sys
import time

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
    earliest_safe_switch,
)

# 8 个快照块（4 表，每表完整+增量），20 时隙，多日志与断窗交错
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

problem = Problem(
    logs=tuple(logs),
    links=(
        Link(LinkKind.SNAPSHOT, ((4, 4), (10, 10))),
        Link(LinkKind.LOG, ((5, 5), (12, 12))),
    ),
    blocks=tuple(blocks),
    workspace_limit=30,
    max_backlog=2,
    horizon=20,
)
start = time.time()
plan, report = earliest_safe_switch(problem)
elapsed = time.time() - start
print(f"max-scale: feasible={plan.feasible} switch={plan.switch_slot} "
      f"backlog={plan.backlog_at_switch} elapsed={elapsed:.3f}s")
print("blocks landed:", plan.landed_blocks)
print("report ok:", report.ok, "failures:", report.failures)
assert plan.feasible, "上限规模应可行"
assert report.ok, report.failures
assert len(plan.landed_blocks) == 8
assert plan.backlog_at_switch <= 2

# 极限积压为 0 的同构问题，验证不会超时
strict = Problem(
    logs=problem.logs,
    links=problem.links,
    blocks=problem.blocks,
    workspace_limit=30,
    max_backlog=0,
    horizon=20,
)
start = time.time()
plan2, report2 = earliest_safe_switch(strict)
elapsed2 = time.time() - start
print(f"strict:    feasible={plan2.feasible} switch={plan2.switch_slot} "
      f"backlog={plan2.backlog_at_switch} elapsed={elapsed2:.3f}s")
# 解析论证：16 条待应用日志恰好占满日志链路全部 16 个可用拍，
# 而确认还需独占一个日志链路空闲拍，无余量 => 不可行为正确结论。
self_log_down = strict.link_unavailable[LinkKind.LOG]
earliest_arrival = min(e.arrival_slot for e in strict.logs)
usable_apply_slots = [
    t for t in range(earliest_arrival, strict.horizon) if t not in self_log_down
]
n_pending = sum(len(strict.pending_logs(t)) for t in strict.table_logs)
assert n_pending == len(usable_apply_slots) == 16
assert not plan2.feasible
print("OK")
