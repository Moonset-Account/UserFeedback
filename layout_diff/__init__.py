"""layout_diff: 两版消息布局的静态差异审查。

公开 API:
    Unit, Field, Constraint, Layout, CompatDecl   -- 声明模型
    review, ReviewReport, DivergenceCase          -- 差异审查与报告
    intervals_of                                  -- 取值集合 -> 区间列表
    ReviewLimitError                              -- 枚举规模超限
"""

from .model import (
    MAX_VALUE,
    MAX_VALUE_BITS,
    CompatDecl,
    Constraint,
    Field,
    Layout,
    Unit,
)
from .review import (
    DEFAULT_ENUM_LIMIT,
    DivergenceCase,
    ReviewLimitError,
    ReviewReport,
    intervals_of,
    review,
)

__all__ = [
    "MAX_VALUE",
    "MAX_VALUE_BITS",
    "Unit",
    "Field",
    "Constraint",
    "Layout",
    "CompatDecl",
    "review",
    "ReviewReport",
    "DivergenceCase",
    "ReviewLimitError",
    "intervals_of",
    "DEFAULT_ENUM_LIMIT",
]
