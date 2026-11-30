"""离线隔离变更验收器（offline isolation change acceptance verifier）。

公开 API 见 :mod:`isolation_acceptance.engine` 与 :mod:`isolation_acceptance.model`。
本包仅使用 Python 标准库，不进行任何网络访问。
"""

from .engine import AcceptanceResult, verify_plan, verify_scenario
from .errors import PlanError
from .model import Batch, Constraint, Plan, Step, parse_plan

__all__ = [
    "AcceptanceResult",
    "Batch",
    "Constraint",
    "Plan",
    "PlanError",
    "Step",
    "parse_plan",
    "verify_plan",
    "verify_scenario",
]
