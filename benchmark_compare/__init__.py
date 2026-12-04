"""基准比较库：带共享整数基线/轮次偏移与误差区间的版本差推断。

公开 API 见 ``benchmark_compare.model``。
"""

from .model import (
    AnalysisResult,
    BenchmarkModel,
    Candidate,
    InfeasibleObservationsError,
    Observation,
    PlanningEvaluation,
    PlanningResult,
    Witness,
    analyze,
    plan_next,
)

__all__ = [
    "AnalysisResult",
    "BenchmarkModel",
    "Candidate",
    "InfeasibleObservationsError",
    "Observation",
    "PlanningEvaluation",
    "PlanningResult",
    "Witness",
    "analyze",
    "plan_next",
]
