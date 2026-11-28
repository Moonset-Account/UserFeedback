"""冷归档装箱规划器：在完整块/差分块编码之间求最小字节的合法闭包。"""

from .model import (
    Encoding,
    InfeasiblePlanError,
    PackingPlan,
    PlanRequest,
    Snapshot,
)
from .planner import plan_packing
from .bruteforce import brute_force_plan
from .restore import restore_snapshot, verify_plan

__all__ = [
    "Encoding",
    "Snapshot",
    "PlanRequest",
    "PackingPlan",
    "InfeasiblePlanError",
    "plan_packing",
    "brute_force_plan",
    "restore_snapshot",
    "verify_plan",
]
