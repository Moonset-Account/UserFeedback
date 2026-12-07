"""median_gate —— 数据室中位数答复准入库。

公开 API 速览::

    from median_gate import DataRoom, evaluate, MedianQuery, Status

    decision = evaluate(
        domain=[0, 1, 2],
        persons=["a", "b", "c", "d"],
        groups={"bc": ("b", "c"), "cd": ("c", "d"),
                "abcd": ("a", "b", "c", "d"), "ab": ("a", "b")},
        history=[("bc", 0), ("cd", 0), ("abcd", 1)],
        candidate=("ab", 2),
        protected=["a"],
    )
    decision.status          # Status.REJECTED_PRIVACY
    decision.locked_protected  # ("a",)

有状态用法见 :class:`median_gate.gate.DataRoom`；完整说明见仓库 README。
"""

from __future__ import annotations

from .gate import (
    AdmissionGate,
    DataRoom,
    Decision,
    LockInfo,
    Status,
    admit,
    evaluate,
    possible_sets,
)
from .model import (
    Domain,
    MedianGateError,
    MedianQuery,
    lower_median_index,
)
from .solver import CardConstraint, find_assignments, median_constraints, possible_ranks

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "Status",
    "LockInfo",
    "Decision",
    "DataRoom",
    "AdmissionGate",
    "evaluate",
    "admit",
    "possible_sets",
    "Domain",
    "MedianQuery",
    "MedianGateError",
    "lower_median_index",
    "CardConstraint",
    "median_constraints",
    "find_assignments",
    "possible_ranks",
]
