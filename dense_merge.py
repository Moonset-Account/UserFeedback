"""dense_merge — 多已排序分片的稠密秩（dense rank）归并分页模块。

离线计算服务从多个分片读取浮点得分，每个分片内部按比较规则只升不降。
本模块把多个分片归并为一条全序流，按稠密秩（并列同秩、秩次不跳号）
向客户端分页签发结果，并签发可恢复的分片快照游标：

* 分片内只升不降的读取游标：游标记录每个分片已消费的行数（offsets）。
* 跨分片一致的比较规则：所有分片共用同一 ``score_key`` 规范化与排序。
* 缺失值放置：``missing="first"`` 或 ``missing="last"``，
  ``None`` 与 ``NaN`` 都视为缺失。
* 正负零按同一分数处理：``-0.0`` 规范化为 ``+0.0``，同秩且相邻。
* 分片快照标识：游标携带各分片的 ``snapshot_id``；重连时若任一分片
  已被替换（快照标识不同），旧游标明确失效，抛出 ``SnapshotInvalidated``。
* 并列跨页：页边界落在相等分数组中间时，下一页从同秩继续，
  在其他分片延续的并列行会被正确纳入，不丢不重。

仅使用标准库，Python 3.11。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional, Sequence, Tuple

__all__ = [
    "MISSING_FIRST",
    "MISSING_LAST",
    "MergeError",
    "UnsortedShardError",
    "SnapshotInvalidated",
    "InvalidCursor",
    "Shard",
    "Cursor",
    "PageRow",
    "Page",
    "Merger",
    "score_key",
    "is_missing",
]

MISSING_FIRST = "first"
MISSING_LAST = "last"

_MISSING_PLACEMENTS = (MISSING_FIRST, MISSING_LAST)


class MergeError(Exception):
    """归并模块所有异常的基类。"""


class UnsortedShardError(MergeError):
    """分片内行序违反只升不降约束。"""


class SnapshotInvalidated(MergeError):
    """游标携带的快照标识与当前分片不一致（分片已被替换）。"""


class InvalidCursor(MergeError):
    """游标结构非法（分片数量不符、偏移越界等）。"""


def is_missing(value: Any) -> bool:
    """判断得分是否为缺失值：``None`` 或 ``NaN`` 视为缺失。"""
    if value is None:
        return True
    return isinstance(value, float) and math.isnan(value)


def score_key(value: Any, missing: str = MISSING_LAST) -> Tuple[int, float]:
    """把得分规范化为可比较的排序键，跨分片共用同一规则。

    返回 ``(tier, number)``：

    * 缺失值：``missing="first"`` 时为 ``(0, 0.0)``（排最前），
      ``missing="last"`` 时为 ``(2, 0.0)``（排最后）；
    * 数值：``(1, float(value))``，其中 ``-0.0`` 规范化为 ``+0.0``，
      因此正负零的键完全相等，按同一分数处理。
    """
    if missing not in _MISSING_PLACEMENTS:
        raise ValueError(f"unknown missing placement: {missing!r}")
    if is_missing(value):
        return (0, 0.0) if missing == MISSING_FIRST else (2, 0.0)
    number = float(value)
    if number == 0.0:
        number = 0.0  # 规范化 -0.0 -> +0.0，正负零同分
    return (1, number)


def _normalize_row(row: Any, shard_id: str, position: int) -> Tuple[Any, Any, Any]:
    """把分片行规范化为 ``(score, row_id, payload)``。

    接受 ``(score, row_id)`` 或 ``(score, row_id, payload)`` 形式的元组，
    或带有 ``score`` / ``id`` 键（可选 ``payload``）的映射。
    """
    if isinstance(row, dict):
        try:
            score = row["score"]
            row_id = row["id"]
        except KeyError as exc:
            raise MergeError(
                f"shard {shard_id!r} row {position}: missing key {exc}"
            ) from exc
        return score, row_id, row.get("payload")
    if isinstance(row, (tuple, list)):
        if len(row) == 2:
            return row[0], row[1], None
        if len(row) == 3:
            return row[0], row[1], row[2]
    raise MergeError(
        f"shard {shard_id!r} row {position}: unsupported row shape {row!r}"
    )


@dataclass(frozen=True)
class Shard:
    """一个已排序分片的快照视图。

    ``rows`` 内每行按 ``score_key`` 只升不降；``snapshot_id`` 由服务端
    在签发时给定，分片被替换时必须更换，客户端重连时据此判定游标失效。
    """

    shard_id: str
    snapshot_id: str
    rows: Tuple[Any, ...]

    def __init__(self, shard_id: str, snapshot_id: str, rows: Sequence[Any]):
        object.__setattr__(self, "shard_id", shard_id)
        object.__setattr__(self, "snapshot_id", snapshot_id)
        object.__setattr__(self, "rows", tuple(rows))


@dataclass(frozen=True)
class Cursor:
    """分页游标：各分片已消费行数 + 签发时的分片快照标识。"""

    offsets: Tuple[int, ...]
    snapshots: Tuple[str, ...]

    def to_dict(self) -> dict:
        """序列化为可 JSON 化的字典，便于签发给客户端。"""
        return {"offsets": list(self.offsets), "snapshots": list(self.snapshots)}

    @staticmethod
    def from_dict(data: Any) -> "Cursor":
        """从 ``to_dict`` 的产物恢复游标。"""
        if not isinstance(data, dict):
            raise InvalidCursor(f"cursor must be a mapping, got {type(data).__name__}")
        try:
            offsets = tuple(int(o) for o in data["offsets"])
            snapshots = tuple(str(s) for s in data["snapshots"])
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidCursor(f"malformed cursor: {exc}") from exc
        return Cursor(offsets=offsets, snapshots=snapshots)


@dataclass(frozen=True)
class PageRow:
    """页内一行：稠密秩、规范化后的得分、来源分片与行标识。"""

    rank: int
    score: Optional[float]  # 缺失值为 None；数值为 float，-0.0 已规范化
    shard_id: str
    row_id: Any
    payload: Any = None


@dataclass(frozen=True)
class Page:
    """一页结果。"""

    rows: Tuple[PageRow, ...]
    next_cursor: Cursor
    done: bool  # True 表示归并流已耗尽
    total: int  # 归并流总行数（统计量，与快照无关）


class Merger:
    """把多个已排序分片归并为稠密秩分页流。

    参数：
        shards:   :class:`Shard` 序列，顺序即并列时的分片决胜顺序。
        missing:  缺失值放置，``"first"`` 或 ``"last"``。

    归并全序为 ``(score_key, 分片序号, 分片内行号)``，因此相等分数
    （含正负零、含缺失值同层）按分片顺序再按分片内顺序稳定展开，
    跨页续读不丢不重。
    """

    def __init__(self, shards: Sequence[Shard], missing: str = MISSING_LAST):
        if missing not in _MISSING_PLACEMENTS:
            raise ValueError(f"unknown missing placement: {missing!r}")
        self._missing = missing
        self._shards = tuple(shards)
        if not self._shards:
            raise MergeError("at least one shard is required")

        # 归并全序的物化视图：每项 (key, shard_idx, position, score, row_id, payload)
        order = []
        for shard_idx, shard in enumerate(self._shards):
            previous_key = None
            for position, raw in enumerate(shard.rows):
                score, row_id, payload = _normalize_row(raw, shard.shard_id, position)
                key = score_key(score, missing)
                if previous_key is not None and key < previous_key:
                    raise UnsortedShardError(
                        f"shard {shard.shard_id!r} row {position}: "
                        f"score {score!r} is below its predecessor; "
                        f"shards must be non-decreasing"
                    )
                previous_key = key
                normalized_score = None if key[0] != 1 else key[1]
                order.append((key, shard_idx, position, normalized_score, row_id, payload))
        order.sort(key=lambda item: (item[0], item[1], item[2]))
        self._order = tuple(order)

        # 稠密秩：得分（排序键）变化时秩次 +1，并列同秩、不跳号。
        ranks = []
        current_rank = 0
        previous_key = None
        for item in self._order:
            if item[0] != previous_key:
                current_rank += 1
                previous_key = item[0]
            ranks.append(current_rank)
        self._ranks = tuple(ranks)

    # ------------------------------------------------------------------
    # 统计与快照信息
    # ------------------------------------------------------------------
    @property
    def total_rows(self) -> int:
        """归并流总行数。"""
        return len(self._order)

    @property
    def snapshots(self) -> Tuple[str, ...]:
        """当前各分片的快照标识（签发游标时写入游标）。"""
        return tuple(shard.snapshot_id for shard in self._shards)

    def initial_cursor(self) -> Cursor:
        """流起始位置的游标。"""
        return Cursor(
            offsets=tuple(0 for _ in self._shards),
            snapshots=self.snapshots,
        )

    # ------------------------------------------------------------------
    # 分页
    # ------------------------------------------------------------------
    def _check_cursor(self, cursor: Cursor) -> int:
        """校验游标并返回归并流中的起始下标。"""
        if not isinstance(cursor, Cursor):
            raise InvalidCursor(f"expected Cursor, got {type(cursor).__name__}")
        if len(cursor.offsets) != len(self._shards):
            raise InvalidCursor(
                f"cursor has {len(cursor.offsets)} shard offsets, "
                f"expected {len(self._shards)}"
            )
        if tuple(cursor.snapshots) != self.snapshots:
            raise SnapshotInvalidated(
                f"cursor snapshots {tuple(cursor.snapshots)!r} do not match "
                f"current shard snapshots {self.snapshots!r}; "
                f"a shard was replaced, restart pagination from a fresh cursor"
            )
        start = 0
        for offset, shard in zip(cursor.offsets, self._shards):
            if not isinstance(offset, int) or offset < 0 or offset > len(shard.rows):
                raise InvalidCursor(
                    f"offset {offset!r} out of range for shard {shard.shard_id!r}"
                )
            start += offset
        return start

    def page(self, cursor: Optional[Cursor] = None, limit: int = 100) -> Page:
        """读取一页。

        ``cursor=None`` 表示从头开始。返回的 :class:`Page` 携带
        ``next_cursor``，可序列化后签发给客户端，重连后在快照未变的
        :class:`Merger` 上继续翻页；若分片已被替换则抛
        :class:`SnapshotInvalidated`。
        """
        if not isinstance(limit, int) or limit < 1:
            raise ValueError(f"limit must be a positive integer, got {limit!r}")
        if cursor is None:
            cursor = self.initial_cursor()
        start = self._check_cursor(cursor)

        chunk = self._order[start : start + limit]
        consumed = [0] * len(self._shards)
        rows = []
        for i, item in enumerate(chunk):
            _, shard_idx, _, score, row_id, payload = item
            consumed[shard_idx] += 1
            rows.append(
                PageRow(
                    rank=self._ranks[start + i],
                    score=score,
                    shard_id=self._shards[shard_idx].shard_id,
                    row_id=row_id,
                    payload=payload,
                )
            )
        next_cursor = Cursor(
            offsets=tuple(
                cursor.offsets[i] + consumed[i] for i in range(len(self._shards))
            ),
            snapshots=self.snapshots,
        )
        end = start + len(chunk)
        return Page(
            rows=tuple(rows),
            next_cursor=next_cursor,
            done=end >= len(self._order),
            total=len(self._order),
        )

    def drain(self, limit: int = 100) -> Tuple[PageRow, ...]:
        """从头翻完全部页，返回完整行序列（便于与分页结果对拍）。"""
        rows = []
        cursor = None
        while True:
            result = self.page(cursor, limit)
            rows.extend(result.rows)
            if result.done:
                return tuple(rows)
            cursor = result.next_cursor
