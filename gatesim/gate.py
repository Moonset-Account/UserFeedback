"""周期性发送门的开放窗口计算。

门控集合以 ``phase`` 为周期起点：绝对时刻 ``t`` 的周期内偏移为
``r = (t - phase) mod period``。周期首尾相接处的两个开放段
（一段结束于 ``period``、另一段开始于 ``0``）视为同一个连续窗口。
"""

from __future__ import annotations

from typing import Optional, Sequence


class GateSchedule:
    """单个跳链路上单个优先级的周期门控表。"""

    def __init__(
        self,
        period: int,
        phase: int,
        intervals: Sequence[tuple[int, int]],
    ) -> None:
        if not isinstance(period, int) or period <= 0:
            raise ValueError("period 必须为正整数")
        if not isinstance(phase, int):
            raise ValueError("phase 必须为整数")
        self.period = period
        self.phase = phase

        merged: list[tuple[int, int]] = []
        for start, end in sorted(intervals):
            if not (
                isinstance(start, int)
                and isinstance(end, int)
                and 0 <= start < end <= period
            ):
                raise ValueError(
                    f"非法门区间 ({start}, {end})，要求 0 <= start < end <= period"
                )
            if merged and start <= merged[-1][1]:
                # 重叠或首尾相接，合并为一个连续段
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        self._intervals = merged

        # 整周期常开：窗口无界
        self._always_open = merged == [(0, period)]
        # 跨周期拼接：首段从 0 开始且末段到 period 结束
        self._wrap = (
            not self._always_open
            and bool(merged)
            and merged[0][0] == 0
            and merged[-1][1] == period
        )

    @property
    def always_open(self) -> bool:
        return self._always_open

    def _cycle_parts(self, t: int) -> tuple[int, int]:
        """返回 t 所在周期的绝对起点 base 与周期内偏移 r。"""
        index = (t - self.phase) // self.period
        base = self.phase + index * self.period
        return base, t - base

    def is_open(self, t: int) -> bool:
        if self._always_open:
            return True
        if not self._intervals:
            return False
        _, offset = self._cycle_parts(t)
        return any(a <= offset < b for a, b in self._intervals)

    def window_containing(
        self, t: int
    ) -> Optional[tuple[Optional[int], Optional[int]]]:
        """返回包含 t 的连续开放窗口 (start, end)。

        门关闭时返回 None；整周期常开时返回 (None, None)，
        None 端分别表示负无穷 / 正无穷。
        """
        if self._always_open:
            return (None, None)
        if not self._intervals:
            return None
        base, offset = self._cycle_parts(t)
        found = next(
            ((a, b) for a, b in self._intervals if a <= offset < b),
            None,
        )
        if found is None:
            return None
        start_off, end_off = found
        start: Optional[int] = base + start_off
        end: Optional[int] = base + end_off
        if self._wrap:
            # 本段从周期起点开始：向前拼接上一周期的尾部开放段
            if start_off == 0:
                start = base - self.period + self._intervals[-1][0]
            # 本段到周期终点结束：向后拼接下一周期的头部开放段
            if end_off == self.period:
                end = base + self.period + self._intervals[0][1]
        return (start, end)

    def next_open(self, t: int) -> Optional[int]:
        """返回 >= t 的最近开放时刻；门永不开放时返回 None。"""
        if self._always_open:
            return t
        if not self._intervals:
            return None
        base, offset = self._cycle_parts(t)
        for start, end in self._intervals:
            if start <= offset < end:
                return t  # 已经在开放中
            if start > offset:
                return base + start
        # 本周期内后面再无开放段，进入下一周期的首段
        return base + self.period + self._intervals[0][0]
