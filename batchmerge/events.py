"""离散事件模拟的轨迹事件与汇总结果。

所有事件按发生时间进入 ``RunResult.trace``，测试据此检查：
跨版本滚动更新、边界窗口超时、取消与旧结果迟到、每个物理批次的占位。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .batcher import PhysicalBatch
from .specs import PrefixSummary, RequestState, ScoreChunk


@dataclass(frozen=True)
class Submitted:
    time: float
    request_id: str
    version_id: str
    window_count: int


@dataclass(frozen=True)
class Deployed:
    time: float
    version_id: str
    valid_after: float
    valid_before: Optional[float]


@dataclass(frozen=True)
class BatchSealed:
    time: float
    batch: PhysicalBatch
    is_tail: bool
    padding_slots: int
    window_ids: Tuple[str, ...]


@dataclass(frozen=True)
class AttemptStarted:
    time: float
    window_id: str
    request_id: str
    batch_id: str
    attempt: int
    is_boundary: bool
    deadline: Optional[float]
    prefix_reused: bool
    reused_summary: Optional[PrefixSummary]


@dataclass(frozen=True)
class AttemptSucceeded:
    time: float
    window_id: str
    request_id: str
    batch_id: str
    attempt: int
    duration: float
    prefix_reused: bool
    chunk: ScoreChunk


@dataclass(frozen=True)
class AttemptFailed:
    time: float
    window_id: str
    request_id: str
    batch_id: str
    attempt: int
    reason: str
    will_retry: bool


@dataclass(frozen=True)
class WindowRetried:
    time: float
    window_id: str
    request_id: str
    next_attempt: int
    prefix_reused: bool


@dataclass(frozen=True)
class PrefixCached:
    time: float
    window_id: str
    request_id: str
    summary: PrefixSummary


@dataclass(frozen=True)
class Emitted:
    time: float
    request_id: str
    position: int
    score: float


@dataclass(frozen=True)
class Canceled:
    time: float
    request_id: str
    removed_queued: Tuple[str, ...]
    removed_from_batch: Tuple[str, ...]
    in_flight: Tuple[str, ...]


@dataclass(frozen=True)
class StaleResult:
    """取消（或失败终止）后才到达的旧窗口结果，必须丢弃。"""

    time: float
    request_id: str
    window_id: str
    attempt: int
    reason: str


@dataclass(frozen=True)
class RequestFinished:
    time: float
    request_id: str
    state: RequestState
    emitted: int


@dataclass
class AttemptRecord:
    """单个窗口单次尝试的完整账本。"""

    window_id: str
    request_id: str
    batch_id: str
    attempt: int
    start_time: float
    finish_time: float
    deadline: Optional[float]
    is_boundary: bool
    prefix_reused: bool
    outcome: str          # "success" / "failure" / "timeout"
    reason: Optional[str]


@dataclass
class RunResult:
    """一次引擎运行的全部可观测结果。"""

    emissions: Dict[str, List[Tuple[int, float]]] = field(default_factory=dict)
    states: Dict[str, RequestState] = field(default_factory=dict)
    batches: List[PhysicalBatch] = field(default_factory=list)
    attempts: List[AttemptRecord] = field(default_factory=list)
    trace: List[Any] = field(default_factory=list)
    cache: Dict[Tuple[str, str, int, int], PrefixSummary] = field(default_factory=dict)
    finish_time: float = 0.0

    def events(self, event_type: type) -> List[Any]:
        return [e for e in self.trace if isinstance(e, event_type)]

    def attempts_of(self, window_id: str) -> List[AttemptRecord]:
        return [a for a in self.attempts if a.window_id == window_id]

    def scores_of(self, request_id: str) -> List[float]:
        return [score for _, score in self.emissions.get(request_id, [])]
