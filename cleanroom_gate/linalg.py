"""有限域 F_p 上的线性代数：高斯消元、零空间、仿射解集、行空间判定。

矩阵统一表示为 ``list[list[int]]``，每行长度相同，元素已归约到 ``0..p-1``。
向量为 ``list[int]``。
"""

from __future__ import annotations

from .field import inv


def rref(matrix: list[list[int]], p: int) -> tuple[list[list[int]], list[int]]:
    """返回矩阵的简化行阶梯形（RREF）与主元列下标列表。

    主元列列表覆盖完整消元过程（即使矩阵含全零行也不影响），
    调用方据此可可靠地推出自由变量与零空间基。原矩阵不会被修改。
    """
    a = [row[:] for row in matrix]
    if not a:
        return [], []
    n_cols = len(a[0])
    pivot_cols: list[int] = []
    r = 0
    for c in range(n_cols):
        if r >= len(a):
            break
        pivot = next((i for i in range(r, len(a)) if a[i][c] % p != 0), None)
        if pivot is None:
            continue
        a[r], a[pivot] = a[pivot], a[r]
        factor = inv(a[r][c], p)
        a[r] = [(v * factor) % p for v in a[r]]
        for i in range(len(a)):
            if i != r and a[i][c] != 0:
                f = a[i][c]
                a[i] = [(v - f * a[r][j]) % p for j, v in enumerate(a[i])]
        pivot_cols.append(c)
        r += 1
    return a, pivot_cols


def rank(matrix: list[list[int]], p: int) -> int:
    _, pivot_cols = rref(matrix, p)
    return len(pivot_cols)


def augment(matrix: list[list[int]], rhs: list[int], p: int) -> list[list[int]]:
    """拼成增广矩阵 ``[A | b]``。"""
    return [row[:] + [rhs[i] % p] for i, row in enumerate(matrix)]


def is_consistent(matrix: list[list[int]], rhs: list[int], p: int) -> bool:
    """线性方程组 ``A x = b`` 是否有解（含 0=非0 矛盾检测）。"""
    aug, pivots = rref(augment(matrix, rhs, p), p)
    n_vars = len(matrix[0]) if matrix else 0
    for row in aug:
        if all(v == 0 for v in row[:n_vars]) and row[n_vars] != 0:
            return False
    return True


def affine_solution(
    matrix: list[list[int]],
    rhs: list[int],
    p: int,
    n_vars: int | None = None,
) -> tuple[list[int], list[list[int]]]:
    """返回仿射解集 ``x0 + span(basis)``。

    - ``x0``：一个特解；
    - ``basis``：齐次方程 ``A x = 0`` 的零空间基，自由变量每个对应一个基向量，
      基向量在该自由变量位置取 1。

    方程组无解时抛出 :class:`ValueError`。``matrix`` 为空（无方程视图）时必须显式
    传入 ``n_vars``，此时原点是特解、每个变量都是自由变量。
    """
    if n_vars is None:
        if not matrix:
            raise ValueError("空矩阵视图必须显式提供 n_vars")
        n_vars = len(matrix[0])
    if n_vars == 0:
        if any(b % p != 0 for b in rhs):
            raise ValueError("无变量方程组出现非零右端项，系统矛盾")
        return [], []
    if not matrix:
        # 无方程视图：原点是特解，每个变量都是自由变量
        return [0] * n_vars, [[1 if j == k else 0 for j in range(n_vars)]
                              for k in range(n_vars)]
    if not is_consistent(matrix, rhs, p):
        raise ValueError("线性方程组不一致（存在 0 = 非零 约束）")

    aug, pivots = rref(augment(matrix, rhs, p), p)
    nonzero_aug = [row for row in aug if any(v != 0 for v in row[:n_vars])]
    pivot_set = set(pivots)
    free_cols = [c for c in range(n_vars) if c not in pivot_set]

    x0 = [0] * n_vars
    # 特解：自由变量取 0，主元变量直接取 RREF 行右端项
    for row in nonzero_aug:
        pivot = next(c for c in pivots if row[c] == 1)
        x0[pivot] = row[n_vars]

    basis: list[list[int]] = []
    for free in free_cols:
        vec = [0] * n_vars
        vec[free] = 1
        for row in nonzero_aug:
            pivot = next(c for c in pivots if row[c] == 1)
            vec[pivot] = (-row[free]) % p
        basis.append(vec)
    return x0, basis


def in_rowspace(vec: list[int], matrix: list[list[int]], p: int) -> bool:
    """判断 ``vec`` 是否属于 ``matrix`` 的行空间。

    等价于：若 ``A x = vec`` 对所有满足公开视图的赋值恒成立，则
    ``vec`` 可由视图各行线性组合得到。判定方法：把 ``vec`` 追加为新行做 RREF，
    若新行被完全消成零行（含右端位置），则它属于原行空间。
    空向量恒属于行空间。
    """
    if not any(v % p for v in vec):
        return True
    if not matrix:
        return False
    base_rank = len([row for row in rref(matrix, p)[0] if any(row)])
    augmented = [row[:] for row in matrix] + [[v % p for v in vec]]
    new_rank = len([row for row in rref(augmented, p)[0] if any(row)])
    return new_rank == base_rank
