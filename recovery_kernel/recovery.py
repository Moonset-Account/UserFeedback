"""崩溃后的恢复模块（题面核心）。

恢复严格分两阶段：

1. **重做（Redo）**：按 LSN 顺序扫描日志，对每条带页的记录（update / CLR），
   仅当 ``record.lsn > 磁盘页水位 page_lsn`` 时才把记录的重做映像应用到
   缓冲页并推进页水位。页水位保证“已随页落盘的记录不重复重做”。
2. **撤销（Undo）**：找出没有终结记录（commit / abort）的未完成事务，
   沿其日志链向后撤销。接续规则保证崩溃安全与 CLR 幂等：
   - 链尾是 update：该更新尚未补偿，从它开始；
   - 链尾是 CLR：这条补偿已持久化，直接从 ``clr.undo_next_lsn`` 接续，
     绝不为同一更新第二次生成 CLR；
   - 每一步先持久化新 CLR（log 断点），再应用补偿，再让该页落盘
     （page 断点）；
   - 整条链撤销完毕后为该事务写 Abort 终结记录。

最后把重做阶段产生的脏页全部落盘。整个过程中任意一个断点都可能再次注入
断电；驱动方只需丢弃本对象与缓冲页，用同一份 ``DiskState`` 新建
:class:`RecoveryManager` 再次恢复即可。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .records import (
    ABORT,
    CLR,
    COMMIT,
    UPDATE,
    CompensationRecord,
    LogRecord,
    RecoveryError,
    UpdateRecord,
    make_abort,
    make_clr,
)
from .storage import DiskState, DiskPage, FaultInjector
from .undo import undo_chain


@dataclass
class TxnAnalysis:
    txn_id: str
    records: list[LogRecord]
    tail_lsn: int
    terminal: Optional[LogRecord] = None
    #: "committed" | "aborted" | None（None 表示未完成的失败者）
    outcome: Optional[str] = None
    first_lsn: int = 0


@dataclass
class RecoveryReport:
    redone: list[LogRecord] = field(default_factory=list)
    clrs_written: list[CompensationRecord] = field(default_factory=list)
    aborted_txns: list[str] = field(default_factory=list)
    flushed_pages: list[tuple[int, int]] = field(default_factory=list)
    losers: list[str] = field(default_factory=list)
    committed_txns: list[str] = field(default_factory=list)
    already_terminated: list[str] = field(default_factory=list)


def analyze_log(log: list[LogRecord]) -> dict[str, TxnAnalysis]:
    """按事务分组日志记录，判定每个事务是否已有终结记录。"""

    grouped: dict[str, list[LogRecord]] = {}
    for record in log:
        grouped.setdefault(record.txn_id, []).append(record)

    analyses: dict[str, TxnAnalysis] = {}
    for txn_id, records in grouped.items():
        records.sort(key=lambda r: r.lsn)
        lsn_list = [r.lsn for r in records]
        # 同一事务的 LSN 之间允许夹杂其他事务的记录（全局 LSN 单调即可），
        # 这里只要求事务内序号严格递增且唯一。
        if len(set(lsn_list)) != len(lsn_list) or lsn_list != sorted(lsn_list):
            raise ValueError(f"事务 {txn_id} 的日志 LSN 非递增或重复：{lsn_list}")

        terminals = [r for r in records if r.kind in (COMMIT, ABORT)]
        if len(terminals) > 1:
            raise ValueError(
                f"事务 {txn_id} 同时存在多条终结记录："
                f"{[r.lsn for r in terminals]}"
            )
        terminal = terminals[0] if terminals else None
        outcome = None
        if terminal is not None:
            outcome = "committed" if terminal.kind == COMMIT else "aborted"

        analyses[txn_id] = TxnAnalysis(
            txn_id=txn_id,
            records=records,
            tail_lsn=records[-1].lsn,
            terminal=terminal,
            outcome=outcome,
            first_lsn=records[0].lsn,
        )
    return analyses


class RecoveryManager:
    """对一份稳定存储执行崩溃恢复；可挂接 :class:`FaultInjector` 注入断点。"""

    def __init__(
        self,
        disk: DiskState,
        injector: Optional[FaultInjector] = None,
    ) -> None:
        self.disk = disk
        self.faults = injector if injector is not None else FaultInjector(label="recovery")
        #: 恢复私有缓冲页，从磁盘镜像深拷贝。
        self.cache: dict[int, DiskPage] = {
            pid: page.clone() for pid, page in disk.pages.items()
        }
        self.dirty: set[int] = set()
        self.report = RecoveryReport()

    # -- 主入口 -------------------------------------------------------------

    def recover(self) -> RecoveryReport:
        analysis = analyze_log(self.disk.log)

        # 终结事务清单（仅用于报告/校验）。
        for txn, info in analysis.items():
            if info.outcome == "committed":
                self.report.committed_txns.append(txn)
            elif info.outcome == "aborted":
                self.report.already_terminated.append(txn)

        self._redo()
        self._undo_losers(analysis)
        self._flush_dirty()
        return self.report

    # -- 阶段一：按页水位重做 ----------------------------------------------

    def _redo(self) -> None:
        # 日志列表本身按 LSN 升序（LSN 即 1 基位置）。
        for record in self.disk.log:
            if record.kind not in (UPDATE, CLR):
                continue
            if record.page_id is None:
                continue
            page = self.cache.get(record.page_id)
            if page is None:
                # 输入契约：日志引用的页都应在初始/磁盘页镜像集合中。
                raise RecoveryError(
                    f"日志记录 lsn={record.lsn} 引用了不存在的页 {record.page_id}"
                )

            if record.lsn <= page.page_lsn:
                # 该记录已经包含在页镜像水位之内，跳过。
                continue

            if record.kind == UPDATE:
                page.slots[record.slot_id] = record.after
            else:  # CLR：重放补偿动作（写入自带重做值）
                page.slots[record.slot_id] = record.redo_value
            page.page_lsn = record.lsn
            self.dirty.add(record.page_id)
            self.report.redone.append(record)

    # -- 阶段二：撤销未完成事务的日志链 ------------------------------------

    def _undo_losers(self, analysis: dict[str, TxnAnalysis]) -> None:
        # 按事务第一条记录的 LSN 确定确定性的撤销顺序。
        losers = [
            info
            for info in analysis.values()
            if info.terminal is None
        ]
        losers.sort(key=lambda info: info.first_lsn)
        self.report.losers = [info.txn_id for info in losers]

        # 每个事务当前链尾 LSN，随新 CLR 的追加前进（用于维护 prev_lsn 链）。
        tails: dict[str, int] = {info.txn_id: info.tail_lsn for info in losers}

        for info in losers:
            txn_id = info.txn_id
            tail_record = info.records[-1]

            # 决定撤销起点：已持久化的 CLR 则跳到它指定的下一条待撤销序号。
            if tail_record.kind == CLR:
                start_target = tail_record.undo_next_lsn
            elif tail_record.kind == UPDATE:
                start_target = tail_record.lsn
            else:
                # 理论上不会发生：terminal 非空的事务已被过滤。
                start_target = None

            def append_clr(target: UpdateRecord, _txn: str = txn_id) -> CompensationRecord:
                lsn = self.disk.next_lsn()
                clr = make_clr(
                    lsn=lsn,
                    txn_id=_txn,
                    prev_lsn=tails[_txn],
                    target=target,
                    undo_next_lsn=target.prev_lsn,
                )
                self.disk.append(clr)
                tails[_txn] = lsn
                self.report.clrs_written.append(clr)
                self.faults.notify(
                    phase="log",
                    kind="log_record",
                    point_id=(
                        f"log:lsn={lsn}:clr:r={_txn}:"
                        f"target={target.lsn}:p={target.page_id}:s={target.slot_id}"
                    ),
                    lsn=lsn,
                    record_kind=CLR,
                )
                return clr

            def apply_compensation(clr: CompensationRecord) -> None:
                page = self.cache[clr.page_id]
                page.slots[clr.slot_id] = clr.redo_value
                page.page_lsn = clr.lsn
                self.dirty.add(clr.page_id)

            def flush_page(page_id: int) -> None:
                self._flush_page(page_id)

            undo_chain(
                self.disk,
                start_target,
                append_clr=append_clr,
                apply_compensation=apply_compensation,
                flush_page=flush_page,
            )

            # 撤销链走完，写终止记录，使下一次重启不再把该事务视为失败者。
            terminal_lsn = self.disk.next_lsn()
            terminal = make_abort(
                lsn=terminal_lsn,
                txn_id=txn_id,
                prev_lsn=tails[txn_id],
            )
            self.disk.append(terminal)
            self.report.aborted_txns.append(txn_id)
            self.faults.notify(
                phase="log",
                kind="log_record",
                point_id=f"log:lsn={terminal_lsn}:abort:r={txn_id}",
                lsn=terminal_lsn,
                record_kind=ABORT,
            )

    # -- 页落盘 -------------------------------------------------------------

    def _flush_page(self, page_id: int) -> None:
        cached = self.cache[page_id]
        disk_page = self.disk.page(page_id)
        disk_page.slots = dict(cached.slots)
        disk_page.page_lsn = cached.page_lsn
        self.dirty.discard(page_id)
        self.report.flushed_pages.append((page_id, cached.page_lsn))
        self.faults.notify(
            phase="page",
            kind="page_flush",
            point_id=f"page:{page_id}:lsn={cached.page_lsn}:recovery",
            page_id=page_id,
            page_lsn=cached.page_lsn,
        )

    def _flush_dirty(self) -> None:
        for page_id in sorted(self.dirty):
            self._flush_page(page_id)

    # -- 辅助：恢复后磁盘页是否与私有缓冲一致 ------------------------------

    def disk_matches_cache(self) -> bool:
        for pid, cached in self.cache.items():
            disk_page = self.disk.page(pid)
            if disk_page.slots != cached.slots or disk_page.page_lsn != cached.page_lsn:
                return False
        return True
