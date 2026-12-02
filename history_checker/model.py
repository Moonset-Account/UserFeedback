"""数据模型：消息、队列规格、调用记录与检查结果。

时序用一条共享的全局事件时间轴描述：每个调用有一个调用位置（call_position）
和一个返回位置（return_position），位置小的事件先发生。返回位置为 None 表示
记录结束时该调用尚未返回。

线性化的硬约束：若调用 A 的返回位置小于调用 B 的调用位置（A 已返回之后 B 才
发起），则 A 必须排在 B 之前。除此之外，调用之间允许任意重排。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class Message:
    """一条消息。``value`` 是可被观测到的值（要求可哈希）；
    ``identity`` 区分值相同但身份不同的消息。"""

    identity: Any
    value: Any

    def __post_init__(self) -> None:
        try:
            hash(self.value)
        except TypeError as exc:  # pragma: no cover - 防御性校验
            raise TypeError("Message.value 必须是可哈希值") from exc


@dataclass(frozen=True)
class QueueSpec:
    """有界队列规格。capacity 必须为正整数。"""

    name: str
    capacity: int
    initial: tuple[Message, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.capacity, int) or isinstance(self.capacity, bool):
            raise TypeError("capacity 必须是 int")
        if self.capacity <= 0:
            raise ValueError("capacity 必须为正整数")
        if len(self.initial) > self.capacity:
            raise ValueError(f"队列 {self.name!r} 初始消息数超过容量")


@dataclass(frozen=True)
class Operation:
    """一次调用的公共字段。

    op_kind 取值：
      * ``"enqueue"``：配合 ``queue`` 与 ``message``
      * ``"dequeue"``：配合 ``queue``
      * ``"transfer"``：配合 ``source`` 与 ``destination``

    observed 是该调用返回时的观测值：
      * enqueue 成功为 True，满为 "full"
      * dequeue 成功为消息值（Message.value），空为 "empty"
      * transfer 成功为 True，源空为 "empty"，目的满为 "full"

    未返回的调用（return_position is None）observed 必须为 None。
    """

    op_id: Any
    op_kind: str
    call_position: int
    return_position: Optional[int]
    observed: Any = None
    queue: Optional[str] = None
    message: Optional[Message] = None
    source: Optional[str] = None
    destination: Optional[str] = None

    @property
    def pending(self) -> bool:
        return self.return_position is None

    def describe(self) -> str:
        if self.op_kind == "enqueue":
            return f"enqueue({self.queue!r}, value={self.message.value!r})"
        if self.op_kind == "dequeue":
            return f"dequeue({self.queue!r})"
        return f"transfer({self.source!r} -> {self.destination!r})"


@dataclass(frozen=True)
class Step:
    """线性化中的一步：一次原子执行及其之后的全部队列快照。"""

    index: int
    op_id: Any
    description: str
    result: Any
    queues_after: dict[str, tuple[Any, ...]]


@dataclass(frozen=True)
class Explainable:
    """存在与观测一致的逐次原子执行顺序。"""

    linearization: tuple[Any, ...]
    steps: tuple[Step, ...]
    ignored_pending: tuple[Any, ...]
    prefix_size: int


@dataclass(frozen=True)
class Unexplainable:
    """最早无法解释的记录前缀。"""

    prefix_size: int
    failed_at_event_position: int
    failed_op_id: Any
    reason: str
    checked_events: int


@dataclass(frozen=True)
class Recording:
    """一份完整录像：队列规格 + 按事件时间排列的调用记录。"""

    queues: tuple[QueueSpec, ...]
    operations: tuple[Operation, ...]

    def __post_init__(self) -> None:
        self._validate()

    # ------------------------------------------------------------------ #
    def _validate(self) -> None:
        if not self.queues:
            raise ValueError("至少需要一个队列")
        names = [q.name for q in self.queues]
        if len(set(names)) != len(names):
            raise ValueError("队列名称必须唯一")
        name_set = set(names)

        if not self.operations:
            raise ValueError("至少需要一次调用")
        ids = [op.op_id for op in self.operations]
        if len(set(ids)) != len(ids):
            raise ValueError("op_id 必须唯一")

        positions: list[int] = []
        for op in self.operations:
            if op.op_kind not in ("enqueue", "dequeue", "transfer"):
                raise ValueError(f"未知操作类型: {op.op_kind!r}")
            if not isinstance(op.call_position, int) or isinstance(
                op.call_position, bool
            ):
                raise TypeError("call_position 必须是 int")
            positions.append(op.call_position)

            if op.pending:
                if op.return_position is not None:
                    raise ValueError("未返回调用的 return_position 必须为 None")
                if op.observed is not None:
                    raise ValueError("未返回调用不能携带 observed")
            else:
                if not isinstance(op.return_position, int) or isinstance(
                    op.return_position, bool
                ):
                    raise TypeError("return_position 必须是 int 或 None")
                if op.return_position <= op.call_position:
                    raise ValueError("return_position 必须严格大于 call_position")
                positions.append(op.return_position)
                self._validate_observed(op)

            if op.op_kind == "enqueue":
                if op.queue is None or op.message is None:
                    raise ValueError("enqueue 需要 queue 与 message")
                if op.queue not in name_set:
                    raise ValueError(f"未知队列: {op.queue!r}")
            elif op.op_kind == "dequeue":
                if op.queue is None:
                    raise ValueError("dequeue 需要 queue")
                if op.queue not in name_set:
                    raise ValueError(f"未知队列: {op.queue!r}")
            else:
                if op.source is None or op.destination is None:
                    raise ValueError("transfer 需要 source 与 destination")
                if op.source not in name_set or op.destination not in name_set:
                    raise ValueError("transfer 引用了未知队列")
                if op.source == op.destination:
                    raise ValueError("transfer 的源与目的不能相同")

        if any(p < 0 for p in positions):
            raise ValueError("事件位置必须为非负整数")
        if len(set(positions)) != len(positions):
            raise ValueError("所有调用/返回事件位置必须互不相同")

    @staticmethod
    def _validate_observed(op: Operation) -> None:
        if op.op_kind == "enqueue":
            if op.observed not in (True, "full"):
                raise ValueError("enqueue 的 observed 只能是 True 或 'full'")
        elif op.op_kind == "dequeue":
            if op.observed == "empty":
                return
            if isinstance(op.observed, bool) or not _hashable(op.observed):
                raise ValueError("dequeue 的 observed 只能是消息值或 'empty'")
        else:
            if op.observed not in (True, "empty", "full"):
                raise ValueError(
                    "transfer 的 observed 只能是 True、'empty' 或 'full'"
                )

    # ------------------------------------------------------------------ #
    def events_in_order(self) -> list[tuple[int, str, Operation]]:
        """返回按全局位置排序的事件流 (position, kind, operation)。"""
        events: list[tuple[int, str, Operation]] = []
        for op in self.operations:
            events.append((op.call_position, "call", op))
            if not op.pending:
                events.append((op.return_position, "return", op))
        events.sort(key=lambda e: e[0])
        return events


def _hashable(value: Any) -> bool:
    try:
        hash(value)
    except TypeError:
        return False
    return True
