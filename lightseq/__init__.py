"""时序核对库：滚动快门取证影像中两指示灯亮灯先后关系的可行性核对。

公开 API
--------
数据模型（``lightseq.model``）：
    Direction, RowState, Relation, ReadoutMode,
    FrameSpec, SegmentSpec, LightSpec, Problem, row_offset_ticks

求解与结果（``lightseq.solver`` / ``lightseq.trajectory``）：
    solve, SolveResult, Trajectory, FrameTrace, RowTrace,
    Contradiction, verify_trajectory
"""

from __future__ import annotations

from .model import (
    Direction,
    FrameSpec,
    LightSpec,
    Problem,
    ReadoutMode,
    Relation,
    RowState,
    SegmentSpec,
    row_offset_ticks,
)
from .solver import solve
from .trajectory import (
    Contradiction,
    FrameTrace,
    RowTrace,
    SolveResult,
    Trajectory,
    verify_trajectory,
)

__all__ = [
    "Direction",
    "RowState",
    "Relation",
    "ReadoutMode",
    "FrameSpec",
    "SegmentSpec",
    "LightSpec",
    "Problem",
    "row_offset_ticks",
    "solve",
    "SolveResult",
    "Trajectory",
    "FrameTrace",
    "RowTrace",
    "Contradiction",
    "verify_trajectory",
]
