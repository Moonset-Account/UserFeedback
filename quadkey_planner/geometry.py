"""二维半开整数矩形与四叉单元之间的几何关系。

所有矩形都按半开区间处理：``[x0, x1) x [y0, y1)``，坐标是
``0 <= x,y < 2**B`` 的 B 位整数。矩形并集即查询目标区域。
"""

from __future__ import annotations

from dataclasses import dataclass

from .morton import Cell, cell_at, child_cells

# 单元与矩形并集的三种关系。
DISJOINT = 0
PARTIAL = 1
CONTAINED = 2


@dataclass(frozen=True)
class Rectangle:
    """半开整数矩形 ``[x0, x1) x [y0, y1)``。"""

    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        if not (0 <= self.x0 <= self.x1 and 0 <= self.y0 <= self.y1):
            raise ValueError(f"非法矩形: {self}")

    @property
    def area(self) -> int:
        return (self.x1 - self.x0) * (self.y1 - self.y0)

    def contains_point(self, x: int, y: int) -> bool:
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1


def validate_rectangles(bits: int, rectangles: list[Rectangle]) -> None:
    coord_max = 1 << bits
    for rect in rectangles:
        if rect.x1 > coord_max or rect.y1 > coord_max:
            raise ValueError(f"矩形 {rect} 超出 {bits} 位坐标范围")


def _cell_bounds(bits: int, cell: Cell) -> tuple[int, int, int, int]:
    """单元的二维边界 ``[x0, x1) x [y0, y1)``。"""
    side_shift = bits - cell.level
    side = 1 << side_shift
    # 每个坐标可从前缀直接恢复：前缀奇数位是 x 位、偶数位是 y 位。
    prefix = cell.prefix
    x = 0
    y = 0
    for i in range(cell.level):
        bit_pair = (prefix >> (2 * (cell.level - 1 - i))) & 3
        x = (x << 1) | ((bit_pair >> 1) & 1)
        y = (y << 1) | (bit_pair & 1)
    x0 = x << side_shift
    y0 = y << side_shift
    return x0, y0, x0 + side, y0 + side


def cell_relation(
    bits: int, cell: Cell, rectangles: list[Rectangle]
) -> int:
    """单元相对矩形并集的关系：完全包含 / 部分相交 / 完全不相交。"""
    x0, y0, x1, y1 = _cell_bounds(bits, cell)
    any_partial = False
    for rect in rectangles:
        if rect.x1 <= x0 or rect.x0 >= x1 or rect.y1 <= y0 or rect.y0 >= y1:
            continue
        if (
            rect.x0 <= x0
            and rect.x1 >= x1
            and rect.y0 <= y0
            and rect.y1 >= y1
        ):
            return CONTAINED
        any_partial = True
    return PARTIAL if any_partial else DISJOINT


def count_rectangle_keys(
    bits: int, cell: Cell, rectangles: list[Rectangle]
) -> int:
    """统计单元内（含边界）落在矩形并集中的坐标点数量。

    递归沿四叉树下降：被完全包含的单元直接按面积计入，完全不相交
    的单元剪枝。复杂度只与矩形跨越的四叉边界数有关，与坐标大小无关，
    因此 B 很大但目录稀疏时也不会逐键枚举。
    """
    relation = cell_relation(bits, cell, rectangles)
    if relation == DISJOINT:
        return 0
    if relation == CONTAINED:
        return cell.span
    if cell.level == bits:
        # 叶子是单个坐标点，PARTIAL 即该点落在某个矩形内。
        return 1
    total = 0
    for child in child_cells(bits, cell):
        total += count_rectangle_keys(bits, child, rectangles)
    return total


def decompose_rectangles(
    bits: int, rectangles: list[Rectangle]
) -> tuple[Cell, ...]:
    """把矩形并集分解为互不重叠的最大完整四叉单元（层深尽量浅）。"""
    if not rectangles or all(r.area == 0 for r in rectangles):
        return ()
    result: list[Cell] = []

    def walk(cell: Cell) -> None:
        relation = cell_relation(bits, cell, rectangles)
        if relation == DISJOINT:
            return
        if relation == CONTAINED:
            result.append(cell)
            return
        if cell.level == bits:
            result.append(cell)
            return
        for child in child_cells(bits, cell):
            walk(child)

    walk(cell_at(bits, 0, 0))
    return tuple(result)
