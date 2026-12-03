"""内存保护键（MPK）隔离编排器。

公开 API：
    plan_transition(spec)        生成满足新策略的最小换键操作序列
    simulate(spec, operations)   逐步执行操作并校验每一步的安全性
    prepare(spec)                规范化并校验输入，返回内部表示
"""

from .model import (
    NONE,
    READ,
    WRITE,
    InvalidSpec,
    SafetyViolation,
    Prepared,
    prepare,
)
from .planner import plan_transition
from .simulator import simulate

__all__ = [
    "NONE",
    "READ",
    "WRITE",
    "InvalidSpec",
    "SafetyViolation",
    "Prepared",
    "prepare",
    "plan_transition",
    "simulate",
]
