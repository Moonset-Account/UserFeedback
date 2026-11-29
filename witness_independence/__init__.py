"""归档密钥见证独立性校验库。

公开 API 一览：

* 数据模型：:class:`WitnessTicket`、:class:`PlannedTicket`、
  :class:`WitnessPlan`、:class:`RoleBlockage`、:class:`Blocker`、
  :class:`EvidenceEvaluation`
* 关系历史：:class:`RelationshipHistory`、:class:`Interval`
* 求解：:class:`WitnessSolver`
* 核验：:func:`evaluate_evidence`、:func:`pairwise_independence_report`
* 异常：:class:`WitnessIndependenceError` 及其子类
"""

from __future__ import annotations

from .errors import (
    ControlCycleError,
    DuplicateTicketError,
    InvalidRequirementError,
    OverlappingBindingError,
    UnresolvedTicketError,
    WitnessIndependenceError,
)
from .history import RelationshipHistory
from .intervals import Interval
from .models import (
    Blocker,
    EvidenceEvaluation,
    PlannedTicket,
    RoleBlockage,
    WitnessPlan,
    WitnessTicket,
)
from .solver import WitnessSolver
from .verification import evaluate_evidence, pairwise_independence_report

__all__ = [
    "Interval",
    "RelationshipHistory",
    "WitnessSolver",
    "WitnessTicket",
    "PlannedTicket",
    "WitnessPlan",
    "RoleBlockage",
    "Blocker",
    "EvidenceEvaluation",
    "evaluate_evidence",
    "pairwise_independence_report",
    "WitnessIndependenceError",
    "DuplicateTicketError",
    "OverlappingBindingError",
    "ControlCycleError",
    "UnresolvedTicketError",
    "InvalidRequirementError",
]
