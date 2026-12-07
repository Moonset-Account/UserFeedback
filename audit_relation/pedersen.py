"""Pedersen 承诺（基于调用方给出的素数阶群参数）。

承诺形式（乘法群记号）::

    C(v, r) = g^v * h^r mod p

其中 ``v`` 是列值，``r`` 是该列独立随机抽取的盲因子。承诺具有
完美隐藏性与计算绑定性（依赖 ``g, h`` 离散对数关系未知），并且满足
同态线性：

    C(v1, r1) * C(v2, r2) = C(v1 + v2, r1 + r2)
    C(v, r)^k             = C(k*v, k*r)

注意：本模块只实现题面所需的承诺/打开/核验原语；参数强度与基的独立性
由调用方负责。
"""

from __future__ import annotations

import secrets
from typing import Optional

from .group import GroupParams


class Pedersen:
    """绑定到一组 :class:`GroupParams` 的 Pedersen 承诺器。"""

    def __init__(self, group: GroupParams):
        group.ensure_valid()
        self.group = group

    def random_scalar(self, rng=None, nonzero: bool = False) -> int:
        """在 ``Z_q`` 中抽取均匀盲因子。

        ``rng`` 可为 ``random.Random`` 实例（测试可播种复现）或任意实现
        ``randrange`` 的对象；默认使用 ``secrets.SystemRandom``。
        """
        rng = rng or secrets.SystemRandom()
        if nonzero:
            return rng.randrange(1, self.group.q)
        return rng.randrange(0, self.group.q)

    def commit(self, value: int, blind: Optional[int] = None, rng=None) -> int:
        """计算 ``g^value h^blind mod p``；盲因子缺省时现场随机生成。"""
        q = self.group.q
        if blind is None:
            blind = self.random_scalar(rng)
        v = int(value) % q
        r = int(blind) % q
        return self.group.multiply(
            self.group.exponent(self.group.g, v),
            self.group.exponent(self.group.h, r),
        )

    def open(self, commitment: int, value: int, blind: int) -> bool:
        """检查 ``(value, blind)`` 是否能打开该承诺。"""
        return self.commit(value, blind) == int(commitment)

    def verify_opening(self, commitment: int, value: int, blind: int) -> bool:
        """``open`` 的语义化别名。"""
        return self.open(commitment, value, blind)
