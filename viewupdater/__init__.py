"""viewupdater —— 只读等值连接视图（包语义）的删除预演模块。

公开 API 见 :mod:`viewupdater.model`、:mod:`viewupdater.engine` 与
:mod:`viewupdater.report`。
"""

from .model import (
    BaseTable,
    ClosestAttempt,
    DeletePlan,
    DeleteRequest,
    DeletableRow,
    DeletionItem,
    Infeasibility,
    InfeasibilityEvidence,
    JoinCondition,
    MultiplicityRow,
    ProjectionColumn,
    Witness,
    STATUS_DEFICIT,
    STATUS_MISSING,
    STATUS_OK,
    STATUS_OVER_REDUCED,
    STATUS_REQUESTED,
    STATUS_SIDE_EFFECT,
)
from .engine import (
    REASON_EXACTNESS_CONFLICT,
    REASON_FORCED_SIDE_EFFECT,
    REASON_MISSING_REQUESTED_VALUE,
    REASON_REQUEST_EXCEEDS_AVAILABLE,
    REASON_UNCOVERABLE_WITNESS,
    build_witnesses,
    plan_view_deletion,
    recompute_view,
)
from .report import render_infeasibility, render_plan

__all__ = [
    "BaseTable",
    "JoinCondition",
    "ProjectionColumn",
    "DeletableRow",
    "DeleteRequest",
    "Witness",
    "DeletionItem",
    "MultiplicityRow",
    "ClosestAttempt",
    "InfeasibilityEvidence",
    "Infeasibility",
    "DeletePlan",
    "build_witnesses",
    "recompute_view",
    "plan_view_deletion",
    "render_plan",
    "render_infeasibility",
    "STATUS_OK",
    "STATUS_REQUESTED",
    "STATUS_OVER_REDUCED",
    "STATUS_DEFICIT",
    "STATUS_SIDE_EFFECT",
    "STATUS_MISSING",
    "REASON_UNCOVERABLE_WITNESS",
    "REASON_FORCED_SIDE_EFFECT",
    "REASON_REQUEST_EXCEEDS_AVAILABLE",
    "REASON_MISSING_REQUESTED_VALUE",
    "REASON_EXACTNESS_CONFLICT",
]
