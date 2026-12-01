"""问题输入与结果的领域模型。

所有未知时刻都落在整数刻度上；``tick`` 给出刻度间距（正整数），
于是每一个未知量都在形如 ``lo + k*tick`` 的离散集合内取值。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Direction(str, Enum):
    """行读出方向。"""

    TOP_DOWN = "top_down"   # 第 0 行最先读出，行号越大曝光越晚
    BOTTOM_UP = "bottom_up"  # 最后一行最先读出，行号越大曝光越早


class RowState(str, Enum):
    """单帧中某一行的可辨认状态。"""

    LIT = "lit"       # 曝光期间至少一盏灯曾经亮过（半开区间相交）
    DARK = "dark"     # 曝光期间两盏灯都不曾亮过
    OCCLUDED = "occluded"  # 遮挡行，不提供任何约束


class Relation(str, Enum):
    """两灯真实亮起时刻（区间起点）的先后关系。"""

    A_BEFORE_B = "a_before_b"  # 甲严格先于乙：t_a < t_b
    SIMULTANEOUS = "simultaneous"  # 同时：t_a == t_b
    A_AFTER_B = "a_after_b"  # 甲严格晚于乙：t_a > t_b


@dataclass(frozen=True)
class ReadoutMode:
    """一个读出模式候选：方向 + 相邻行曝光起点的步长（刻度数 > 0）。"""

    direction: Direction
    step_ticks: int


def row_offset_ticks(mode: ReadoutMode, row: int, n_rows: int) -> int:
    """返回 ``row`` 行相对帧起点的曝光起点偏移（刻度数）。"""
    if mode.direction is Direction.TOP_DOWN:
        return row * mode.step_ticks
    # bottom_up：最后一行（行号 n_rows-1）偏移为 0，行号越小曝光越晚
    return (n_rows - 1 - row) * mode.step_ticks


@dataclass(frozen=True)
class FrameSpec:
    """单帧描述。

    Attributes:
        start_lo_ticks / start_hi_ticks: 帧起点可行整数范围（含端点）。
        dropped_before: 本帧之前跨过的整帧周期数（掉帧），首帧为 0。
        row_states: 按行号排列的可辨认状态，长度即该片段每帧行数。
    """

    start_lo_ticks: int
    start_hi_ticks: int
    row_states: tuple[RowState, ...]
    dropped_before: int = 0

    def __post_init__(self) -> None:
        if self.start_lo_ticks > self.start_hi_ticks:
            raise ValueError("帧起点范围下界不得大于上界")
        if self.dropped_before < 0:
            raise ValueError("掉帧数不得为负")
        if not self.row_states:
            raise ValueError("每帧至少要有一行")


@dataclass(frozen=True)
class SegmentSpec:
    """一个片段：共用同一读出模式候选集合与固定帧周期。"""

    frames: tuple[FrameSpec, ...]
    mode_candidates: tuple[ReadoutMode, ...]
    frame_period_ticks: int

    def __post_init__(self) -> None:
        if not self.frames:
            raise ValueError("每个片段至少要有一帧")
        if not self.mode_candidates:
            raise ValueError("每个片段至少要有一个读出模式候选")
        if self.frame_period_ticks <= 0:
            raise ValueError("帧周期必须为正")
        n = len(self.frames[0].row_states)
        for fr in self.frames:
            if len(fr.row_states) != n:
                raise ValueError("同一片段内各帧行数必须一致")
        for m in self.mode_candidates:
            if m.step_ticks <= 0:
                raise ValueError("步长必须为正整数")


@dataclass(frozen=True)
class LightSpec:
    """一盏灯：仅持续亮起一次，起点与时长均为整数刻度上的未知量。"""

    start_lo_ticks: Optional[int] = None
    start_hi_ticks: Optional[int] = None
    duration_lo_ticks: int = 1
    duration_hi_ticks: Optional[int] = None  # None 表示由全局视界推出上界

    def __post_init__(self) -> None:
        if self.duration_lo_ticks < 1:
            raise ValueError("灯亮时长至少为 1 个刻度")
        if (
            self.duration_hi_ticks is not None
            and self.duration_hi_ticks < self.duration_lo_ticks
        ):
            raise ValueError("灯亮时长上界不得小于下界")
        if (
            self.start_lo_ticks is not None
            and self.start_hi_ticks is not None
            and self.start_lo_ticks > self.start_hi_ticks
        ):
            raise ValueError("灯起点范围下界不得大于上界")


@dataclass(frozen=True)
class Problem:
    """一次时序核对的完整输入。

    ``mode_switch_allowed_after`` 给出允许切换读出模式的片间空档：
    元素为片段下标 ``i``，表示允许在片段 ``i`` 与 ``i+1`` 之间切换。
    全程最多切换一次；未被标记的空档两侧模式必须相同。
    """

    segments: tuple[SegmentSpec, ...]
    exposure_ticks: int
    light_a: LightSpec
    light_b: LightSpec
    mode_switch_allowed_after: frozenset[int] = field(default_factory=frozenset)
    horizon_lo_ticks: Optional[int] = None
    horizon_hi_ticks: Optional[int] = None
    tick: int = 1

    def __post_init__(self) -> None:
        if not self.segments:
            raise ValueError("至少要有一个片段")
        if self.exposure_ticks <= 0:
            raise ValueError("固定曝光长度必须为正")
        if self.tick <= 0:
            raise ValueError("刻度间距 tick 必须为正整数")
        for i in self.mode_switch_allowed_after:
            if not 0 <= i < len(self.segments) - 1:
                raise ValueError(f"非法的片间空档标记: {i}")
        n_rows = len(self.segments[0].frames[0].row_states)
        for seg in self.segments:
            if len(seg.frames[0].row_states) != n_rows:
                raise ValueError("整个片段序列的行数必须一致")
        if (
            self.horizon_lo_ticks is not None
            and self.horizon_hi_ticks is not None
            and self.horizon_lo_ticks > self.horizon_hi_ticks
        ):
            raise ValueError("全局视界下界不得大于上界")
