"""规划输出：中心接收时间表与终端本地发射时间表的数据结构。

所有区间均采用半开区间 [start, end)，单位为整数时隙，即窗口占用
start, start+1, ..., end-1 共 end-start 个时隙。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FrameWindow:
    """一帧在某个时间坐标系上的占用窗口。"""

    frame_id: str
    start: int
    end: int

    @property
    def slots(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class Burst:
    """一次开光形成的突发（前导 + 同一终端同一档位的连续若干帧）。

    中心接收坐标（center_*）以信号抵达中心的时刻计；
    终端本地坐标（local_*）以终端自身发射时刻计；
    grant_send_time 是中心在本地坐标系下发授权命令的时刻。
    """

    burst_index: int
    terminal_id: str
    gear_id: str
    center_start: int
    center_end: int
    preamble_slots: int
    local_start: int
    local_end: int
    grant_send_time: int
    frames: tuple[FrameWindow, ...]

    @property
    def center_tail(self) -> int:
        """中心接收侧突发末尾占用时刻（半开区间右端点）。"""
        return self.center_end

    @property
    def local_tail(self) -> int:
        return self.local_end


@dataclass(frozen=True)
class Schedule:
    """完整规划结果。

    center_timetable 按中心抵达时刻排序的突发序列；
    terminal_timetables 按终端 id 给出各终端本地发射突发序列；
    frame_center_windows / frame_local_windows 以帧 id 为键的单帧窗口。
    """

    center_timetable: tuple[Burst, ...]
    terminal_timetables: dict[str, tuple[Burst, ...]]
    frame_center_windows: dict[str, FrameWindow]
    frame_local_windows: dict[str, FrameWindow]
    selected_frame_ids: tuple[str, ...]
    on_time_bytes: int
    tail_time: int

    def frame_ids_in_center_order(self) -> tuple[str, ...]:
        ordered: list[str] = []
        for burst in self.center_timetable:
            for window in burst.frames:
                ordered.append(window.frame_id)
        return tuple(ordered)
