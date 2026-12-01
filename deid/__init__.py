"""去标识假名分配模块（纯标准库实现）。

公开 API：

- 数据模型：:class:`Segment`、:class:`ReservedDigit`、:class:`ChecksumRule`、
  :class:`NumberPlan`、:class:`TableRecord`、:class:`Checkout`、
  :class:`AssignmentRequest`
- 分配入口：:func:`assign_pseudonyms`、:class:`AssignmentResult`
- 异常：:class:`InsufficientCandidatesError`、:class:`CandidateSpaceOverflow`
- 工具：:func:`is_structurally_valid`、:func:`build_synthetic_plan`
"""

from __future__ import annotations

from .models import (
    AssignmentRequest,
    Checkout,
    ChecksumRule,
    NumberPlan,
    ReservedDigit,
    Segment,
    TableRecord,
)
from .numbers import (
    CandidateSpaceOverflow,
    build_candidate_pool,
    is_structurally_valid,
)
from .solver import (
    MAX_PERSONS,
    AssignmentResult,
    InsufficientCandidatesError,
    assign_pseudonyms,
)


def build_synthetic_plan() -> NumberPlan:
    """构造测试与文档使用的 9 位合成号码规划（每号段 1000 个合法号码）。

    结构（0 基位置）::

        位置 0-1 号段前缀：A=10，B=20
        位置 2   保留位，固定为 9
        位置 3-5 自由位（3 位）
        位置 6   校验位 B（先算）
        位置 7   校验位 A（依赖 B，后算）
        位置 8   保留位，固定为 7

    两组规则均为模 10 加权和：

        B(p6) = (7*d3 + 3*d4 + 1*d5) mod 10
        A(p7) = (1*d3 + 2*d4 + 3*d5 + 7*d6) mod 10
    """
    plan = NumberPlan(
        length=9,
        segments=(
            Segment(code="A", prefix="10", length=9),
            Segment(code="B", prefix="20", length=9),
        ),
        reserved=(
            ReservedDigit(position=2, digit="9"),
            ReservedDigit(position=8, digit="7"),
        ),
        checksum_rules=(
            ChecksumRule(
                name="A",
                check_position=7,
                weights=(1, 2, 3, 7),
                positions=(3, 4, 5, 6),
                modulus=10,
            ),
            ChecksumRule(
                name="B",
                check_position=6,
                weights=(7, 3, 1),
                positions=(3, 4, 5),
                modulus=10,
            ),
        ),
    )
    return plan


__all__ = [
    "MAX_PERSONS",
    "Segment",
    "ReservedDigit",
    "ChecksumRule",
    "NumberPlan",
    "TableRecord",
    "Checkout",
    "AssignmentRequest",
    "AssignmentResult",
    "InsufficientCandidatesError",
    "CandidateSpaceOverflow",
    "assign_pseudonyms",
    "is_structurally_valid",
    "build_candidate_pool",
    "build_synthetic_plan",
]
