"""销毁证明核对模块（destruction_audit）。

公开 API：
- 数据模型：Copy, Block, SliceEntry, ObjectVersion, Replication, Receipt,
  Provenance, PendingGap, InFlightReplication, ObjectProofResult
- 枚举：DispositionType, ProofStatus, GapReason
- 核对器：DestructionProofReconciler, reconcile
- 区间工具：merge, subtract, intersect, intersect_all, normalize
"""

from .intervals import intersect, intersect_all, merge, normalize, subtract
from .model import (
    Block,
    Copy,
    DispositionType,
    GapReason,
    InFlightReplication,
    ObjectProofResult,
    ObjectVersion,
    PendingGap,
    ProofStatus,
    Provenance,
    Receipt,
    Replication,
    SliceEntry,
)
from .reconciler import DestructionProofReconciler, reconcile

__all__ = [
    "Block",
    "Copy",
    "DispositionType",
    "GapReason",
    "InFlightReplication",
    "ObjectProofResult",
    "ObjectVersion",
    "PendingGap",
    "ProofStatus",
    "Provenance",
    "Receipt",
    "Replication",
    "SliceEntry",
    "DestructionProofReconciler",
    "reconcile",
    "intersect",
    "intersect_all",
    "merge",
    "normalize",
    "subtract",
]
