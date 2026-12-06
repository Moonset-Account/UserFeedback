"""素数阶子群上的 ElGamal 加密与门限局部解密原语。

密文形式：``(c1, c2) = (g^r, m * y^r)``，其中公钥 ``y = g^f(0)``，
消息 ``m`` 必须是子群元素。保管员 i 的局部解密为
``d_i = c1^{s_i}``，门限合并时

.. math::
    \\prod_i d_i^{\\lambda_i(0)}
        = c1^{\\sum_i \\lambda_i(0) s_i}
        = c1^{f(0)}
        = y^r,

随后 ``m = c2 / y^r`` 恢复消息。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from .group import GroupParams
from .sharing import Share, lagrange_coefficient


@dataclass(frozen=True)
class Ciphertext:
    """ElGamal 密文，两个分量均为子群元素。"""

    c1: int
    c2: int


def encrypt(
    group: GroupParams,
    public_key: int,
    message: int,
    randomness: int | None = None,
) -> Ciphertext:
    """加密一条子群元素消息。

    Args:
        group: 群参数。
        public_key: 公钥 y = g^secret。
        message: 明文，必须属于子群。
        randomness: 可选随机指数 r（测试用），缺省均匀随机抽取。
    """
    p, q, g = group.p, group.q, group.g
    if not group.in_subgroup(public_key):
        raise ValueError("public key is not a subgroup element")
    if not group.in_subgroup(message):
        raise ValueError("message must be a subgroup element")
    r = secrets.randbelow(q - 1) + 1 if randomness is None else randomness
    if not group.is_scalar(r) or r == 0:
        raise ValueError("encryption randomness must be a non-zero element of Z_q")
    c1 = pow(g, r, p)
    c2 = (message * pow(public_key, r, p)) % p
    return Ciphertext(c1=c1, c2=c2)


def partial_decryption(group: GroupParams, ciphertext: Ciphertext, share: Share) -> int:
    """计算保管员的局部解密 d_i = c1^{s_i} mod p。"""
    if not group.in_subgroup(ciphertext.c1):
        raise ValueError("c1 is not a subgroup element")
    return pow(ciphertext.c1, share.s, group.p)


def recover_shared_secret(
    group: GroupParams,
    ciphertext: Ciphertext,
    used: list[tuple[int, int]],
) -> int:
    """把合格局部解密按零点插值合并为 y^r = c1^{f(0)}。

    Args:
        group: 群参数。
        ciphertext: 密文（取 c1）。
        used: ``(坐标 x_i, 局部解密 d_i)`` 列表，坐标必须互异非零。
    """
    p, q = group.p, group.q
    xs = [x for x, _ in used]
    if len(set(xs)) != len(xs):
        raise ValueError("coordinates used for recovery must be distinct")
    if any(x == 0 for x in xs):
        raise ValueError("share coordinates must be non-zero")
    combined = 1
    for x_i, d_i in used:
        lam = lagrange_coefficient(group, x_i, xs)
        combined = (combined * pow(d_i, lam, p)) % p
    return combined


def decrypt_message(
    group: GroupParams,
    ciphertext: Ciphertext,
    used: list[tuple[int, int]],
) -> int:
    """合并局部解密并恢复消息 m = c2 / (y^r)。"""
    p = group.p
    shared = recover_shared_secret(group, ciphertext, used)
    return (ciphertext.c2 * pow(shared, p - 2, p)) % p
