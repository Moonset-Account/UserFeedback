"""查询树的袋语义求值器。

求值结果是 :class:`~bagquery.model.Relation`（列名模式 + 行->重数的袋）。
所有算子都不修改输入袋；``Scan`` 直接返回实例中的同一个 Relation 对象，
因此同一棵树内对同一基表的多次引用、以及两棵对照树之间，看到的都是
同一个实例。
"""

from __future__ import annotations

from bagquery.ast import (
    Distinct,
    EquiJoin,
    LeftOuterJoin,
    Project,
    Scan,
    Union,
    QueryNode,
)
from bagquery.errors import QueryShapeError
from bagquery.model import Bag, Instance, Relation, QueryDomain


def join_predicate_matches(
    left_row: tuple, right_row: tuple, on: tuple[tuple[int, int], ...]
) -> bool:
    """判断一组等值连接条件是否成立。

    题面约定：连接条件遇到空值按未知处理——只要某一侧比较值为 NULL，
    该等值条件就不为真（即使两侧都是 NULL）；否则按 Python 值相等比较。
    """
    for left_index, right_index in on:
        left_value = left_row[left_index]
        right_value = right_row[right_index]
        if left_value is None or right_value is None:
            return False
        if left_value != right_value:
            return False
    return True


def evaluate(node: QueryNode, instance: Instance) -> Relation:
    """在给定实例上求值查询树，返回袋关系。"""
    if isinstance(node, Scan):
        try:
            return instance[node.table]
        except KeyError as exc:
            raise QueryShapeError(
                f"查询引用了实例中不存在的表 {node.table!r}"
            ) from exc

    if isinstance(node, Project):
        child = evaluate(node.child, instance)
        result = Bag()
        for row, multiplicity in child.bag.items():
            projected = tuple(row[index] for index in node.columns)
            result = result.add(projected, multiplicity)
        return Relation(
            columns=tuple(child.columns[i] for i in node.columns),
            bag=result,
        )

    if isinstance(node, EquiJoin):
        left = evaluate(node.left, instance)
        right = evaluate(node.right, instance)
        result = Bag()
        for left_row, left_count in left.bag.items():
            for right_row, right_count in right.bag.items():
                if join_predicate_matches(left_row, right_row, node.on):
                    result = result.add(
                        left_row + right_row, left_count * right_count
                    )
        return Relation(columns=left.columns + right.columns, bag=result)

    if isinstance(node, LeftOuterJoin):
        left = evaluate(node.left, instance)
        right = evaluate(node.right, instance)
        null_extension = (None,) * len(right.columns)
        result = Bag()
        for left_row, left_count in left.bag.items():
            matched = False
            for right_row, right_count in right.bag.items():
                if join_predicate_matches(left_row, right_row, node.on):
                    matched = True
                    result = result.add(
                        left_row + right_row, left_count * right_count
                    )
            if not matched:
                # 未匹配的左行保留，右列补 NULL；重数沿用左行重数。
                result = result.add(left_row + null_extension, left_count)
        return Relation(columns=left.columns + right.columns, bag=result)

    if isinstance(node, Distinct):
        child = evaluate(node.child, instance)
        # 每个不同行恰好一份；tuple 的相等/哈希把同位置 None 视作相等。
        return Relation(
            columns=child.columns,
            bag=Bag({row: 1 for row in child.bag.rows()}),
        )

    if isinstance(node, Union):
        left = evaluate(node.left, instance)
        right = evaluate(node.right, instance)
        if len(left.columns) != len(right.columns):
            raise QueryShapeError(
                f"Union 两侧输出元数不一致: {len(left.columns)} vs {len(right.columns)}"
            )
        return Relation(columns=left.columns, bag=left.bag.merge(right.bag))

    raise QueryShapeError(f"未知查询节点类型: {type(node)!r}")


def evaluate_on_vector(
    node: QueryNode, domain: QueryDomain, vector: tuple[int, ...]
) -> Relation:
    """便捷方法：按重数向量构造实例并求值。"""
    return evaluate(node, domain.build_instance(vector))
