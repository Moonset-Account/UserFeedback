"""数据模型：调用链、跳配置与结果回执。

调用链按"面向调用方在前、源头在后"的顺序排列：hops[0] 是最外层
（直接面向调用方的代理），hops[-1] 是最内层（紧邻源头的代理）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping


class Status(str, Enum):
    """回执携带的原始状态。"""

    SUCCESS = "success"
    FAULT = "fault"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class HopConfig:
    """单跳配置，随请求固定。

    classification: 上游故障类别 -> 本跳契约类别 的映射表。
    max_retries:    本跳局部重试上限。
    retryable:      允许触发本跳重试的（本跳契约）类别。
    backup:         备用上游标识；为 None 表示本跳没有备用上游。
    """

    name: str
    classification: Mapping[str, str] = field(default_factory=dict)
    max_retries: int = 0
    retryable: tuple[str, ...] = ()
    backup: str | None = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("hop name must be non-empty")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if self.backup is not None and self.backup == self.name:
            raise ValueError("backup upstream must differ from the hop itself")


@dataclass(frozen=True)
class CallChain:
    """调用链：有序的跳配置，hops[0] 面向调用方。"""

    hops: tuple[HopConfig, ...]

    def __post_init__(self) -> None:
        if not self.hops:
            raise ValueError("chain must contain at least one hop")
        names = [h.name for h in self.hops]
        if len(set(names)) != len(names):
            raise ValueError("hop names must be unique within a chain")


@dataclass(frozen=True)
class Receipt:
    """同一尝试（attempt）内某一跳送达的结果回执。

    hop:      发出回执的跳名，必须在调用链中。
    attempt:  尝试序号，从 1 开始单调递增。
    status:   原始状态（成功 / 故障 / 超时）。
    category: 故障或超时时的原始类别（即上游契约中的类别）；
              成功回执不得携带类别。
    terminal: 是否为该跳在该尝试内的终止回执。
    via:      "primary" 主上游 / "backup" 备用上游。
    """

    hop: str
    attempt: int
    status: Status
    category: str | None = None
    terminal: bool = False
    via: str = "primary"

    def __post_init__(self) -> None:
        if self.attempt < 1:
            raise ValueError("attempt must be >= 1")
        if self.status is Status.SUCCESS and self.category is not None:
            raise ValueError("success receipt must not carry a fault category")
        if self.status is not Status.SUCCESS and not self.category:
            raise ValueError("fault/timeout receipt must carry a category")
        if self.via not in ("primary", "backup"):
            raise ValueError("via must be 'primary' or 'backup'")
