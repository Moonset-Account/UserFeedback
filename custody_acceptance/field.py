"""素数域算术与高斯消元（仅依赖 Python 标准库）。

所有矩阵元素都在有限域 ``F_p`` 中，``p`` 必须是素数。
本模块提供：

* :func:`is_prime` / :func:`modinv` / :func:`fp`
* :func:`rref`：模素数的约化行阶梯形（RREF）
* :func:`solve_linear`：求解 ``C x = b``，返回是否相容与一组特解
* :func:`matrix_rank`：矩阵在 ``F_p`` 上的秩（测试中也会用独立实现交叉核对）
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple


def is_prime(n: int) -> bool:
    """判断 ``n`` 是否为素数。

    先做小素数试除，再对 64 位以内整数使用确定性 Miller-Rabin 基集合；
    对本题使用的小规模合成素数完全可靠。
    """
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("素数必须是 int")
    if n < 2:
        return False
    small_primes = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47)
    for q in small_primes:
        if n % q == 0:
            return n == q
    # n - 1 = d * 2^s，d 为奇数
    d = n - 1
    s = 0
    while d % 2 == 0:
        s += 1
        d //= 2
    # 对 < 2^64 确定正确的一组基
    bases = (2, 325, 9375, 28178, 450775, 9780504, 1795265022)
    for a in bases:
        if a % n == 0:
            continue
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = (x * x) % n
            if x == n - 1:
                break
        else:
            return False
    return True


def modinv(a: int, p: int) -> int:
    """返回 ``a`` 在 ``F_p`` 中的逆元（``p`` 为素数）。"""
    a %= p
    if a == 0:
        raise ZeroDivisionError("0 在素数域中没有逆元")
    return pow(a, p - 2, p)


def fp(x: int, p: int) -> int:
    """把整数规约到 ``[0, p)``。"""
    return x % p


def rref(
    mat: Sequence[Sequence[int]], p: int
) -> Tuple[List[List[int]], List[int], dict]:
    """对矩阵做模 ``p`` 的 Gauss-Jordan 消元。

    返回 ``(rref_rows, pivot_cols, pivot_row)``：

    * ``rref_rows``：约化行阶梯形（新矩阵，不修改入参）；
    * ``pivot_cols``：主元列编号，按出现顺序；
    * ``pivot_row``：``{主元列: 该主元所在行号}``。
    """
    a: List[List[int]] = [list(row) for row in mat]
    if not a:
        return a, [], {}
    nrows = len(a)
    ncols = len(a[0])
    if any(len(row) != ncols for row in a):
        raise ValueError("矩阵不是矩形")

    pivot_cols: List[int] = []
    pivot_row: dict = {}
    r = 0
    for col in range(ncols):
        pivot = None
        for i in range(r, nrows):
            if a[i][col] % p != 0:
                pivot = i
                break
        if pivot is None:
            continue
        a[r], a[pivot] = a[pivot], a[r]
        inv = modinv(a[r][col] % p, p)
        a[r] = [(x % p) * inv % p for x in a[r]]
        for i in range(nrows):
            if i == r:
                continue
            factor = a[i][col] % p
            if factor == 0:
                continue
            a[i] = [(x - factor * y) % p for x, y in zip(a[i], a[r])]
        pivot_cols.append(col)
        pivot_row[col] = r
        r += 1
        if r == nrows:
            break
    return a, pivot_cols, pivot_row


def solve_linear(
    coeffs: Sequence[Sequence[int]],
    rhs: Sequence[int],
    p: int,
    n_vars: Optional[int] = None,
) -> Tuple[bool, Optional[List[int]]]:
    """在 ``F_p`` 上解线性方程组 ``C x = b``。

    :param coeffs: 系数矩阵 ``C``（m 行 n 列）
    :param rhs: 右端项 ``b``（长度 m）
    :param n_vars: 未知量个数；当 ``coeffs`` 没有行或行为空时需显式给出
    :returns: ``(是否相容, 一组特解)``；不相容时特解为 ``None``。
              相容且存在自由变量时，自由变量取 0，得到一组规范特解。
    """
    m = len(coeffs)
    if len(rhs) != m:
        raise ValueError("coeffs 行数与 rhs 长度不一致")
    if n_vars is None:
        n_vars = len(coeffs[0]) if m > 0 else 0
    aug = [list(coeffs[i]) + [int(rhs[i]) % p] for i in range(m)]
    rhs_col = n_vars

    rows, pivot_cols, pivot_row = rref(aug, p)

    # 矛盾行：所有未知量系数为 0，而右端非 0
    for row in rows:
        if all(row[j] % p == 0 for j in range(n_vars)) and row[rhs_col] % p != 0:
            return False, None

    x = [0] * n_vars
    for col in pivot_cols:
        if col >= n_vars:
            # 主元落在右端列：仅可能出现在上面的矛盾情形中（已返回）
            continue
        x[col] = rows[pivot_row[col]][rhs_col] % p

    # 直接回代验证，避免消元实现本身的错误被静默
    for i in range(m):
        lhs = sum(coeffs[i][j] * x[j] for j in range(n_vars)) % p
        if lhs != rhs[i] % p:
            raise RuntimeError("线性方程组求解后回代验证失败（内部错误）")
    return True, x


def matrix_rank(mat: Sequence[Sequence[int]], p: int) -> int:
    """返回矩阵在 ``F_p`` 上的秩。"""
    if not mat:
        return 0
    _, pivot_cols, _ = rref(mat, p)
    return len(pivot_cols)
