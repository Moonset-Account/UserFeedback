"""素数阶子群参数与哈希编码工具。

群设定：选择安全素数 ``p = 2q + 1``（``q`` 亦为素数），乘法群 Z_p^* 的阶为
``2q``，其中二次剩余构成阶为 ``q`` 的子群。生成元 ``g`` 取该子群的非单位元素，
其阶必为 ``q``。所有密文分量、公开承诺、局部解密、公钥都必须落在该子群内。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

_DOMAIN_SEP = b"threshold-unseal/dleq-v1"


def _minimal_bytes(value: int) -> bytes:
    """非负整数的最短大端字节表示（0 编码为空字节串）。"""
    if value < 0:
        raise ValueError("only non-negative integers can be encoded")
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


def _length_prefixed(blob: bytes) -> bytes:
    """长度前缀编码，防止拼接歧义。"""
    return len(blob).to_bytes(4, "big") + blob


def hash_to_scalar(q: int, *items: bytes | int | str) -> int:
    """域分离的长度前缀哈希，结果规约到标量域 [0, q)。

    每个条目先按类型编码（int 用最短大端字节、str 用 UTF-8、bytes 原样），
    再做 4 字节长度前缀，避免不同字段拼接产生歧义。
    """
    h = hashlib.sha256()
    h.update(_length_prefixed(_DOMAIN_SEP))
    for item in items:
        if isinstance(item, int):
            blob = _minimal_bytes(item)
        elif isinstance(item, str):
            blob = item.encode("utf-8")
        else:
            blob = bytes(item)
        h.update(_length_prefixed(blob))
    return int.from_bytes(h.digest(), "big") % q


@dataclass(frozen=True)
class GroupParams:
    """素数阶子群参数。

    Attributes:
        p: 模数，安全素数 p = 2q + 1。
        q: 子群阶（素数），同时也是标量域 Z_q 的模数。
        g: 子群生成元，阶为 q。
    """

    p: int
    q: int
    g: int

    def in_subgroup(self, element: int) -> bool:
        """判断元素是否属于阶为 q 的子群。

        判定条件：``1 <= element < p`` 且 ``element^q mod p == 1``。
        单位元 1 本身是合法子群元素（但密文/份额承诺是否允许单位元由
        各自的语义层另行校验，例如非零份额的承诺不可能是单位元）。
        """
        if not isinstance(element, int) or element < 1 or element >= self.p:
            return False
        return pow(element, self.q, self.p) == 1

    def is_scalar(self, value: int) -> bool:
        """判断值是否为合法标量（Z_q 元素，含 0）。"""
        return isinstance(value, int) and 0 <= value < self.q

    def exponent(self, base: int, scalar: int) -> int:
        """计算 base^scalar mod p。"""
        return pow(base, scalar % self.q, self.p)
