"""单笔点列对齐（带端点约束的单调瓶颈对齐）。

规则（题面）：

* 两条点列的首末点分别对应；
* 沿任一条点列都不能倒退或跳过点，允许在同一笔内重复对应相邻样点
  （即格路只走右、下、对角三种步）；
* 按各点对最大平方距离选最小可能值（瓶颈 / minimax），平局再按
  平方距离和择优。

实现上用字典序动态规划：每个格点状态记
``(瓶颈平方距离, 平方距离和)``，逐元素取字典序最小，正好等价于
"先最小化最大值，再最小化总和"。同时记录前驱以便回溯点对。
"""

from __future__ import annotations

from dataclasses import dataclass

from .geometry import Point, squared_distance


@dataclass(frozen=True)
class AlignmentResult:
    """单笔对齐结果。

    * ``bottleneck``: 最优（最小的）点对最大平方距离；
    * ``sum_sq``: 在取得该瓶颈的前提下最小的平方距离和；
    * ``pairs``: 点对索引 ``(模板点下标, 样点下标)``，按对齐顺序排列，
      首对一定是 ``(0, 0)``、末对一定是 ``(m-1, n-1)``。
    """

    bottleneck: float
    sum_sq: float
    pairs: tuple[tuple[int, int], ...]


def _align_matrix(
    cost: list[list[float]],
) -> tuple[float, float, tuple[tuple[int, int], ...]]:
    """对给定的平方距离矩阵做字典序 (瓶颈, 和) 动态规划。"""
    m = len(cost)
    n = len(cost[0])

    # 状态：(bottleneck, sum_sq)；前驱：(i, j) 或 None。
    states: dict[tuple[int, int], tuple[float, float]] = {}
    prev: dict[tuple[int, int], tuple[int, int] | None] = {}

    # 前驱入栈顺序固定为 对角 -> 上 -> 左；字典序相等时取先入栈者，
    # 即优先对角步（每次都消耗两个点列的点），结果确定可复现。
    for i in range(m):
        for j in range(n):
            c = cost[i][j]
            candidates: list[tuple[tuple[int, int], tuple[float, float]]] = []
            if i > 0 and j > 0:
                bi, bs = states[(i - 1, j - 1)]
                candidates.append(((i - 1, j - 1),
                                   (max(bi, c), bs + c)))
            if i > 0:
                bi, bs = states[(i - 1, j)]
                candidates.append(((i - 1, j),
                                   (max(bi, c), bs + c)))
            if j > 0:
                bi, bs = states[(i, j - 1)]
                candidates.append(((i, j - 1),
                                   (max(bi, c), bs + c)))
            if not candidates:
                states[(i, j)] = (c, c)
                prev[(i, j)] = None
                continue
            best_src, best_val = min(candidates, key=lambda item: item[1])
            states[(i, j)] = best_val
            prev[(i, j)] = best_src

    bottleneck, sum_sq = states[(m - 1, n - 1)]

    # 回溯。
    path: list[tuple[int, int]] = []
    cur: tuple[int, int] | None = (m - 1, n - 1)
    while cur is not None:
        path.append(cur)
        cur = prev[cur]
    path.reverse()
    return bottleneck, sum_sq, tuple(path)


def align_stroke(
    template: list[Point] | tuple[Point, ...],
    sample: list[Point] | tuple[Point, ...],
) -> AlignmentResult:
    """对齐两条点列。两条点列都必须非空。"""
    if not template or not sample:
        raise ValueError("对齐的两条点列都必须非空")

    cost = [
        [squared_distance(tp, sp) for sp in sample]
        for tp in template
    ]
    bottleneck, sum_sq, pairs = _align_matrix(cost)
    return AlignmentResult(
        bottleneck=bottleneck,
        sum_sq=sum_sq,
        pairs=pairs,
    )


def align_cost_matrix(
    cost: list[list[float]],
) -> AlignmentResult:
    """直接对平方距离矩阵对齐（便于测试与复用）。"""
    if not cost or not cost[0]:
        raise ValueError("距离矩阵必须非空")
    width = len(cost[0])
    if any(len(row) != width for row in cost):
        raise ValueError("距离矩阵各行长度必须一致")
    bottleneck, sum_sq, pairs = _align_matrix(cost)
    return AlignmentResult(
        bottleneck=bottleneck,
        sum_sq=sum_sq,
        pairs=pairs,
    )
