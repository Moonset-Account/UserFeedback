"""调用方给定的素数阶群参数与群运算。

这里实现的是 ``Z_p^*`` 中阶为 ``q`` 的素数阶子群（``q`` 为素数且
``q | p - 1``），Pedersen 承诺使用两个生成元 ``g, h``：

    C = g^v * h^r mod p

题面要求“使用调用方给出的群参数”，因此 :class:`GroupParams` 不内置任何
固定参数；:mod:`audit_relation.synthetic` 仅为本地合成测试提供一组弱参数。

所有指数运算都按给定阶 ``q`` 规约（题面：整数按给定阶规约）。
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Optional

from .errors import GroupParamsError

# 对 n < 2^64 确定性的 Miller-Rabin 基底集合。
_MR_BASES_64 = (2, 325, 9375, 28178, 450775, 9780504, 1795265022)
_SMALL_PRIMES = (
    2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47,
    53, 59, 61, 67, 71, 73, 79, 83, 89, 97,
)


def is_prime(n: int) -> bool:
    """对正整数做确定性/高置信度素性测试（Miller-Rabin）。

    对小于 2^64 的整数使用确定性基底；更大的整数使用同一组基底，
    错误概率可以忽略，仅用于调用方参数的防御性校验与合成参数生成。
    """
    if not isinstance(n, int) or isinstance(n, bool):
        return False
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d = n - 1
    s = 0
    while d % 2 == 0:
        s += 1
        d //= 2
    for a in _MR_BASES_64:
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


def generate_prime(bits: int, rng: Optional[random.Random] = None) -> int:
    """生成一个恰好 ``bits`` 位的素数（仅用于本地合成参数）。"""
    if bits < 2:
        raise ValueError("bits must be >= 2")
    rng = rng or random.Random()
    while True:
        candidate = rng.getrandbits(bits) | (1 << (bits - 1)) | 1
        if is_prime(candidate):
            return candidate


def generate_group_params(
    q_bits: int = 32,
    rng: Optional[random.Random] = None,
) -> "GroupParams":
    """生成一组 ``p = 2q + 1`` 的安全素数型合成群参数。

    得到的 ``q`` 与 ``p`` 均为素数，``q`` 是 ``p-1`` 的素因子，
    ``g, h`` 取自阶为 ``q`` 的二次剩余子群。**仅用于离线功能测试**：
    位数很小、离散对数可被轻易求解，绝不可以用于真实合规场景。
    生产环境应由调用方提供强参数（例如 256 位以上阶的椭圆曲线群或
    足够大的 DSA 型素数子群）。
    """
    if q_bits < 16:
        raise ValueError("q_bits too small for meaningful synthetic tests")
    rng = rng or random.Random()
    while True:
        q = generate_prime(q_bits, rng)
        p = 2 * q + 1
        if is_prime(p):
            break

    def _generator() -> int:
        while True:
            # 平方把任意 Z_p* 元素映到二次剩余子群；在 p=2q+1、q 为奇素数
            # 时，非 1 的二次剩余元素的阶恰为 q。
            candidate = pow(rng.randrange(2, p - 1), 2, p)
            if candidate != 1 and pow(candidate, q, p) == 1:
                return candidate

    g = _generator()
    while True:
        h = _generator()
        if h != g:
            break
    params = GroupParams(p=p, q=q, g=g, h=h)
    params.ensure_valid()
    return params


@dataclass(frozen=True)
class GroupParams:
    """素数阶群参数：``p`` 为模数，``q`` 为子群阶，``g/h`` 为 Pedersen 基。"""

    p: int
    q: int
    g: int
    h: int

    def ensure_valid(self) -> None:
        """防御性校验调用方参数；不合法时抛 :class:`GroupParamsError`。"""
        for name, value in (("p", self.p), ("q", self.q), ("g", self.g), ("h", self.h)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise GroupParamsError(f"群参数 {name} 必须是整数，得到 {type(value)!r}")
        if self.p < 4:
            raise GroupParamsError("模数 p 过小")
        if self.q < 2:
            raise GroupParamsError("群阶 q 必须 >= 2")
        if not is_prime(self.q):
            raise GroupParamsError("群阶 q 不是素数")
        if not is_prime(self.p):
            raise GroupParamsError("模数 p 不是素数")
        if (self.p - 1) % self.q != 0:
            raise GroupParamsError("给定阶 q 不整除 p-1，无法构成阶为 q 的子群")
        for name, base in (("g", self.g), ("h", self.h)):
            if not (1 < base < self.p):
                raise GroupParamsError(f"生成元 {name} 必须满足 1 < {name} < p")
            if pow(base, self.q, self.p) != 1:
                raise GroupParamsError(f"生成元 {name} 的阶不是 q（{name}^q != 1 mod p）")
        if self.g == self.h:
            raise GroupParamsError(
                "Pedersen 的两个基 g 与 h 必须不同；真实部署还需保证 h 相对 g "
                "的离散对数无人知晓（该性质无法由参数校验证明）"
            )

    def reduce_order(self, x: int) -> int:
        """把任意整数按给定阶 ``q`` 规约到 ``[0, q)``。"""
        return int(x) % self.q

    def exponent(self, base: int, exp: int) -> int:
        """计算 ``base^exp mod p``，指数自动按 ``q`` 规约。"""
        return pow(int(base) % self.p, int(exp) % self.q, self.p)

    def multiply(self, a: int, b: int) -> int:
        """群乘法（模 p 乘法）。"""
        return (int(a) * int(b)) % self.p

    def inverse(self, a: int) -> int:
        """群逆元 ``a^{-1} mod p``；元素为 0 时抛 ``ValueError``。"""
        return pow(int(a) % self.p, -1, self.p)

    def is_subgroup_element(self, x: int) -> bool:
        """判断 ``x`` 是否是阶为 ``q`` 的子群中的元素。"""
        if isinstance(x, bool) or not isinstance(x, int):
            return False
        if not (1 <= x < self.p):
            return False
        return pow(x, self.q, self.p) == 1

    def fingerprint(self) -> str:
        """参数的稳定指纹（十六进制 SHA-256），用于报告/日志。"""
        material = f"{self.p}|{self.q}|{self.g}|{self.h}".encode("utf-8")
        return hashlib.sha256(material).hexdigest()
