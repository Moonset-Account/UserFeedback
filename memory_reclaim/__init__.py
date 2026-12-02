"""memory_reclaim: 内存紧张时的容器组回收方案选择器。

题面规则摘要
------------
* 容器组构成一棵树；只有叶子容器上驻留进程，进程持有若干物理页映射。
* 一部分节点是“可中止节点”，带有业务损失；终止一个节点会连带终止其全部子孙。
* 父节点可声明 ``min_active_leaves``：回收后其子树内活跃叶数不得低于该值。
* 已锁页（任何进程的锁定映射）在本次回收中始终驻留，不会被释放。
* 一个物理页只有在其“全部持有者”都被终止时才算释放；多个进程映射同一页只计一次。
* 可中止节点至多 18 个，枚举全部子集，选出满足释放目标且损失最小的一组；
  损失相同时优先保留更多活跃叶，仍并列时按节点号字典序定序。
* 映射带有并发产生的世代号；执行确认前若已有共享页转给别的组（出现树外持有者
  或世代推进导致快照过期），必须用最新状态重算后才能确认。
"""

from .errors import (
    ConfirmedGenerationError,
    InfeasibleTargetError,
    InvalidTreeError,
    ReclaimError,
)
from .model import Node, PageMapping, Process
from .planner import ConfirmOutcome, ConfirmResult, PlanResult, ReclaimPlanner

__all__ = [
    "Node",
    "Process",
    "PageMapping",
    "ReclaimPlanner",
    "PlanResult",
    "ConfirmResult",
    "ConfirmOutcome",
    "ReclaimError",
    "InvalidTreeError",
    "InfeasibleTargetError",
    "ConfirmedGenerationError",
]
