"""领域模型：跳链路规格、帧规格、回放记录结构。

时间一律使用整数时间单位（含义由调用方约定，例如微秒），
所有门区间采用半开区间 ``[start, end)``：
门在 ``start`` 时刻已开放、在 ``end`` 时刻已关闭；
一帧只要满足 ``start + transmit_time <= end`` 即视为能在窗口内发完。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Sequence


@dataclass(frozen=True)
class HopSpec:
    """一条跳链路（发送门所在链路）的静态规格。

    ``open_intervals`` 以优先级为键，值为周期内偏移量区间列表，
    每个区间为 ``(offset_start, offset_end)``，满足
    ``0 <= offset_start < offset_end <= period``，
    ``offset_end == period`` 表示开放到周期末尾（可与下一周期
    起点处的开放段拼接）。
    """

    hop_id: str
    period: int
    phase: int
    open_intervals: Mapping[int, Sequence[tuple[int, int]]]
    transmit_time: int
    propagation_delay: int = 0


@dataclass(frozen=True)
class FrameSpec:
    """一帧遥测数据的静态规格。

    ``priority`` 为整数，数值越大优先级越高（严格优先级仲裁）。
    ``route`` 为跳 ID 序列；为 None 时按跳规格给出的顺序经过全部跳。
    ``deadline`` 为可选的最终送达期限（含传播延迟后的时刻）。
    """

    frame_id: str
    priority: int
    arrival: int
    route: Optional[Sequence[str]] = None
    deadline: Optional[int] = None


class BlockReason(str, Enum):
    """帧在队中却无法开传的原因。"""

    LINK_BUSY = "link_busy"
    # 同一优先级 FIFO 队列中前方还有帧
    QUEUE_AHEAD = "queue_ahead"
    # 该优先级门当前关闭，gate_window 为 [当前时刻, 下次开放时刻)
    GATE_CLOSED = "gate_closed"
    # 门开着，但当前连续窗口剩余长度放不下整帧
    WINDOW_TOO_SHORT = "window_too_short"
    # 本帧可以发，但链接被更高优先级帧赢得
    PRIORITY_WAIT = "priority_wait"


@dataclass(frozen=True)
class BlockingObservation:
    """仲裁时刻对一帧阻塞状态的一次观测（回放证据）。"""

    time: int
    hop_id: str
    frame_id: str
    reason: BlockReason
    blocking_frame_id: Optional[str]
    # 相关门区间：GATE_CLOSED 时为闭合段 [now, next_open)，
    # WINDOW_TOO_SHORT 时为当前开放窗口；无界或不适用时为 None。
    # 元组元素为 None 分别表示负无穷 / 正无穷。
    gate_window: Optional[tuple[Optional[int], Optional[int]]]
    detail: str


@dataclass(frozen=True)
class HopLeg:
    """一帧在某一跳上的实际经历。"""

    hop_id: str
    arrival_time: int
    start_time: Optional[int]
    end_time: Optional[int]
    # end_time + propagation_delay，即到达下一跳或目的地的时刻
    departure_time: Optional[int]


@dataclass(frozen=True)
class FrameTrace:
    """一帧整条路径的回放轨迹。"""

    frame_id: str
    legs: Sequence[HopLeg]
    delivered_at: Optional[int]
    status: str  # "delivered" | "undelivered"


@dataclass(frozen=True)
class EventRecord:
    """时间轴上的语义事件，供逐条回放。"""

    seq: int
    time: int
    kind: str  # arrival | transmission_start | transmission_end | delivery | gate_retry
    frame_id: Optional[str]
    hop_id: Optional[str]
    detail: str
