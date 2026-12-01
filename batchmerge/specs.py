"""核心领域类型与版本规格。

本模块只定义纯数据类型（dataclass）与少量无副作用的校验/指纹工具，
不依赖任何第三方库。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import Enum
from typing import Tuple


class OverlapRule(str, Enum):
    """重叠位置的明确聚合规则。"""

    FIRST = "first"          # 保留首个窗口的分数
    LAST = "last"            # 保留最后到达窗口的分数
    MEAN = "mean"            # 算术平均
    MAX = "max"              # 取最大值
    SUM = "sum"              # 求和


class RequestState(str, Enum):
    """请求在引擎内的生命周期状态。"""

    PENDING = "pending"      # 窗口尚未全部流出
    COMPLETED = "completed"  # 全部位置按序流出
    CANCELED = "canceled"    # 到达取消时刻后终止
    FAILED = "failed"        # 某个窗口重试用尽，无法完成


@dataclass(frozen=True)
class VersionSpec:
    """某个模型版本的窗口规格与有效边界。

    Attributes:
        version_id:        模型版本标识。
        window_size:       窗口逻辑长度（token 数），必须 > 0。
        stride:            相邻窗口起点间隔，0 < stride <= window_size。
        overlap_rule:      重叠位置的聚合规则。
        boundary_timeout:  边界窗口（序列首尾被裁剪过的窗口）的超时时间，
                           ``None`` 表示不超时。
        default_timeout:   内部窗口的超时时间，``None`` 表示不超时。
        max_attempts:      每个窗口的最大尝试次数（含首次）。
        valid_after:       该版本开始生效的时间点（滚动更新用）。
        valid_before:      该版本停止生效的时间点，``None`` 表示长期有效。
    """

    version_id: str
    window_size: int
    stride: int
    overlap_rule: OverlapRule
    boundary_timeout: float | None = None
    default_timeout: float | None = None
    max_attempts: int = 3
    valid_after: float = float("-inf")
    valid_before: float | None = None

    def __post_init__(self) -> None:
        if self.window_size <= 0:
            raise ValueError("window_size 必须为正整数")
        if not (0 < self.stride <= self.window_size):
            raise ValueError("stride 必须满足 0 < stride <= window_size")
        if self.max_attempts <= 0:
            raise ValueError("max_attempts 必须为正整数")
        if self.boundary_timeout is not None and self.boundary_timeout <= 0:
            raise ValueError("boundary_timeout 必须为正数或 None")
        if self.default_timeout is not None and self.default_timeout <= 0:
            raise ValueError("default_timeout 必须为正数或 None")
        if self.valid_before is not None and self.valid_before <= self.valid_after:
            raise ValueError("valid_before 必须晚于 valid_after")

    def active_at(self, when: float) -> bool:
        """版本在给定时间点是否处于有效区间内。"""
        if when < self.valid_after:
            return False
        if self.valid_before is not None and when >= self.valid_before:
            return False
        return True


@dataclass(frozen=True)
class Request:
    """一个客户端请求。"""

    request_id: str
    client_id: str
    version_id: str
    token_count: int
    submit_time: float = 0.0
    cancel_time: float | None = None

    def __post_init__(self) -> None:
        if self.token_count < 0:
            raise ValueError("token_count 不能为负数")
        if self.cancel_time is not None and self.cancel_time < self.submit_time:
            raise ValueError("cancel_time 不能早于 submit_time")


@dataclass(frozen=True)
class PrefixSummary:
    """窗口已算前缀摘要，用于重试时的前缀重用。

    只有模型版本、前缀内容指纹、有效范围三者同时一致，摘要才可被重用。
    """

    version_id: str
    fingerprint: str
    valid_from: int
    valid_to: int
    length: int


@dataclass(frozen=True)
class Window:
    """一个切分出来的窗口。"""

    window_id: str
    request_id: str
    version_id: str
    index: int
    start: int
    end: int               # 左闭右开
    is_boundary: bool      # 首尾被裁剪过的窗口（含整个序列短于窗口的情形）
    prefix: Tuple[int, ...]
    slots: int = 1         # 在物理批次中占用的填充位

    @property
    def length(self) -> int:
        return self.end - self.start

    def prefix_summary(self) -> PrefixSummary:
        digest = hashlib.sha256(
            repr((self.version_id, self.prefix, self.start, self.end)).encode("utf-8")
        ).hexdigest()
        return PrefixSummary(
            version_id=self.version_id,
            fingerprint=digest,
            valid_from=self.start,
            valid_to=self.end,
            length=len(self.prefix),
        )


@dataclass(frozen=True)
class ScoreChunk:
    """一次窗口尝试成功后返回的分数块。"""

    window_id: str
    request_id: str
    positions: Tuple[int, ...]
    scores: Tuple[float, ...]
    attempt: int
    prefix_reused: bool


def make_fingerprint(version_id: str, prefix: Tuple[int, ...],
                     valid_from: int, valid_to: int) -> str:
    """供测试/外部代码构造等价前缀指纹的工具函数。"""
    digest = hashlib.sha256(
        repr((version_id, prefix, valid_from, valid_to)).encode("utf-8")
    ).hexdigest()
    return digest
