"""方位发布器（direction publisher）。

公开入口见 :mod:`publisher` 包导出。全部计算只使用 Python 标准库，
方位判定基于格心连线的整数坐标与预定义整数边界射线，不使用浮点角度。
"""

from __future__ import annotations

from .geometry import (
    CENTER_SECTOR,
    DEFAULT_CLOCKWISE_RAYS,
    RAY_NAMES_CLOCKWISE,
    GeometryError,
    SectorGrid,
    base_sector_index,
    bearing_vector,
    cross,
    sector_index_between,
    width_steps_from_degrees,
)
from .model import (
    Broadcast,
    BroadcastEntry,
    Floor,
    InvalidProblem,
    Landmark,
    Problem,
    PublisherError,
)
from .solver import Action, Plan, Solution, enumerate_plans, publish
from .serialization import load_problem, problem_from_dict, problem_to_dict, solution_to_dict
from .demo import build_canonical_problem, build_demo_problem

__all__ = [
    # geometry
    "CENTER_SECTOR",
    "DEFAULT_CLOCKWISE_RAYS",
    "RAY_NAMES_CLOCKWISE",
    "GeometryError",
    "SectorGrid",
    "base_sector_index",
    "bearing_vector",
    "cross",
    "sector_index_between",
    "width_steps_from_degrees",
    # model
    "Broadcast",
    "BroadcastEntry",
    "Floor",
    "InvalidProblem",
    "Landmark",
    "Problem",
    "PublisherError",
    # solver
    "Action",
    "Plan",
    "Solution",
    "enumerate_plans",
    "publish",
    # serialization
    "load_problem",
    "problem_from_dict",
    "problem_to_dict",
    "solution_to_dict",
    # synthetic demo data
    "build_canonical_problem",
    "build_demo_problem",
]

__version__ = "1.0.0"
