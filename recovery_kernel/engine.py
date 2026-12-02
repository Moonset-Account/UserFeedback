"""教学内核的事务执行引擎（WAL + 显式页落盘）。

引擎在一个进程内提供顺序执行的事务接口：

* :meth:`begin` 开启事务；
* :meth:`update` 写一条带事务前链、页号、槽号、前/后值的更新日志，
  日志记录立即进入稳定日志（同步 WAL 教学模型），随后修改内存缓冲页并
  把页水位推进到该 LSN；
* :meth:`commit` 写提交记录；
* :meth:`abort` 沿事务前链逐撤销：每步先写并持久化 CLR，再恢复内存页，
  然后把该页落盘；全部补偿完成后写终止（Abort）记录；
* :meth:`flush_page` 把缓冲页镜像复制到磁盘页镜像，并在“刚落盘后”
  触发断电钩子。

进程一旦因 :class:`~recovery_kernel.storage.PowerFailure` 终止，引擎内的
事务表与缓冲页全部丢失；磁盘上的 :class:`DiskState` 即重启后恢复模块的
全部输入。
"""

from __future__ import annotations

from typing import Any, Optional

from .records import (
    ABORT,
    COMMIT,
    UPDATE,
    CompensationRecord,
    LogRecord,
    UpdateRecord,
    make_abort,
    make_clr,
    make_commit,
    make_update,
)
from .storage import DiskState, DiskPage, FaultInjector
from .undo import undo_chain


class DatabaseEngine:
    def __init__(
        self,
        disk: DiskState,
        injector: Optional[FaultInjector] = None,
    ) -> None:
        self.disk = disk
        self.faults = injector if injector is not None else FaultInjector(label="engine")
        #: 内存缓冲页：磁盘页的独立深拷贝，落盘前的修改不会影响磁盘镜像。
        self.cache: dict[int, DiskPage] = {
            pid: page.clone() for pid, page in disk.pages.items()
        }
        #: 每个活跃事务当前的日志链尾 LSN；``None`` 表示已 begin 但尚无记录。
        self.tails: dict[str, Optional[int]] = {}
        #: 已写终结记录的事务。
        self.terminated: set[str] = set()

    # -- 事务生命周期 -------------------------------------------------------

    def begin(self, txn_id: str) -> None:
        if txn_id in self.tails:
            raise ValueError(f"事务 {txn_id!r} 已经 begin 过")
        self.tails[txn_id] = None

    def _require_active(self, txn_id: str) -> None:
        if txn_id not in self.tails:
            raise KeyError(f"事务 {txn_id!r} 尚未 begin")
        if txn_id in self.terminated:
            raise ValueError(f"事务 {txn_id!r} 已经终结，不能再操作")

    def update(
        self,
        txn_id: str,
        page_id: int,
        slot_id: int,
        value: Any,
    ) -> UpdateRecord:
        """执行一次普通更新：记 WAL（含前链/页号/前后值）并修改缓冲页。"""

        self._require_active(txn_id)
        if page_id not in self.cache:
            raise KeyError(f"未知页编号 {page_id}")
        page = self.cache[page_id]
        if slot_id not in page.slots:
            raise KeyError(f"页 {page_id} 上不存在槽 {slot_id}")

        before = page.slots[slot_id]
        lsn = self.disk.next_lsn()
        record = make_update(
            lsn=lsn,
            txn_id=txn_id,
            prev_lsn=self.tails[txn_id],
            page_id=page_id,
            slot_id=slot_id,
            before=before,
            after=value,
        )
        self.disk.append(record)
        self.tails[txn_id] = lsn
        self.faults.notify(
            phase="log",
            kind="log_record",
            point_id=f"log:lsn={lsn}:update:t={txn_id}:p={page_id}:s={slot_id}",
            lsn=lsn,
            record_kind=UPDATE,
        )

        # 日志持久化之后才修改内存页（页水位随记录推进）。
        page.slots[slot_id] = value
        page.page_lsn = lsn
        return record

    def commit(self, txn_id: str) -> LogRecord:
        """写提交记录。提交记录一旦持久化，该事务即成为已提交事务。"""

        self._require_active(txn_id)
        lsn = self.disk.next_lsn()
        record = make_commit(lsn=lsn, txn_id=txn_id, prev_lsn=self.tails[txn_id])
        self.disk.append(record)
        self.tails[txn_id] = lsn
        self.terminated.add(txn_id)
        self.faults.notify(
            phase="log",
            kind="log_record",
            point_id=f"log:lsn={lsn}:commit:t={txn_id}",
            lsn=lsn,
            record_kind=COMMIT,
        )
        return record

    def abort(self, txn_id: str) -> LogRecord:
        """正常终止一个事务：同步撤销全部更新并写 Abort 终结记录。"""

        self._require_active(txn_id)
        tail_lsn = self.tails[txn_id]

        # 链尾若不是更新（例如事务 begin 后没有任何更新），无需撤销。
        first_target: Optional[int]
        if tail_lsn is not None and isinstance(self.disk.record_at(tail_lsn), UpdateRecord):
            first_target = tail_lsn
        else:
            first_target = None

        def append_clr(target: UpdateRecord) -> CompensationRecord:
            nonlocal tail_lsn
            lsn = self.disk.next_lsn()
            clr = make_clr(
                lsn=lsn,
                txn_id=txn_id,
                prev_lsn=tail_lsn,
                target=target,
                undo_next_lsn=target.prev_lsn,
            )
            self.disk.append(clr)
            tail_lsn = lsn
            self.tails[txn_id] = lsn
            self.faults.notify(
                phase="log",
                kind="log_record",
                point_id=(
                    f"log:lsn={lsn}:clr:t={txn_id}:"
                    f"target={target.lsn}:p={target.page_id}:s={target.slot_id}"
                ),
                lsn=lsn,
                record_kind="clr",
            )
            return clr

        def apply_compensation(clr: CompensationRecord) -> None:
            page = self.cache[clr.page_id]
            page.slots[clr.slot_id] = clr.redo_value
            page.page_lsn = clr.lsn

        def flush_page(page_id: int) -> None:
            self.flush_page(page_id)

        undo_chain(
            self.disk,
            first_target,
            append_clr=append_clr,
            apply_compensation=apply_compensation,
            flush_page=flush_page,
        )

        lsn = self.disk.next_lsn()
        terminal = make_abort(lsn=lsn, txn_id=txn_id, prev_lsn=tail_lsn)
        self.disk.append(terminal)
        self.tails[txn_id] = lsn
        self.terminated.add(txn_id)
        self.faults.notify(
            phase="log",
            kind="log_record",
            point_id=f"log:lsn={lsn}:abort:t={txn_id}",
            lsn=lsn,
            record_kind=ABORT,
        )
        return terminal

    # -- 页落盘 -------------------------------------------------------------

    def flush_page(self, page_id: int) -> DiskPage:
        """把缓冲页镜像复制到磁盘页，并在持久化完成后触发断点钩子。"""

        if page_id not in self.cache:
            raise KeyError(f"未知页编号 {page_id}")
        cached = self.cache[page_id]
        disk_page = self.disk.page(page_id)
        # 复制值而不是共享字典，保证之后对缓冲页的修改不会偷偷改变磁盘镜像。
        disk_page.slots = dict(cached.slots)
        disk_page.page_lsn = cached.page_lsn
        self.faults.notify(
            phase="page",
            kind="page_flush",
            point_id=f"page:{page_id}:lsn={cached.page_lsn}",
            page_id=page_id,
            page_lsn=cached.page_lsn,
        )
        return disk_page

    def flush_all_pages(self) -> list[int]:
        """按页编号顺序落盘所有缓冲页。"""

        flushed = []
        for page_id in sorted(self.cache):
            self.flush_page(page_id)
            flushed.append(page_id)
        return flushed

    # -- 便捷读取 ------------------------------------------------------------

    def slot_value(self, page_id: int, slot_id: int) -> Any:
        return self.cache[page_id].slots[slot_id]

    def disk_slot_value(self, page_id: int, slot_id: int) -> Any:
        return self.disk.page(page_id).slots[slot_id]
