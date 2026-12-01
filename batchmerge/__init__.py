"""组批、重试与归并模块（batchmerge）。

纯标准库实现，使用离散事件模拟混装多客户端、多模型版本的重叠窗口推理：

* :class:`VersionSpec` / :class:`Request` 描述版本有效边界与请求；
* :func:`plan_windows` 切分重叠窗口；
* :class:`Batcher` / :class:`PhysicalBatch` 管理物理批次与尾部填充；
* :class:`Merger` 按声明依赖与聚合规则把窗口分数按序拼回请求位置；
* :class:`SimulationEngine` 驱动组批、重试、前缀摘要重用、超时与取消。
"""

from .batcher import BatchPaddingError, Batcher, PhysicalBatch
from .engine import (
    AttemptOutcome,
    SimulationEngine,
    UnknownVersionError,
    default_attempt_plan,
    default_score_fn,
)
from .events import (
    AttemptFailed,
    AttemptRecord,
    AttemptStarted,
    AttemptSucceeded,
    BatchSealed,
    Canceled,
    Deployed,
    Emitted,
    PrefixCached,
    RequestFinished,
    RunResult,
    StaleResult,
    Submitted,
    WindowRetried,
)
from .merger import Aggregator, Merger
from .specs import (
    OverlapRule,
    PrefixSummary,
    Request,
    RequestState,
    ScoreChunk,
    VersionSpec,
    Window,
    make_fingerprint,
)
from .windowing import plan_windows

__all__ = [
    "Aggregator",
    "AttemptFailed",
    "AttemptOutcome",
    "AttemptRecord",
    "AttemptStarted",
    "AttemptSucceeded",
    "BatchPaddingError",
    "BatchSealed",
    "Batcher",
    "Canceled",
    "Deployed",
    "Emitted",
    "Merger",
    "OverlapRule",
    "PhysicalBatch",
    "PrefixCached",
    "PrefixSummary",
    "Request",
    "RequestFinished",
    "RequestState",
    "RunResult",
    "ScoreChunk",
    "SimulationEngine",
    "StaleResult",
    "Submitted",
    "UnknownVersionError",
    "VersionSpec",
    "Window",
    "WindowRetried",
    "default_attempt_plan",
    "default_score_fn",
    "make_fingerprint",
    "plan_windows",
]
