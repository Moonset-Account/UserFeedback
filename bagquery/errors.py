"""bagquery 的异常类型。"""

from __future__ import annotations


class BagQueryError(Exception):
    """本库所有可预期错误的基类。"""


class SpecError(BagQueryError):
    """基表规格或输入域不合法（元组元数、重数上限、可空列、唯一约束等）。"""


class QueryShapeError(BagQueryError):
    """查询树形状不合法（列下标越界、连接条件引用不存在的列、并集元数不一致等）。"""
