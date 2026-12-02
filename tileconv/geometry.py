"""半开全局坐标矩形与零填充的几何工具。

所有矩形统一使用半开区间 ``[top, bottom) × [left, right)`` 的全局坐标，
即 ``bottom``/``right`` 是排他边界。卷积链第 ``l`` 层的输出（同时也是
第 ``l+1`` 层的输入）激活所在网格的全局坐标为
``row in [0, H_l)``、``col in [0, W_l)``；零填充只影响坐标推回时落在
该网格之外的位置——这些位置按零提供，不需要任何临时格。
"""

from __future__ import annotations

from dataclasses import dataclass

#: 空矩形的规范表示（面积为 0，坐标全部退化为 0）。
EMPTY: "Rect" = None  # type: ignore[assignment]  # 在类定义后替换


@dataclass(frozen=True, slots=True)
class Rect:
    """半开全局坐标矩形 ``[top, bottom) × [left, right)``。"""

    top: int
    left: int
    bottom: int
    right: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def area(self) -> int:
        """稠密矩形占用的格数；空矩形恒为 0。"""
        if self.is_empty:
            return 0
        return self.width * self.height

    @property
    def is_empty(self) -> bool:
        return self.bottom <= self.top or self.right <= self.left

    def __bool__(self) -> bool:
        return not self.is_empty


EMPTY = Rect(0, 0, 0, 0)


def intersect(a: Rect, b: Rect) -> Rect:
    """两个矩形的交集；无交时返回规范空矩形 :data:`EMPTY`。"""
    top = max(a.top, b.top)
    left = max(a.left, b.left)
    bottom = max(top, min(a.bottom, b.bottom))
    right = max(left, min(a.right, b.right))
    if bottom <= top or right <= left:
        return EMPTY
    return Rect(top, left, bottom, right)


def clip_rect(rect: Rect, height: int, width: int) -> Rect:
    """把矩形裁剪到激活网格 ``[0, height) × [0, width)`` 之内。

    裁剪掉的部分表示落在边界外的位置：执行时按需提供零，不占用临时格。
    """
    return intersect(rect, Rect(0, 0, height, width))


def union_bounds(rects: list[Rect]) -> Rect:
    """若干矩形的最小外接矩形（仅用于报告，不代表覆盖了内部空洞）。"""
    live = [r for r in rects if not r.is_empty]
    if not live:
        return EMPTY
    return Rect(
        top=min(r.top for r in live),
        left=min(r.left for r in live),
        bottom=max(r.bottom for r in live),
        right=max(r.right for r in live),
    )
