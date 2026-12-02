"""独立于恢复实现的判定器：提交映像 oracle 与不变量校验。

测试与模拟器驱动用它判定任意断点重启后的最终状态是否正确，而不是复用
恢复代码自身的结论。核心 oracle 只依据“最终持久日志中的提交集合”重放
已提交更新的后值：

* 有 Commit 记录的事务，其每条 update 按 LSN 顺序写入 ``after``；
* 没有提交的事务（正常终止为 abort，或被恢复撤销）的更新一律不进入
  提交映像——其槽位应由 CLR 恢复到更新前值；
* 本内核的合成场景中每个槽位的最终提交值即上述重放结果（槽值为绝对
  映像而非增量，交错更新不同槽时尤其直接）。

同时校验题面要求的三条硬不变量：

1. 每个被补偿的更新最多对应一条已持久化 CLR（重复补偿检测）；
2. 日志中出现的每个事务最终都有且仅有一条终结记录（结束的事务齐全）；
3. 磁盘页镜像与提交 oracle 一致，且对最终磁盘再跑一次恢复不会追加
   任何记录（收敛/幂等）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .records import ABORT, COMMIT, CLR, UPDATE, CompensationRecord, UpdateRecord
from .storage import DiskState


@dataclass
class VerificationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    committed_image: dict[int, dict[int, Any]] = field(default_factory=dict)
    clr_counts: dict[int, int] = field(default_factory=dict)
    terminal_txns: dict[str, str] = field(default_factory=dict)
    txn_count: int = 0
    clr_total: int = 0

    def assert_ok(self) -> None:
        if not self.ok:
            raise AssertionError("恢复不变量校验失败：\n  - " + "\n  - ".join(self.errors))


def committed_image(
    initial_pages: Mapping[int, Mapping[int, Any]],
    log: list[Any],
) -> dict[int, dict[int, Any]]:
    """从初始页出发，仅重放已提交事务的更新后值，得到期望最终映像。"""

    image: dict[int, dict[int, Any]] = {
        pid: {int(s): v for s, v in slots.items()} for pid, slots in initial_pages.items()
    }
    committed = {r.txn_id for r in log if r.kind == COMMIT}
    for record in log:  # 列表即 LSN 升序
        if record.kind == UPDATE and record.txn_id in committed:
            image.setdefault(record.page_id, {})[record.slot_id] = record.after
    return image


def verify_final_state(
    disk: DiskState,
    initial_pages: Mapping[int, Mapping[int, Any]],
    *,
    check_idempotent: bool = True,
) -> VerificationResult:
    """对一次干净恢复后的 ``disk`` 执行全部不变量校验。

    :param check_idempotent: 是否额外对磁盘深拷贝再跑一次恢复，确认不产生
        新日志/新页变更（这会调用 :class:`RecoveryManager`，但判定逻辑
        本身独立）。
    """

    errors: list[str] = []
    log = disk.log

    # -- 1) 事务终结完整性 --------------------------------------------------
    txn_records: dict[str, list[Any]] = {}
    for r in log:
        txn_records.setdefault(r.txn_id, []).append(r)

    terminal_txns: dict[str, str] = {}
    for txn, records in txn_records.items():
        terminals = [r for r in records if r.kind in (COMMIT, ABORT)]
        if len(terminals) == 0:
            errors.append(f"事务 {txn!r} 没有任何终结记录（commit/abort）")
        elif len(terminals) > 1:
            errors.append(f"事务 {txn!r} 有 {len(terminals)} 条终结记录")
        else:
            terminal_txns[txn] = terminals[0].kind

    # -- 2) CLR 唯一性与链一致性 -------------------------------------------
    updates_by_lsn: dict[int, UpdateRecord] = {
        r.lsn: r for r in log if r.kind == UPDATE
    }
    clr_counts: dict[int, int] = {}
    clr_total = 0
    for r in log:
        if r.kind == CLR:
            assert isinstance(r, CompensationRecord)
            clr_total += 1
            clr_counts[r.target_lsn] = clr_counts.get(r.target_lsn, 0) + 1
            target = updates_by_lsn.get(r.target_lsn)
            if target is None:
                errors.append(f"CLR lsn={r.lsn} 指向不存在的更新 target_lsn={r.target_lsn}")
            else:
                if target.txn_id != r.txn_id:
                    errors.append(
                        f"CLR lsn={r.lsn} 的事务 {r.txn_id!r} 与目标更新事务 "
                        f"{target.txn_id!r} 不一致"
                    )
                if r.page_id != target.page_id or r.slot_id != target.slot_id:
                    errors.append(f"CLR lsn={r.lsn} 的页/槽与目标更新不一致")
                if r.redo_value != target.before:
                    errors.append(
                        f"CLR lsn={r.lsn} 的重做值 {r.redo_value!r} 不等于目标更新前值 "
                        f"{target.before!r}"
                    )
                if r.undo_next_lsn != (target.prev_lsn or None):
                    errors.append(
                        f"CLR lsn={r.lsn} 的 undo_next_lsn={r.undo_next_lsn} "
                        f"应为目标更新前驱 {target.prev_lsn}"
                    )
    for target_lsn, count in clr_counts.items():
        if count > 1:
            errors.append(
                f"更新 lsn={target_lsn} 被重复补偿 {count} 次（生成了多条 CLR）"
            )

    # 每个 abort 事务的每条更新都必须恰好有一条 CLR。
    for txn, outcome in terminal_txns.items():
        if outcome != ABORT:
            continue
        txn_updates = [r for r in txn_records[txn] if r.kind == UPDATE]
        for u in txn_updates:
            if clr_counts.get(u.lsn, 0) != 1:
                errors.append(
                    f"终止事务 {txn!r} 的更新 lsn={u.lsn} 缺少或存在多条 CLR "
                    f"(count={clr_counts.get(u.lsn, 0)})"
                )

    # -- 3) 最终槽值 == 提交 oracle -----------------------------------------
    expected = committed_image(initial_pages, log)
    for pid, expected_slots in expected.items():
        disk_page = disk.pages.get(pid)
        if disk_page is None:
            errors.append(f"磁盘缺少页 {pid}")
            continue
        for slot, value in expected_slots.items():
            actual = disk_page.slots.get(slot, "<MISSING>")
            if actual != value:
                errors.append(
                    f"页 {pid} 槽 {slot} 最终值 {actual!r} 与提交 oracle 期望 "
                    f"{value!r} 不一致"
                )

    # 磁盘上不应残留 oracle/初始定义之外的槽。
    for pid, disk_page in disk.pages.items():
        exp_slots = expected.get(pid, {})
        for slot in disk_page.slots:
            if slot not in exp_slots:
                errors.append(f"页 {pid} 槽 {slot} 不在初始页/oracle 定义中")

    result = VerificationResult(
        ok=not errors,
        errors=errors,
        committed_image=expected,
        clr_counts=clr_counts,
        terminal_txns=terminal_txns,
        txn_count=len(txn_records),
        clr_total=clr_total,
    )

    # -- 4) 幂等：对最终状态再恢复一次，不得追加记录/改变页 ----------------
    if check_idempotent and result.ok:
        from .recovery import RecoveryManager

        probe = disk.snapshot()
        before_log_len = len(probe.log)
        before_pages = {
            pid: (dict(p.slots), p.page_lsn) for pid, p in probe.pages.items()
        }
        RecoveryManager(probe).recover()
        if len(probe.log) != before_log_len:
            new_records = probe.log[before_log_len:]
            errors.append(
                "对已恢复状态再次恢复时追加了新日志记录："
                f"{[(r.lsn, r.kind) for r in new_records]}"
            )
        for pid, (slots, wm) in before_pages.items():
            p = probe.pages[pid]
            if dict(p.slots) != slots or p.page_lsn != wm:
                errors.append(f"二次恢复改变了页 {pid} 的镜像或水位")
        result.ok = not errors
        result.errors = errors

    return result
