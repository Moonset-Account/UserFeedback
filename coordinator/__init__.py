"""分片梯度更新协调器。

公共 API：
    - coordinator.geometry:
        to_rational, RationalVector
        projection_distance
        project_halfspaces
        is_feasible
    - coordinator.coordinator:
        ProgressConstraint, Shard, StepResult, UpdateCoordinator, solve_step
"""

from .geometry import (
    RationalVector,
    dot,
    is_feasible,
    project_halfspaces,
    projection_distance,
    squared_projection_distance,
    to_rational,
)
from .coordinator import (
    ProgressConstraint,
    Shard,
    StepResult,
    UpdateCoordinator,
    solve_step,
)

__all__ = [
    "RationalVector",
    "dot",
    "is_feasible",
    "project_halfspaces",
    "projection_distance",
    "squared_projection_distance",
    "to_rational",
    "ProgressConstraint",
    "Shard",
    "StepResult",
    "UpdateCoordinator",
    "solve_step",
]
