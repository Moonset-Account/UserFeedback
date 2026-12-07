"""有理向量上的最近点投影。

求解的问题（基准更新 z，在未冻结坐标张成的空间内）::

    minimize  ||x - z||^2
    s.t.      A x >= b          （任务的线性进展下界与逐坐标幅度上限同属此类）

所有算术都基于 :class:`fractions.Fraction`，因此输入是小型有理数向量时，
输出向量和投影距离都是精确有理数，不存在浮点误判。

算法
----
题面约定输入是“小型有理数向量”，这里采用**活动集枚举法**（严格凸二次
规划的经典有限算法）：凸 QP 的最优解一定存在 KKT 表示，于是枚举约束的
所有子集作为活动集，解 KKT 等式系统

    [ I  -A_W^T ] [x]     [z]
    [ A_W    0  ] [l]  =  [b_W]

要求活动法向量线性无关、乘子 lambda >= 0、且 x 满足全部半空间；在所有
可行 KKT 点中取离 z 最近者。若枚举不到任何可行 KKT 点，则可行域为空，
精确判定不可行。该方法无迭代、无循环、无浮点，代价随约束数组合增长，
正好契合小规模输入，并便于用独立实现交叉验证。
"""

from __future__ import annotations

import itertools
from fractions import Fraction
from typing import List, Optional, Sequence, Tuple

Rational = Fraction
RationalVector = List[Fraction]


def to_rational(value) -> Fraction:
    """把 int / Fraction / 形如 ``"p/q"`` 的字符串转成精确有理数。"""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # 防御：bool 是 int 的子类，显式拒绝语义歧义
        raise TypeError("布尔值不是有效的有理数")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        return Fraction(value)
    if isinstance(value, float):
        # 仅用于便利；测试与正式输入都应使用整数/分数字符串/Fraction。
        return Fraction(value)
    raise TypeError(f"无法把 {type(value).__name__} 转为有理数")


def _to_vector(values: Sequence) -> RationalVector:
    return [to_rational(v) for v in values]


def dot(u: Sequence, v: Sequence) -> Fraction:
    """精确有理数内积，自动把元素转为 Fraction。"""
    if len(u) != len(v):
        raise ValueError("内积要求两个序列等长")
    return sum(
        (to_rational(a) * to_rational(b) for a, b in zip(u, v)), Fraction(0)
    )


def _dot(u: Sequence[Fraction], v: Sequence[Fraction]) -> Fraction:
    return sum((a * b for a, b in zip(u, v)), Fraction(0))


def _solve_linear_system(
    matrix: List[List[Fraction]], rhs: List[Fraction]
) -> Optional[List[Fraction]]:
    """Gauss-Jordan 解方阵线性方程组；奇异（无解）时返回 ``None``。"""
    n = len(matrix)
    if n == 0:
        return []
    width = len(matrix[0])
    if width != n or len(rhs) != n:
        raise ValueError("线性方程组需要方阵且右端长度匹配")

    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = None
        for row in range(col, n):
            if aug[row][col] != 0:
                if pivot is None or abs(aug[row][col]) > abs(aug[pivot][col]):
                    pivot = row
        if pivot is None:
            return None
        aug[col], aug[pivot] = aug[pivot], aug[col]
        pivot_value = aug[col][col]
        aug[col] = [entry / pivot_value for entry in aug[col]]
        for row in range(n):
            if row == col:
                continue
            factor = aug[row][col]
            if factor != 0:
                aug[row] = [
                    entry - factor * piv_entry
                    for entry, piv_entry in zip(aug[row], aug[col])
                ]
    return [aug[i][n] for i in range(n)]


def span_coefficients(
    rows: List[RationalVector], target: RationalVector
) -> Optional[List[Fraction]]:
    """求 target = sum(coeff_i * rows[i]) 的系数；不在行张成空间内返回 None。

    通过对转置后的 Gauss-Jordan 消元实现，全部为精确有理数运算。
    """
    if not rows:
        return [] if all(v == 0 for v in target) else None
    k = len(rows)
    dim = len(target)
    # 方程组 G^T c = target，G 的每行是 rows[i]。
    matrix = [[rows[i][j] for i in range(k)] for j in range(dim)]
    return _solve_linear_system_rect(matrix, target)


def _solve_linear_system_rect(
    matrix: List[List[Fraction]], rhs: List[Fraction]
) -> Optional[List[Fraction]]:
    """解可能非方阵的方程组 G c = r；无解返回 None，有解返回一个解。

    用带增广列的 Gauss-Jordan 消元，遇到零行对应非零右端即判无解。
    """
    if not matrix:
        return [] if all(v == 0 for v in rhs) else None
    rows = len(matrix)
    cols = len(matrix[0])
    aug = [matrix[i][:] + [rhs[i]] for i in range(rows)]
    pivot_cols: List[int] = []
    pivot_row = 0
    for col in range(cols):
        chosen = None
        for row in range(pivot_row, rows):
            if aug[row][col] != 0:
                if chosen is None or abs(aug[row][col]) > abs(aug[chosen][col]):
                    chosen = row
        if chosen is None:
            continue
        aug[pivot_row], aug[chosen] = aug[chosen], aug[pivot_row]
        pivot_value = aug[pivot_row][col]
        aug[pivot_row] = [v / pivot_value for v in aug[pivot_row]]
        for row in range(rows):
            if row == pivot_row:
                continue
            factor = aug[row][col]
            if factor != 0:
                aug[row] = [
                    v - factor * pv for v, pv in zip(aug[row], aug[pivot_row])
                ]
        pivot_cols.append(col)
        pivot_row += 1
        if pivot_row == rows:
            break
    for row in range(pivot_row, rows):
        if aug[row][cols] != 0:
            return None
    solution = [Fraction(0)] * cols
    for idx, col in enumerate(pivot_cols):
        solution[col] = aug[idx][cols]
    return solution


class InfeasibleConstraints(ValueError):
    """线性不等式组不存在可行点。"""


def is_feasible(weights: Sequence[Sequence], bounds: Sequence, dim: int) -> bool:
    """判断 ``A x >= b`` 是否可行（小型有理数问题，精确判定）。"""
    try:
        project_halfspaces([Fraction(0)] * dim, weights, bounds)
    except InfeasibleConstraints:
        return False
    return True


def _solve_kkt(
    z: RationalVector,
    a: List[RationalVector],
    b: List[Fraction],
    subset: Tuple[int, ...],
) -> Optional[Tuple[RationalVector, List[Fraction]]]:
    """对给定活动集 subset 解 KKT 等式系统；奇异时返回 None。"""
    dim = len(z)
    size = dim + len(subset)
    kkt: List[List[Fraction]] = [
        [Fraction(0) for _ in range(size)] for _ in range(size)
    ]
    rhs: List[Fraction] = [Fraction(0)] * size
    for i in range(dim):
        kkt[i][i] = Fraction(1)
        rhs[i] = z[i]
    for q, j in enumerate(subset):
        row = a[j]
        for i in range(dim):
            kkt[i][dim + q] = -row[i]  # x - z = A_W^T lambda
            kkt[dim + q][i] = row[i]   # A_W x = b_W
        rhs[dim + q] = b[j]
    solved = _solve_linear_system(kkt, rhs)
    if solved is None:
        return None
    return solved[:dim], solved[dim:]


def project_halfspaces(
    base: Sequence,
    weights: Sequence[Sequence],
    bounds: Sequence,
) -> RationalVector:
    """把基准向量投影到半空间交集 ``{x | A x >= b}``，返回最近可行点。

    参数：
        base: 基准更新向量 z（有理数标量序列）。
        weights: 约束法向量，每一行 a_i 满足 a_i . x >= b_i。
        bounds: 约束下界 b_i。

    返回：
        与 base 同维的精确有理数向量，即交集内距 base 欧氏距离最小的点。

    抛出：
        InfeasibleConstraints: 交集为空时。
        ValueError: 维度不一致时。
    """
    z = _to_vector(base)
    dim = len(z)
    if len(weights) != len(bounds):
        raise ValueError("weights 与 bounds 数量必须一致")
    a: List[RationalVector] = []
    b: List[Fraction] = []
    for row, bound in zip(weights, bounds):
        row_vec = _to_vector(row)
        if len(row_vec) != dim:
            raise ValueError("约束法向量维度与基准向量不一致")
        a.append(row_vec)
        b.append(to_rational(bound))

    m = len(a)
    best: Optional[Tuple[RationalVector, Fraction]] = None

    # 空活动集对应 KKT 点 x = z（基准本身可行时即最优）。
    for size in range(m + 1):
        for subset in itertools.combinations(range(m), size):
            solved = _solve_kkt(z, a, b, subset)
            if solved is None:
                continue  # 活动法向量线性相关，换一个子集
            x, lambdas = solved
            if any(lam < 0 for lam in lambdas):
                continue  # 对偶可行性
            if any(_dot(a[j], x) < b[j] for j in range(m)):
                continue  # 原始可行性（半空间 a.x >= b）
            dist_sq = sum(
                (xi - zi) * (xi - zi) for xi, zi in zip(x, z)
            )
            if best is None or dist_sq < best[1]:
                best = (x, dist_sq)

    if best is None:
        raise InfeasibleConstraints("约束系统不可行：不存在可行 KKT 点")
    return best[0]


def squared_projection_distance(
    base: Sequence,
    weights: Sequence[Sequence],
    bounds: Sequence,
) -> Fraction:
    """返回投影点与基准向量的欧氏距离平方（精确有理数）。"""
    z = _to_vector(base)
    x = project_halfspaces(z, weights, bounds)
    return sum((xi - zi) * (xi - zi) for xi, zi in zip(x, z))


def projection_distance(
    base: Sequence,
    weights: Sequence[Sequence],
    bounds: Sequence,
) -> Fraction:
    """返回投影点与基准向量的欧氏距离。

    注意：有理数的平方根一般不是有理数，因此返回值是 Python ``float``
    （底层调用 :class:`fractions.Fraction` 的幂运算）。需要精确结果时
    请使用 :func:`squared_projection_distance`，它始终返回 Fraction。

    不可行时抛出 :class:`InfeasibleConstraints`。
    """
    return squared_projection_distance(base, weights, bounds) ** Fraction(1, 2)
