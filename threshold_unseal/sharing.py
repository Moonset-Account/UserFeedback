"""Shamir 秘密分享（在标量域 Z_q 上）与零点 Lagrange 插值。

t-of-n 门限：秘密 f(0) 是 t-1 次随机多项式的常数项，保管员 i 持有非零坐标
x_i 处的份额 s_i = f(x_i)。任意 t 个份额可在零点插值恢复 f(0)，少于 t 个
在信息论意义上无法确定秘密。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from .group import GroupParams


@dataclass(frozen=True)
class Share:
    """一名保管员的秘密份额。

    Attributes:
        x: 非零份额坐标 x_i ∈ Z_q \\ {0}。
        s: 份额值 s_i = f(x_i) ∈ Z_q。
    """

    x: int
    s: int


def _eval_poly(coeffs: list[int], x: int, q: int) -> int:
    """Horner 法计算多项式在 x 处的值。"""
    acc = 0
    for coef in reversed(coeffs):
        acc = (acc * x + coef) % q
    return acc


def lagrange_coefficient(group: GroupParams, x_i: int, used_xs: list[int]) -> int:
    """零点插值的 Lagrange 系数。

    .. math::
        \\lambda_i(0) = \\prod_{j \\ne i} \\frac{x_j}{x_j - x_i} \\pmod q

    要求 ``used_xs`` 中的坐标互异且均非零，否则分母不可逆会抛出
    :class:`ValueError`。
    """
    q = group.q
    if len(set(used_xs)) != len(used_xs):
        raise ValueError("Lagrange interpolation requires distinct coordinates")
    if any(x == 0 for x in used_xs):
        raise ValueError("share coordinates must be non-zero")
    numerator = 1
    denominator = 1
    for x_j in used_xs:
        if x_j == x_i:
            continue
        numerator = (numerator * x_j) % q
        denominator = (denominator * (x_j - x_i)) % q
    return (numerator * pow(denominator, q - 2, q)) % q


def deal_shares(
    group: GroupParams,
    threshold: int,
    coordinates: list[int],
    secret: int | None = None,
) -> tuple[int, list[Share], list[int]]:
    """可信分发 t-of-n 份额并计算每人的公开承诺。

    Args:
        group: 群参数。
        threshold: 门限 t，1 <= t <= n。
        coordinates: 每名保管员的非零坐标列表，要求互异。
        secret: 可选的指定秘密（测试用）；缺省时均匀随机抽取。

    Returns:
        (秘密 f(0), 份额列表, 公开承诺列表)，承诺 C_i = g^{s_i} mod p，
        顺序与 ``coordinates`` 一一对应。
    """
    n = len(coordinates)
    if threshold < 1 or threshold > n:
        raise ValueError("threshold must satisfy 1 <= threshold <= number of holders")
    if len(set(coordinates)) != n:
        raise ValueError("share coordinates must be distinct")
    if any(not group.is_scalar(x) or x == 0 for x in coordinates):
        raise ValueError("share coordinates must be non-zero elements of Z_q")
    if secret is not None and not group.is_scalar(secret):
        raise ValueError("secret must be an element of Z_q")

    q, p, g = group.q, group.p, group.g
    constant = secrets.randbelow(q) if secret is None else secret
    # 系数按 a_0（常数项）, a_1, ..., a_{t-1} 排列，高阶系数允许为 0。
    coeffs = [constant] + [secrets.randbelow(q) for _ in range(threshold - 1)]

    shares = [Share(x=x, s=_eval_poly(coeffs, x, q)) for x in coordinates]
    commitments = [pow(g, share.s, p) for share in shares]
    return constant, shares, commitments
