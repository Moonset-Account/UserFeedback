"""跨超步消息与到达次序策略。

BSP 规则：超步 ``s`` 中发出的消息全部进入超步 ``s+1`` 的收件箱，
在屏障之后才可被读取。同一收件箱内的消息按 :class:`ArrivalPolicy`
给出的次序投递；策略可以制造重复投递（同一候选距离出现多次）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence


@dataclass(frozen=True)
class Message:
    """一条候选距离消息。

    :param sender: 发送方顶点 id（超步 0 源点自举消息为 ``None``）。
    :param recipient: 接收方顶点 id。
    :param value: 候选距离（有符号整数）。
    :param via_edge: 该候选经由的边 id（源点自举消息为 ``None``）。
    :param superstep: 投递目标超步编号（发送超步 + 1）。
    """

    sender: Any
    recipient: Any
    value: int
    via_edge: Any
    superstep: int

    def __post_init__(self) -> None:
        if not isinstance(self.value, int) or isinstance(self.value, bool):
            raise TypeError(f"message value must be an int, got {type(self.value)!r}")
        if self.superstep < 1:
            raise ValueError("messages can only be delivered from superstep 1")


class ArrivalPolicy:
    """到达次序策略接口。"""

    def order(self, messages: Sequence[Message]) -> list[Message]:
        """返回本轮某收件箱的实际投递序列（可含重复项）。"""
        raise NotImplementedError

    def reset(self) -> None:
        """每个超步屏障后回调，用于有状态脚本复位。"""


class DefaultArrivalPolicy(ArrivalPolicy):
    """默认确定次序：按 (发送方, 经由边, 候选值) 升序，不去重。

    不去重是刻意的：传输层保留重复消息，由顶点计算以取最小值的方式
    幂等消化，从而满足“可重复送达同一轮的改进消息”。
    """

    def order(self, messages: Sequence[Message]) -> list[Message]:
        return sorted(messages, key=lambda m: (m.sender, m.via_edge, m.value))


class ScriptedArrivalPolicy(ArrivalPolicy):
    """测试用脚本策略。

    :param key: 排序键函数，为 ``None`` 时退化为默认策略的键。
    :param duplicates: ``(recipient, superstep, value) -> 额外重复次数``
        的函数；返回 ``k`` 表示该消息在对应轮次额外投递 ``k`` 份。
    """

    def __init__(
        self,
        key: Callable[[Message], Any] | None = None,
        duplicates: Callable[[Any, int, int], int] | None = None,
    ) -> None:
        self._key = key
        self._duplicates = duplicates
        self.delivered: list[Message] = []
        """按实际投递顺序记录的全部消息（含重复），供测试断言。"""

    def order(self, messages: Sequence[Message]) -> list[Message]:
        if self._key is None:
            ordered = sorted(messages, key=lambda m: (m.sender, m.via_edge, m.value))
        else:
            ordered = sorted(messages, key=self._key)
        result: list[Message] = []
        for m in ordered:
            result.append(m)
            if self._duplicates is not None:
                extra = self._duplicates(m.recipient, m.superstep, m.value)
                if extra < 0:
                    raise ValueError("duplicate count must be non-negative")
                result.extend([m] * extra)
        self.delivered.extend(result)
        return result

    def reset(self) -> None:
        # 投递轨迹跨超步累积，不在此清空；需要清空由测试自行 new 一个策略。
        return None
