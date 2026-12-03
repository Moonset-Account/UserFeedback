"""跨服务循环回收模块（cycle_gc）。

公开 API：

- :class:`~cycle_gc.model.ObjectId` —— 全局对象标识；
- :class:`~cycle_gc.model.Message` / :class:`~cycle_gc.model.MessageState`
  —— 引用传递消息及其在途/已确认状态；
- :class:`~cycle_gc.model.HoldSource` / :class:`~cycle_gc.model.RetentionInfo`
  / :class:`~cycle_gc.model.RetentionChain` —— 保留证据；
- :class:`~cycle_gc.bus.ReferenceBus` —— 引用计数总线；
- :class:`~cycle_gc.collector.CycleCollector` /
  :class:`~cycle_gc.collector.CollectionRound` /
  :class:`~cycle_gc.collector.TrialReport` —— 分步驱动的循环回收；
- :class:`~cycle_gc.model.CollectionResult` /
  :class:`~cycle_gc.model.AbortedComponent` —— 回收结论。
"""

from .bus import BusSnapshot, ReferenceBus
from .collector import (
    CollectionRound,
    CycleCollector,
    RoundPhase,
    TrialReport,
)
from .model import (
    AbortedComponent,
    CollectionResult,
    CycleGCError,
    DuplicateMessageError,
    DuplicateObjectError,
    HoldSource,
    Message,
    MessageState,
    ObjectId,
    RetentionChain,
    RetentionInfo,
    RoundStateError,
    UnknownMessageError,
    UnknownObjectError,
)

__all__ = [
    "AbortedComponent",
    "BusSnapshot",
    "CollectionResult",
    "CollectionRound",
    "CycleCollector",
    "CycleGCError",
    "DuplicateMessageError",
    "DuplicateObjectError",
    "HoldSource",
    "Message",
    "MessageState",
    "ObjectId",
    "ReferenceBus",
    "RetentionChain",
    "RetentionInfo",
    "RoundPhase",
    "RoundStateError",
    "TrialReport",
    "UnknownMessageError",
    "UnknownObjectError",
]
