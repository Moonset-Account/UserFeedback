"""精确有理单纯形求解器（标准库实现，无第三方依赖）。

求解形如::

    maximize  c · x
    subject to A x <= b,  x >= 0

的线性规划。要求 ``b >= 0``，因此松弛变量直接给出初始基可行解；
退化情形使用 Bland 进基/出基规则保证有限步终止。全部系数为
:class:`fractions.Fraction`，不产生浮点误差。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

__all__ = ["SimplexResult", "UnboundedError", "solve_tableau"]


class UnboundedError(Exception):
    """线性规划无界（目标可以无限增大）。"""


@dataclass(frozen=True)
class SimplexResult:
    """单纯形求解结果。

    attributes:
        x: 原始变量（不含松弛变量）的最优取值
        objective: 最优目标值
        reduced_costs: 全部变量（原始变量 + 松弛变量）的最优检验数，
            对最大化问题为 ``c_B B^{-1} A - c``，最优时全部 >= 0；
            松弛变量对应的检验数即对偶变量的取值。
        basis: 最终基变量的变量下标，按约束行顺序排列
    """

    x: tuple[Fraction, ...]
    objective: Fraction
    reduced_costs: tuple[Fraction, ...]
    basis: tuple[int, ...]


def solve_tableau(
    A: list[list[Fraction]],
    b: list[Fraction],
    c: list[Fraction],
) -> SimplexResult:
    """求解 ``max c·x s.t. Ax <= b, x >= 0``（b 必须非负）。"""
    m = len(A)
    n = len(c)
    if m == 0:
        raise ValueError("solve_tableau 要求至少一个约束")
    if any(len(row) != n for row in A):
        raise ValueError("A 的列数必须与 c 的长度一致")

    b = [v if isinstance(v, Fraction) else Fraction(v) for v in b]
    c = [v if isinstance(v, Fraction) else Fraction(v) for v in c]
    A = [[v if isinstance(v, Fraction) else Fraction(v) for v in row] for row in A]
    if any(rhs < 0 for rhs in b):
        raise ValueError("当前实现要求右端项 b 全部非负（松弛变量初始基可行）")

    width = n + m + 1  # 原始变量 + 松弛变量 + RHS
    tableau: list[list[Fraction]] = []
    for i, row in enumerate(A):
        tableau.append(
            list(row)
            + [Fraction(1) if k == i else Fraction(0) for k in range(m)]
            + [b[i]]
        )
    # 目标行：z - c·x = 0，检验数行初值为 -c（松弛变量列与 RHS 为 0）。
    obj_row: list[Fraction] = (
        [-v for v in c] + [Fraction(0) for _ in range(m)] + [Fraction(0)]
    )
    basis: list[int] = [n + i for i in range(m)]

    while True:
        # Bland 进基：检验数为负且下标最小的变量。
        entering = -1
        for j in range(n + m):
            if obj_row[j] < 0:
                entering = j
                break
        if entering == -1:
            break

        # Bland 出基：最小正比值，平局选基变量下标最小的行。
        pivot_row = -1
        best_ratio: Fraction | None = None
        for i in range(m):
            coeff = tableau[i][entering]
            if coeff > 0:
                ratio = tableau[i][width - 1] / coeff
                if best_ratio is None or ratio < best_ratio or (
                    ratio == best_ratio and basis[i] < basis[pivot_row]
                ):
                    best_ratio = ratio
                    pivot_row = i
        if pivot_row == -1:
            raise UnboundedError("问题无界：进基列没有正系数")

        pivot_val = tableau[pivot_row][entering]
        # 归一化主元行。
        for j in range(width):
            tableau[pivot_row][j] /= pivot_val
        # 消去其他行（含目标行）。
        for i in range(m + 1):
            if i == pivot_row:
                continue
            row = obj_row if i == m else tableau[i]
            factor = row[entering]
            if factor != 0:
                for j in range(width):
                    row[j] -= factor * tableau[pivot_row][j]
        basis[pivot_row] = entering

    x = [Fraction(0) for _ in range(n)]
    for i, var in enumerate(basis):
        if var < n:
            x[var] = tableau[i][width - 1]
    return SimplexResult(
        x=tuple(x),
        objective=obj_row[width - 1],
        reduced_costs=tuple(obj_row[: n + m]),
        basis=tuple(basis),
    )
