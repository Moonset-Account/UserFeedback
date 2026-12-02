"""8x8 正交（归一化）DCT-II 与其逆变换 DCT-III。

正变换::

    F[u,v] = sum_y sum_x M[u,y] * f[y,x] * M[v,x]

其中 M 是正交矩阵，满足 M @ M.T == I，因此逆变换就是 f = M.T @ F @ M。
所有计算使用 IEEE-754 double，不依赖任何第三方库。
"""

from __future__ import annotations

import math

BLOCK = 8


def _build_matrix() -> tuple[tuple[float, ...], ...]:
    """构造 8x8 正交 DCT-II 矩阵 M[u,y]。"""
    m: list[list[float]] = []
    for u in range(BLOCK):
        row: list[float] = []
        for y in range(BLOCK):
            alpha = math.sqrt(1.0 / BLOCK) if u == 0 else math.sqrt(2.0 / BLOCK)
            row.append(alpha * math.cos(math.pi * (2 * y + 1) * u / (2 * BLOCK)))
        m.append(row)
    return tuple(tuple(row) for row in m)


M: tuple[tuple[float, ...], ...] = _build_matrix()


def forward_dct(block: list[list[float]] | tuple[tuple[float, ...], ...]) -> list[list[float]]:
    """对 8x8 像素（或残差）块做正交 DCT-II，返回 8x8 浮点系数。"""
    if len(block) != BLOCK or any(len(row) != BLOCK for row in block):
        raise ValueError("DCT 输入必须是 8x8 块")
    # tmp[u][x] = sum_y M[u,y] * f[y,x]
    tmp = [[0.0] * BLOCK for _ in range(BLOCK)]
    for u in range(BLOCK):
        for x in range(BLOCK):
            acc = 0.0
            for y in range(BLOCK):
                acc += M[u][y] * block[y][x]
            tmp[u][x] = acc
    # out[u][v] = sum_x tmp[u][x] * M[v,x]
    out = [[0.0] * BLOCK for _ in range(BLOCK)]
    for u in range(BLOCK):
        for v in range(BLOCK):
            acc = 0.0
            for x in range(BLOCK):
                acc += tmp[u][x] * M[v][x]
            out[u][v] = acc
    return out


def inverse_dct(coeffs: list[list[float]] | tuple[tuple[float, ...], ...]) -> list[list[float]]:
    """对 8x8 正交 DCT 系数做逆变换，返回 8x8 像素域浮点值。"""
    if len(coeffs) != BLOCK or any(len(row) != BLOCK for row in coeffs):
        raise ValueError("IDCT 输入必须是 8x8 块")
    # tmp[y][v] = sum_u M[u,y] * F[u,v]  （M.T 的行 y 等于 M 的列 y）
    tmp = [[0.0] * BLOCK for _ in range(BLOCK)]
    for y in range(BLOCK):
        for v in range(BLOCK):
            acc = 0.0
            for u in range(BLOCK):
                acc += M[u][y] * coeffs[u][v]
            tmp[y][v] = acc
    # out[y][x] = sum_v tmp[y][v] * M[v,x]
    out = [[0.0] * BLOCK for _ in range(BLOCK)]
    for y in range(BLOCK):
        for x in range(BLOCK):
            acc = 0.0
            for v in range(BLOCK):
                acc += tmp[y][v] * M[v][x]
            out[y][x] = acc
    return out
