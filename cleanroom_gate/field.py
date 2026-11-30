"""小素数有限域 F_p 上的基本运算。"""

from __future__ import annotations


def mod(x: int, p: int) -> int:
    """把整数归约到域 F_p 的标准代表元 ``0 .. p-1``。"""
    return x % p


def add(a: int, b: int, p: int) -> int:
    return (a + b) % p


def sub(a: int, b: int, p: int) -> int:
    return (a - b) % p


def mul(a: int, b: int, p: int) -> int:
    return (a * b) % p


def inv(a: int, p: int) -> int:
    """模逆元；``a`` 为 0 时抛出 :class:`ZeroDivisionError`。"""
    a = a % p
    if a == 0:
        raise ZeroDivisionError("0 在有限域上没有逆元")
    # p 为素数，费马小定理：a^(p-2) == a^-1 (mod p)
    return pow(a, p - 2, p)


def is_prime(p: int) -> bool:
    """试除判定素数；题目限定小素数，试除足够。"""
    if p < 2:
        return False
    if p % 2 == 0:
        return p == 2
    d = 3
    while d * d <= p:
        if p % d == 0:
            return False
        d += 2
    return True
