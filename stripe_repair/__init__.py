"""逐条带修复器：最多 12 个数据片 + 2 个校验片（XOR 与 GF(256) 加权和）。

公开 API：
    - GF256Error、StripeError、RepairStatus、RepairResult
    - gf256_add、gf256_mul、gf256_inv、gf256_div
    - Stripe（含 for_data 构造器与 repair 修复入口）
"""

from .gf256 import (
    FIELD_POLYNOMIAL,
    GENERATOR,
    gf256_add,
    gf256_div,
    gf256_inv,
    gf256_mul,
)
from .stripe import GF256Error, RepairResult, RepairStatus, Stripe, StripeError

__all__ = [
    "FIELD_POLYNOMIAL",
    "GENERATOR",
    "GF256Error",
    "RepairResult",
    "RepairStatus",
    "Stripe",
    "StripeError",
    "gf256_add",
    "gf256_div",
    "gf256_inv",
    "gf256_mul",
]
