"""半开时间区间 ``[start, end)`` 工具。

本库的所有"按时间生效"关系（人员-设备绑定、设备-恢复管理员绑定、分层
控制关系、临时接管）都统一表示为半开区间：

* ``start=None`` 表示负无穷（关系一开始就生效）；
* ``end=None`` 表示正无穷（关系之后一直生效）；
* 时刻 ``at`` 命中区间当且仅当 ``start <= at < end``。

同一种绑定在重叠的时间区间内指向不同目标属于建模错误，
由 :class:`~witness_independence.history.RelationshipHistory` 在录入时拒绝。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class Interval:
    """半开区间 ``[start, end)``，端点为 ``None`` 表示无界。"""

    start: Any = None
    end: Any = None

    def __post_init__(self) -> None:
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError(
                f"非法区间 {self!r}：要求 start < end（半开区间）"
            )

    def contains(self, at: Any) -> bool:
        """时刻 ``at`` 是否落在本区间内（右端点排除）。"""
        if self.start is not None and at < self.start:
            return False
        if self.end is not None and at >= self.end:
            return False
        return True

    @staticmethod
    def overlaps(a: "Interval", b: "Interval") -> bool:
        """两个半开区间是否在时间轴上有非空交集。"""
        # 不重叠当且仅当一个在另一个之前（端点相等不算重叠，因为右端排除）。
        if a.end is not None and b.start is not None and a.end <= b.start:
            return False
        if b.end is not None and a.start is not None and b.end <= a.start:
            return False
        return True
