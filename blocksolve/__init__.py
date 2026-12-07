"""blocksolve — exact rational block upper-triangular solver with a
finite-slot recomputation planner.

Public API
----------
``BlockSystem``
    Integer block upper-triangular system (block matrices + RHS columns).
``Component`` / ``Solution``
    Requested scalar component and exact result container.
``SolverExecutor``
    Facade: plan a slot-aware schedule and execute it with exact rationals.
``plan_recomputation``
    Exact minimum-block-solve planner for small instances (Dijkstra search).
``greedy_plan``
    Deterministic demand-driven heuristic for larger instances.
``execute_plan``
    Run a plan and obtain per-step values / outputs / trace.
``RecomputePlan`` / ``StepTrace`` / ``PlanAction``
    Plan and trace data structures.
"""

from .errors import (
    BlockSolveError,
    ComponentRequestError,
    InvalidSystemError,
    PlanExecutionError,
    PlanSearchLimitError,
    SingularDiagonalError,
    SlotCapacityError,
)
from .executor import ExecutionResult, SolverExecutor, StepExecution, execute_plan
from .planner import (
    PlanAction,
    RecomputePlan,
    StepTrace,
    greedy_plan,
    plan_recomputation,
)
from .rational import Fraction, determinant_exact, solve_linear
from .system import BlockSystem, Component, Solution

__all__ = [
    "BlockSystem",
    "Component",
    "Solution",
    "SolverExecutor",
    "ExecutionResult",
    "StepExecution",
    "RecomputePlan",
    "StepTrace",
    "PlanAction",
    "plan_recomputation",
    "greedy_plan",
    "execute_plan",
    "solve_linear",
    "determinant_exact",
    "Fraction",
    "BlockSolveError",
    "InvalidSystemError",
    "SingularDiagonalError",
    "ComponentRequestError",
    "SlotCapacityError",
    "PlanSearchLimitError",
    "PlanExecutionError",
]

__version__ = "1.0.0"
