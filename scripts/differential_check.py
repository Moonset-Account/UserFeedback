"""额外验证：随机小规模问题上，规划器结论与独立暴力枚举一致。

暴力枚举不使用任何剪枝，逐拍枚举全部合法动作组合，直接判断是否存在
切换时隙 <= 规划器结果的可行方案，从而交叉验证“最早安全切换”。
"""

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
    solve,
)
from migration_planner.planner import ActionKind  # noqa: E402


def brute_earliest(problem):
    """独立暴力实现：返回最早可行切换时隙，不可行返回 None。"""

    n_blocks = len(problem.blocks)
    all_landed = (1 << n_blocks) - 1
    pending = []
    for table in sorted(problem.table_logs):
        pending.extend(problem.pending_logs(table))
    n_pending = len(pending)
    arrived_by = [0] * problem.horizon
    for i, e in enumerate(pending):
        for t in range(e.arrival_slot, problem.horizon):
            arrived_by[t] |= 1 << i
    idx = {b.block_id: i for i, b in enumerate(problem.blocks)}
    block = problem.blocks

    def options(t, landed, applied, confirmed):
        snap_up = not problem.snapshot_down(LinkKind.SNAPSHOT, t)
        log_up = not problem.snapshot_down(LinkKind.LOG, t)
        dl_combos = [()]
        if snap_up:
            eligible = []
            seen_tables = set()
            for i, b in enumerate(block):
                if landed & (1 << i):
                    continue
                if t < b.earliest_slot:
                    continue
                if b.depends_on and not (landed & (1 << idx[b.depends_on])):
                    continue
                if b.table in seen_tables:
                    continue
                seen_tables.add(b.table)
                eligible.append(i)
            combos = [()]
            for i in eligible:
                combos = combos + [c + (i,) for c in combos]
            dl_combos = combos
        log_choices = [None]
        if log_up:
            for table in problem.table_logs:
                full = problem.table_full[table]
                if not (landed & (1 << idx[full.block_id])):
                    continue
                wm = max(
                    [bb.watermark for j, bb in enumerate(block)
                     if bb.table == table and landed & (1 << j)] + [-1]
                )
                # 已应用日志同样推进水位。
                for i, e in enumerate(pending):
                    if e.table == table and applied & (1 << i):
                        wm = max(wm, e.lsn)
                for i, e in enumerate(pending):
                    if e.table == table and e.lsn == wm + 1 and not (applied & (1 << i)):
                        if arrived_by[t] & (1 << i):
                            log_choices.append(i)
                        break
        for dl in dl_combos:
            nl = landed
            for i in dl:
                nl |= 1 << i
            for li in log_choices:
                na = applied if li is None else applied | (1 << li)
                landed_bytes = sum(block[i].size for i in range(n_blocks) if nl & (1 << i))
                spool = sum(
                    pending[i].size
                    for i in range(n_pending)
                    if (arrived_by[t] & (1 << i)) and not (na & (1 << i))
                )
                if landed_bytes + spool > problem.workspace_limit:
                    continue
                yield nl, na, confirmed, bool(dl), li is not None
                if snap_up and log_up and not dl and li is None and not confirmed:
                    yield nl, na, 1, False, False

    def search(t, limit, landed, applied, confirmed):
        if t == limit:
            if landed != all_landed or not confirmed:
                return False
            backlog = (arrived_by[limit - 1] & ~applied).bit_count() if limit else 0
            return backlog <= problem.max_backlog
        for nl, na, nc, _, _ in options(t, landed, applied, confirmed):
            if search(t + 1, limit, nl, na, nc):
                return True
        return False

    for limit in range(1, problem.horizon + 1):
        if search(0, limit, 0, 0, 0):
            return limit
    return None


def random_problem(seed):
    import random

    rng = random.Random(seed)
    n_tables = rng.randint(1, 3)
    blocks = []
    logs = []
    for ti in range(n_tables):
        table = f"t{ti}"
        full_wm = rng.randint(0, 3)
        blocks.append(
            SnapshotBlock(
                f"{table}_full", table, BlockKind.FULL, full_wm,
                rng.randint(1, 4),
            )
        )
        if rng.random() < 0.4:
            inc_wm = full_wm + rng.randint(1, 3)
            blocks.append(
                SnapshotBlock(
                    f"{table}_inc", table, BlockKind.INCREMENTAL, inc_wm,
                    rng.randint(1, 3), depends_on=f"{table}_full",
                )
            )
        top_wm = max(b.watermark for b in blocks if b.table == table)
        lsn = top_wm + 1
        last_arrival = 0
        for _ in range(rng.randint(0, 4)):
            arrival = max(last_arrival, rng.randint(0, 5))
            if rng.random() < 0.15:
                lsn += 1  # 制造 lsn 缺口（到达时隙不倒退）
            logs.append(LogEntry(table, lsn, arrival, rng.randint(0, 2)))
            last_arrival = arrival
            lsn += 1
    horizon = rng.randint(6, 10)
    snap_out = tuple(
        (s, s) for s in range(horizon) if rng.random() < 0.15
    )
    log_out = tuple(
        (s, s) for s in range(horizon) if rng.random() < 0.15
    )
    return Problem(
        logs=tuple(logs),
        links=(
            Link(LinkKind.SNAPSHOT, snap_out),
            Link(LinkKind.LOG, log_out),
        ),
        blocks=tuple(blocks),
        workspace_limit=rng.randint(4, 14),
        max_backlog=rng.randint(0, 2),
        horizon=horizon,
    )


def main():
    failures = 0
    start = time.time()
    for seed in range(120):
        problem = random_problem(seed)
        plan = solve(problem)
        expected = brute_earliest(problem)
        got = plan.switch_slot
        if got != expected:
            failures += 1
            print(f"seed={seed} MISMATCH planner={got} brute={expected}")
            print("  blocks:", [(b.block_id, b.kind.value, b.watermark, b.size,
                                 b.earliest_slot, b.depends_on) for b in problem.blocks])
            print("  logs:", [(e.table, e.lsn, e.arrival_slot, e.size) for e in problem.logs])
            print("  snap_out:", problem.link_unavailable[LinkKind.SNAPSHOT])
            print("  log_out:", problem.link_unavailable[LinkKind.LOG])
            print("  ws:", problem.workspace_limit, "backlog:", problem.max_backlog,
                  "horizon:", problem.horizon)
            if plan.feasible:
                print("  actions:", [(a.slot, a.kind.value, a.ref) for a in plan.actions])
        if plan.feasible:
            # 复核可行计划必须通过独立回放
            from migration_planner import replay_and_verify

            report = replay_and_verify(problem, plan)
            if not report.ok:
                failures += 1
                print(f"seed={seed} VERIFY FAIL", report.failures)
    elapsed = time.time() - start
    print(f"random differential: 120 cases, failures={failures}, elapsed={elapsed:.2f}s")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
