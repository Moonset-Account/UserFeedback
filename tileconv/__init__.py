"""二维整数卷积链的分块执行器（tileconv）。

公开模块：

* :mod:`tileconv.geometry` —— 半开全局坐标矩形 ``Rect`` 与零填充处理；
* :mod:`tileconv.layers` —— 单层二维整数卷积参数 :class:`~tileconv.layers.Conv2DSpec`；
* :mod:`tileconv.planner` —— 在临时格数预算内挑选水平条带；
* :mod:`tileconv.executor` —— 精确坐标推回、整图执行与分块执行；
* :mod:`tileconv.errors` —— 异常类型。
"""

from tileconv.errors import PlanningError, SpecError
from tileconv.executor import (
    TileRunResult,
    describe_read_ranges,
    diff_outputs,
    run_full,
    run_tiled,
)
from tileconv.geometry import Rect, clip_rect, intersect
from tileconv.layers import Conv2DSpec
from tileconv.planner import Plan, PlannedStrip, plan_strips
from tileconv.chain import ChainSpec, analyze_chain

__all__ = [
    "Rect",
    "Conv2DSpec",
    "ChainSpec",
    "Plan",
    "PlannedStrip",
    "TileRunResult",
    "PlanningError",
    "SpecError",
    "analyze_chain",
    "plan_strips",
    "run_full",
    "run_tiled",
    "clip_rect",
    "intersect",
]
