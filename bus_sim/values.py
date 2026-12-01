"""四值逻辑与总线裁决。

信号取值：

- ``Value.ZERO`` 逻辑 0
- ``Value.ONE``  逻辑 1
- ``Value.Z``    高阻（总线裁决时忽略）
- ``Value.X``    未知

总线裁决规则（题面）：

1. 忽略全部高阻驱动；
2. 没有有效驱动时结果为高阻；
3. 只要存在未知驱动，结果为未知；
4. 零与一同时争用时结果为未知；
5. 有效驱动全部相同则取该值。
"""

from __future__ import annotations

from enum import Enum
from typing import Iterable


class Value(str, Enum):
    """四值逻辑电平。继承 ``str`` 便于序列化与可读输出。"""

    ZERO = "0"
    ONE = "1"
    Z = "Z"
    X = "X"

    @classmethod
    def coerce(cls, value: "Value | str") -> "Value":
        """把 ``'0'/'1'/'Z'/'X'``（大小写均可）转换为 :class:`Value`。"""
        if isinstance(value, Value):
            return value
        if not isinstance(value, str):
            raise ValueError(f"无法把 {value!r} 解释为逻辑值")
        try:
            return cls(value.upper())
        except ValueError as exc:
            raise ValueError(f"非法逻辑值 {value!r}，应为 0/1/Z/X") from exc

    @property
    def is_driven(self) -> bool:
        """该值是否为有效驱动（非高阻）。"""
        return self is not Value.Z

    @property
    def is_known(self) -> bool:
        """该值是否为确定电平（0 或 1）。"""
        return self in (Value.ZERO, Value.ONE)


class DelayMode(str, Enum):
    """连线延迟模式。"""

    TRANSPORT = "transport"
    INERTIAL = "inertial"


def resolve(drivers: Iterable[Value]) -> Value:
    """对一个节点上的全部驱动做总线裁决。

    高阻被忽略；存在未知驱动或 0/1 争用时结果为 :data:`Value.X`；
    全部为高阻时结果为 :data:`Value.Z`。
    """
    seen_zero = False
    seen_one = False
    seen_unknown = False
    count = 0
    for raw in drivers:
        driver = Value.coerce(raw)
        count += 1
        if driver is Value.Z:
            continue
        if driver is Value.X:
            seen_unknown = True
        elif driver is Value.ZERO:
            seen_zero = True
        else:
            seen_one = True
    if count == 0:
        return Value.Z
    if seen_unknown or (seen_zero and seen_one):
        return Value.X
    if seen_zero:
        return Value.ZERO
    if seen_one:
        return Value.ONE
    return Value.Z


# 语义别名：显式表达“总线”场景。
resolve_bus = resolve
