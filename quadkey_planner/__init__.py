"""矩形并集查询的四叉前缀扫描规划器。"""

from .catalog import Catalog, Segment, build_catalog, merge_intervals
from .geometry import Rectangle, decompose_rectangles
from .morton import Cell, cell_at, child_cells, decode, encode
from .planner import (
    Plan,
    PlannedPrefix,
    naive_segment_cost_estimate,
    plan_rectangle_union,
)

__all__ = [
    "Catalog",
    "Cell",
    "Plan",
    "PlannedPrefix",
    "Rectangle",
    "Segment",
    "build_catalog",
    "cell_at",
    "child_cells",
    "decode",
    "decompose_rectangles",
    "encode",
    "merge_intervals",
    "naive_segment_cost_estimate",
    "plan_rectangle_union",
]
