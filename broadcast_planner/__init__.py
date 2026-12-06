"""broadcast_planner —— 保密广播封装规划库。

公开 API::

    from broadcast_planner import (
        BroadcastProblem, VersionSpec, TerminalSpec,
        Packet, Plan, Diagnosis, PlanningResult,
        plan_broadcast, solve, diagnose,
        ProblemValidationError, InfeasiblePlanError, PlannerError,
        MAX_TERMINALS,
    )

典型用法::

    problem = BroadcastProblem(
        terminals=[TerminalSpec(1, ["v1"]), TerminalSpec(2, ["v1"])],
        versions={"v1": VersionSpec("v1", header_len=16, slot_cost=32,
                                    tiers=[128, 256], max_slots=8)},
        conflict_pairs=[],
        max_packets=2,
    )
    plan = plan_broadcast(problem)
    print(plan.total_bytes, plan.packet_count, [p.members for p in plan.packets])

不可安排时用 :func:`solve` 取 :class:`PlanningResult`，或捕获
:class:`InfeasiblePlanError` 读取 ``exc.diagnosis``。
"""

from .model import (
    MAX_TERMINALS,
    BroadcastProblem,
    Diagnosis,
    InfeasiblePlanError,
    Packet,
    Plan,
    PlanningResult,
    PlannerError,
    ProblemValidationError,
    TerminalSpec,
    VersionSpec,
)
from .planner import diagnose, plan_broadcast, prepare, solve

__all__ = [
    "MAX_TERMINALS",
    "BroadcastProblem",
    "Diagnosis",
    "InfeasiblePlanError",
    "Packet",
    "Plan",
    "PlanningResult",
    "PlannerError",
    "ProblemValidationError",
    "TerminalSpec",
    "VersionSpec",
    "plan_broadcast",
    "solve",
    "diagnose",
    "prepare",
]

__version__ = "1.0.0"
