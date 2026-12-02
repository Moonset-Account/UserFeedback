"""稳定存储模型与可注入断电点。

:class:`DiskState` 模拟断电后仍然保留的两类持久状态：

* ``log`` —— 已持久化、带全局序号（LSN）的日志，按 LSN 升序排列；
* ``pages`` —— 磁盘页镜像，每页带有自己的日志水位 ``page_lsn``
  （该页镜像已经反映到的最高日志序号）。

内存中的缓冲页是磁盘页的深拷贝；只有调用 :meth:`DatabaseEngine.flush_page`
或恢复流程内部的落盘动作时，页镜像才会被复制回 ``DiskState``，随后触发
断电钩子。钩子在“刚落盘之后”执行，因此注入 :class:`PowerFailure` 时，
对应的持久化已经完成，崩溃只丢失易失的内存状态。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from .records import LogRecord, RecoveryError


@dataclass
class DiskPage:
    """一张磁盘页镜像（也用作内存缓冲页的载体）。"""

    page_id: int
    slots: dict[int, Any] = field(default_factory=dict)
    #: 页的日志水位（pageLSN）：本页镜像已包含的最高 LSN。
    page_lsn: int = 0

    def clone(self) -> "DiskPage":
        return DiskPage(
            page_id=self.page_id,
            slots=dict(self.slots),
            page_lsn=self.page_lsn,
        )


class DiskState:
    """断电后保留的稳定状态：日志 + 磁盘页镜像。"""

    def __init__(
        self,
        pages: Optional[Mapping[int, DiskPage]] = None,
        log: Optional[list[LogRecord]] = None,
    ) -> None:
        self.pages: dict[int, DiskPage] = dict(pages) if pages else {}
        self.log: list[LogRecord] = list(log) if log else []

    # -- LSN / 日志 ---------------------------------------------------------

    def next_lsn(self) -> int:
        """下一条日志记录应使用的全局序号（日志只追加，重启后依然成立）。"""

        return len(self.log) + 1

    def append(self, record: LogRecord) -> None:
        """追加一条已构造好的记录，并校验 LSN 与列表位置一致。"""

        expected = len(self.log) + 1
        if record.lsn != expected:
            raise RecoveryError(
                f"非法 LSN 分配：记录 lsn={record.lsn}，期望 {expected}"
            )
        self.log.append(record)

    def record_at(self, lsn: int) -> LogRecord:
        if lsn < 1 or lsn > len(self.log):
            raise RecoveryError(f"LSN {lsn} 不在持久日志范围内（1..{len(self.log)}）")
        return self.log[lsn - 1]

    # -- 页 -----------------------------------------------------------------

    def page(self, page_id: int) -> DiskPage:
        try:
            return self.pages[page_id]
        except KeyError as exc:
            raise RecoveryError(f"未知页编号 {page_id}") from exc

    def snapshot(self) -> "DiskState":
        """深拷贝稳定状态，用于断点探测与分支枚举。"""

        return copy.deepcopy(self)

    def fingerprint(self) -> tuple[Any, ...]:
        """可哈希的状态指纹，供崩溃分支去重/记忆化使用。"""

        log_fp = tuple(
            (
                r.lsn,
                r.kind,
                r.txn_id,
                r.prev_lsn,
                getattr(r, "page_id", None),
                getattr(r, "slot_id", None),
                _freeze_value(getattr(r, "before", None)),
                _freeze_value(getattr(r, "after", None)),
                _freeze_value(getattr(r, "redo_value", None)),
                getattr(r, "undo_next_lsn", None),
                getattr(r, "target_lsn", None),
            )
            for r in self.log
        )
        pages_fp = tuple(
            sorted(
                (
                    pid,
                    tuple(sorted((int(slot), _freeze_value(val)) for slot, val in p.slots.items())),
                    p.page_lsn,
                )
                for pid, p in sorted(self.pages.items())
            )
        )
        return (log_fp, pages_fp)


def _freeze_value(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple(sorted((k, _freeze_value(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(v) for v in value)
    return value


def build_disk(initial_pages: Mapping[int, Mapping[int, Any]]) -> DiskState:
    """由“初始数据页”构造初始稳定存储（所有页水位为 0）。

    :param initial_pages: ``{页编号: {槽编号: 初始值}}``。
    """

    pages = {
        pid: DiskPage(page_id=pid, slots={int(s): v for s, v in slots.items()}, page_lsn=0)
        for pid, slots in initial_pages.items()
    }
    return DiskState(pages=pages, log=[])


# ---------------------------------------------------------------------------
# 断电注入
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PersistencePoint:
    """一次持久化动作完成后产生的可选断点。

    ``seq`` 是本次运行内断点的 1 基序号；``point_id`` 是带语义的标识。
    """

    seq: int
    point_id: str
    phase: str  # "log" 表示日志记录刚持久化；"page" 表示页刚落盘
    kind: str  # "log_record" | "page_flush"
    lsn: Optional[int] = None
    record_kind: Optional[str] = None
    page_id: Optional[int] = None
    page_lsn: Optional[int] = None


class PowerFailure(Exception):
    """注入的断电信号。抛出时对应持久化动作已经完成。"""

    def __init__(self, point: PersistencePoint) -> None:
        self.point = point
        super().__init__(f"注入断电：{point.point_id} (seq={point.seq})")


class FaultInjector:
    """断点记录与断电注入器。

    :param crash_at: 若给定（1 基序号），则在本次运行第 ``crash_at`` 个
        持久化断点“刚落盘后”抛出 :class:`PowerFailure`；``None`` 表示只记录
        不断电（用于干净参照运行与断点轨迹采集）。
    """

    def __init__(self, crash_at: Optional[int] = None, label: str = "run") -> None:
        self.crash_at = crash_at
        self.label = label
        self.events: list[PersistencePoint] = []
        self._seq = 0

    def notify(
        self,
        *,
        phase: str,
        kind: str,
        point_id: str,
        lsn: Optional[int] = None,
        record_kind: Optional[str] = None,
        page_id: Optional[int] = None,
        page_lsn: Optional[int] = None,
    ) -> PersistencePoint:
        """持久化完成后调用；记录断点并按计划触发断电。"""

        self._seq += 1
        point = PersistencePoint(
            seq=self._seq,
            point_id=point_id,
            phase=phase,
            kind=kind,
            lsn=lsn,
            record_kind=record_kind,
            page_id=page_id,
            page_lsn=page_lsn,
        )
        self.events.append(point)
        if self.crash_at is not None and self._seq == self.crash_at:
            raise PowerFailure(point)
        return point

    @property
    def event_count(self) -> int:
        return self._seq
