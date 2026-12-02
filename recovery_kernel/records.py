"""持久化日志记录模型（带序号 LSN）。

本模块实现题面要求的四类日志记录：

* :class:`UpdateRecord` —— 普通更新，携带事务前链 ``prev_lsn``、页编号
  ``page_id``、槽位 ``slot_id`` 以及前值 ``before`` / 后值 ``after``。
* :class:`CommitRecord` —— 提交记录。
* :class:`AbortRecord` —— 终止（回滚完成）记录。
* :class:`CompensationRecord`（CLR）—— 补偿记录，自带重做值
  ``redo_value`` 以及该事务下一条要撤销的记录序号 ``undo_next_lsn``，
  并额外用 ``target_lsn`` 指明它补偿的那条更新，便于幂等校验。

所有记录都是不可变的（``frozen=True``），``lsn`` 即全局单调递增的日志序号，
从 1 开始，与它在稳定日志列表中的位置一一对应（``log[lsn - 1]``）。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

# 记录类型标签，同时用于序列化与分析。
UPDATE = "update"
COMMIT = "commit"
ABORT = "abort"
CLR = "clr"

TERMINAL_KINDS = (COMMIT, ABORT)
PAGE_BEARING_KINDS = (UPDATE, CLR)


class RecoveryError(RuntimeError):
    """恢复过程中遇到违反内核不变量的日志/磁盘状态。"""


@dataclass(frozen=True)
class LogRecord:
    """所有日志记录的基类。

    ``prev_lsn`` 是同一事务上一条记录的序号（事务前链）；事务的第一条
    记录为 ``None``。
    """

    lsn: int
    txn_id: str
    prev_lsn: Optional[int] = None

    @property
    def kind(self) -> str:
        return type(self).KIND  # type: ignore[attr-defined]


@dataclass(frozen=True)
class UpdateRecord(LogRecord):
    """普通更新记录：事务前链 + 页号 + 槽号 + 前/后值。"""

    page_id: int = 0
    slot_id: int = 0
    before: Any = None
    after: Any = None

    KIND = UPDATE


@dataclass(frozen=True)
class CommitRecord(LogRecord):
    """事务提交记录（终结记录）。"""

    KIND = COMMIT


@dataclass(frozen=True)
class AbortRecord(LogRecord):
    """事务终止记录：表示该事务的撤销链已经全部完成（终结记录）。"""

    KIND = ABORT


@dataclass(frozen=True)
class CompensationRecord(LogRecord):
    """补偿日志记录（CLR）。

    :param redo_value: 重放该 CLR 时要写入槽位的值（即被补偿更新的前值）。
    :param undo_next_lsn: 本事务下一条需要撤销的原始更新序号；``None`` 表示
        整条撤销链已走完。
    :param target_lsn: 本 CLR 所补偿的 :class:`UpdateRecord` 的序号。
    """

    page_id: int = 0
    slot_id: int = 0
    redo_value: Any = None
    undo_next_lsn: Optional[int] = None
    target_lsn: int = 0

    KIND = CLR


def make_update(
    lsn: int,
    txn_id: str,
    prev_lsn: Optional[int],
    page_id: int,
    slot_id: int,
    before: Any,
    after: Any,
) -> UpdateRecord:
    return UpdateRecord(
        lsn=lsn,
        txn_id=txn_id,
        prev_lsn=prev_lsn,
        page_id=page_id,
        slot_id=slot_id,
        before=before,
        after=after,
    )


def make_commit(lsn: int, txn_id: str, prev_lsn: Optional[int]) -> CommitRecord:
    return CommitRecord(lsn=lsn, txn_id=txn_id, prev_lsn=prev_lsn)


def make_abort(lsn: int, txn_id: str, prev_lsn: Optional[int]) -> AbortRecord:
    return AbortRecord(lsn=lsn, txn_id=txn_id, prev_lsn=prev_lsn)


def make_clr(
    lsn: int,
    txn_id: str,
    prev_lsn: Optional[int],
    target: UpdateRecord,
    undo_next_lsn: Optional[int],
) -> CompensationRecord:
    """根据被补偿的更新记录构造一条 CLR。

    CLR 的重做值取更新的前值（撤销即恢复旧值），``undo_next_lsn`` 取该更新
    在事务前链上的前驱序号。
    """

    return CompensationRecord(
        lsn=lsn,
        txn_id=txn_id,
        prev_lsn=prev_lsn,
        page_id=target.page_id,
        slot_id=target.slot_id,
        redo_value=target.before,
        undo_next_lsn=undo_next_lsn,
        target_lsn=target.lsn,
    )


# ---------------------------------------------------------------------------
# 轻量序列化：日志记录与 JSON 兼容字典之间互转，便于检查“已持久化的带序号日志”。
# 约定槽值为 JSON 标量（int / str / bool / None），本内核的合成数据均为 int。
# ---------------------------------------------------------------------------

_RECORD_CLASSES = {
    UPDATE: UpdateRecord,
    COMMIT: CommitRecord,
    ABORT: AbortRecord,
    CLR: CompensationRecord,
}


def record_to_dict(record: LogRecord) -> dict[str, Any]:
    data = asdict(record)
    data["kind"] = record.kind
    return data


def record_from_dict(data: dict[str, Any]) -> LogRecord:
    kind = data["kind"]
    cls = _RECORD_CLASSES[kind]
    fields = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    kwargs = {k: v for k, v in data.items() if k in fields}
    return cls(**kwargs)


def log_to_dicts(log: list[LogRecord]) -> list[dict[str, Any]]:
    return [record_to_dict(r) for r in log]


def log_from_dicts(dicts: list[dict[str, Any]]) -> list[LogRecord]:
    return [record_from_dict(d) for d in dicts]
