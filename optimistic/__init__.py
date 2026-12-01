"""小型乐观执行内核（Time Warp 风格的离散事件引擎）。

公开 API 见 :mod:`optimistic.kernel` 与 :mod:`optimistic.scenarios`。
"""

from .kernel import (
    Derived,
    Effect,
    EventRule,
    KernelError,
    Message,
    OptimisticKernel,
    Send,
    Deliver,
    Synchronize,
)
from .scenarios import (
    chain_rule,
    committed_projection,
    serial_execute,
)

__all__ = [
    "Derived",
    "Effect",
    "EventRule",
    "KernelError",
    "Message",
    "OptimisticKernel",
    "Send",
    "Deliver",
    "Synchronize",
    "chain_rule",
    "committed_projection",
    "serial_execute",
]
