"""测试与示例共用的小型构造辅助（不属于核心判定 API）。"""

from __future__ import annotations

from typing import Iterable, Mapping

from bagquery.model import Bag, Relation, Row


def make_bag(counts: Mapping[Row, int] | Iterable[tuple[Row, int]]) -> Bag:
    """从 ``{行: 重数}`` 或 ``[(行, 重数), ...]`` 构造袋。"""
    if isinstance(counts, Mapping):
        return Bag(dict(counts))
    return Bag(dict(counts))


def expanded_bag(rows: Iterable[Row]) -> Bag:
    """从展开后的行序列（重复行代表多份）构造袋。"""
    return Bag.from_rows(rows)


def make_relation(
    columns: Iterable[str],
    counts: Bag | Mapping[Row, int] | Iterable[Row] | None = None,
) -> Relation:
    """构造关系。

    ``counts`` 可以是已有的 :class:`Bag`、``{行: 重数}`` 映射，或展开的
    行列表（重复即多份）。
    """
    column_tuple = tuple(columns)
    if counts is None:
        return Relation(column_tuple, Bag())
    if isinstance(counts, Bag):
        return Relation(column_tuple, counts)
    if isinstance(counts, Mapping):
        return Relation(column_tuple, Bag(dict(counts)))
    return Relation(column_tuple, Bag.from_rows(counts))
