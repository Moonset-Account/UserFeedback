"""查询树 AST：五类算子。

列引用一律使用**位置下标**（0-based，按算子输出列的拼接顺序），这对
“值 + 重数”的袋对照最精确、无歧义；:func:`schema_of` 可算出每个节点的
输出列名，:func:`query_from_dict` 同时接受列名下标或列名（列名无歧义时
解析为下标）。

算子语义（袋语义）：

* :class:`Scan` —— 读取某张基表的当前实例袋；同一表名在树中多次出现时
  每次都读到同一个 :class:`~bagquery.model.Relation`。
* :class:`Project` —— 按位置选列；袋投影保留并累加重数。
* :class:`EquiJoin` —— 若干等值条件的合取；任一侧为 NULL 时该条件按
  未知处理（``NULL = NULL`` 也不为真），不产生匹配；匹配行的重数相乘。
* :class:`LeftOuterJoin` —— 在内连接基础上，未匹配的左行以右侧全 NULL
   extension 保留（重数不变）。
* :class:`Distinct` —— 去重，每个不同行输出一份；元组中同位置的 NULL
  按相等处理（Python 元组哈希/相等天然满足）。
* :class:`Union` —— 袋并（SQL ``UNION ALL``），两侧重数相加；需要
  去重的并集写成 ``Distinct(Union(...))``。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bagquery.errors import QueryShapeError, SpecError

#: 所有查询节点的联合类型（仅用于注解）。
QueryNode = Any


@dataclass(frozen=True)
class Scan:
    """基表扫描节点。"""

    table: str


@dataclass(frozen=True)
class Project:
    """列投影：``columns`` 是子节点输出列的位置下标序列（可重复）。"""

    child: QueryNode
    columns: tuple[int, ...]


@dataclass(frozen=True)
class EquiJoin:
    """等值内连接。

    ``on`` 是 ``(left_column_index, right_column_index)`` 对的元组，
    所有条件以合取连接；空条件等价于笛卡尔积（题面输入一般至少一个条件）。
    """

    left: QueryNode
    right: QueryNode
    on: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class LeftOuterJoin:
    """左外连接：保留左表全部行，未匹配处右列补 NULL。"""

    left: QueryNode
    right: QueryNode
    on: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Distinct:
    """去重节点（同位置空值视作相等）。"""

    child: QueryNode


@dataclass(frozen=True)
class Union:
    """袋并节点（重数相加，要求两侧输出元数相同）。"""

    left: QueryNode
    right: QueryNode


_JOIN_TYPES = (EquiJoin, LeftOuterJoin)


def schema_of(node: QueryNode, domain: Any) -> tuple[str, ...]:
    """计算节点的输出列名模式（只依赖基表规格与树结构，不求值数据）。"""
    if isinstance(node, Scan):
        try:
            return domain.table(node.table).columns
        except SpecError as exc:
            raise QueryShapeError(str(exc)) from exc

    if isinstance(node, Project):
        child_schema = schema_of(node.child, domain)
        _check_indices(node.columns, len(child_schema), "Project.columns")
        return tuple(child_schema[i] for i in node.columns)

    if isinstance(node, _JOIN_TYPES):
        left_schema = schema_of(node.left, domain)
        right_schema = schema_of(node.right, domain)
        for pair in node.on:
            if len(pair) != 2:
                raise QueryShapeError(f"连接条件必须是 (左列, 右列) 对: {pair!r}")
            li, ri = pair
            _check_index(li, len(left_schema), "连接条件左列")
            _check_index(ri, len(right_schema), "连接条件右列")
        return left_schema + right_schema

    if isinstance(node, Distinct):
        return schema_of(node.child, domain)

    if isinstance(node, Union):
        left_schema = schema_of(node.left, domain)
        right_schema = schema_of(node.right, domain)
        if len(left_schema) != len(right_schema):
            raise QueryShapeError(
                f"Union 两侧输出元数不一致: {len(left_schema)} vs {len(right_schema)}"
            )
        return left_schema

    raise QueryShapeError(f"未知查询节点类型: {type(node)!r}")


def _check_indices(indices: tuple[int, ...], size: int, what: str) -> None:
    for index in indices:
        _check_index(index, size, what)


def _check_index(index: int, size: int, what: str) -> None:
    if isinstance(index, bool) or not isinstance(index, int):
        raise QueryShapeError(f"{what} 必须是整数下标，得到 {index!r}")
    if index < 0 or index >= size:
        raise QueryShapeError(f"{what} {index} 越界（输出列数 {size}）")


def _resolve_ref(ref: Any, schema: tuple[str, ...], what: str) -> int:
    """把列引用解析为位置下标：整数原样校验；字符串要求在模式中唯一。"""
    if isinstance(ref, bool):
        raise QueryShapeError(f"{what} 不能是布尔值: {ref!r}")
    if isinstance(ref, int):
        _check_index(ref, len(schema), what)
        return ref
    if isinstance(ref, str):
        matches = [i for i, name in enumerate(schema) if name == ref]
        if not matches:
            raise QueryShapeError(f"{what} 引用了不存在的列 {ref!r}；模式为 {schema!r}")
        if len(matches) > 1:
            raise QueryShapeError(
                f"{what} 的列名 {ref!r} 在模式 {schema!r} 中不唯一，"
                f"请改用位置下标 {matches}"
            )
        return matches[0]
    raise QueryShapeError(f"{what} 只接受整数下标或列名字符串，得到 {ref!r}")


_OP_ALIASES = {
    "scan": "scan",
    "table": "scan",
    "project": "project",
    "projection": "project",
    "join": "join",
    "equijoin": "join",
    "equi_join": "join",
    "eq_join": "join",
    "inner_join": "join",
    "left_join": "left_join",
    "left_outer_join": "left_join",
    "leftouterjoin": "left_join",
    "outer_left_join": "left_join",
    "distinct": "distinct",
    "dedup": "distinct",
    "union": "union",
    "union_all": "union",
}


def query_from_dict(data: dict[str, Any], domain: Any | None = None) -> QueryNode:
    """从 JSON 友好的字典构造查询树。

    列引用可以是整数位置下标，也可以是列名字符串（需要 ``domain`` 且
    在所在子节点输出模式中唯一）。示例见 README。
    """
    if not isinstance(data, dict):
        raise QueryShapeError(f"查询节点必须是字典，得到 {type(data)!r}")
    op = data.get("op") or data.get("type")
    if not isinstance(op, str):
        raise QueryShapeError(f"查询节点缺少字符串 op/type: {data!r}")
    kind = _OP_ALIASES.get(op.lower())
    if kind is None:
        raise QueryShapeError(f"未知算子 {op!r}；支持 {sorted(set(_OP_ALIASES))}")

    if kind == "scan":
        table = data.get("table") or data.get("name")
        if not isinstance(table, str) or not table:
            raise QueryShapeError(f"scan 节点需要 table 字符串: {data!r}")
        node: QueryNode = Scan(table)
        if domain is not None:
            schema_of(node, domain)  # 提前校验表存在
        return node

    if kind == "project":
        child = query_from_dict(data["child"], domain)
        raw_columns = data.get("columns", data.get("refs"))
        if not isinstance(raw_columns, (list, tuple)) or not raw_columns:
            raise QueryShapeError("project 节点需要非空 columns 列表")
        schema = schema_of(child, domain) if domain is not None else None
        columns: list[int] = []
        for ref in raw_columns:
            if schema is None:
                if not isinstance(ref, int) or isinstance(ref, bool):
                    raise QueryShapeError(
                        "未提供 domain 时 project.columns 只能使用整数下标"
                    )
                columns.append(ref)
            else:
                columns.append(_resolve_ref(ref, schema, "project.columns"))
        node = Project(child, tuple(columns))
        if domain is not None:
            schema_of(node, domain)
        return node

    if kind in ("join", "left_join"):
        left = query_from_dict(data["left"], domain)
        right = query_from_dict(data["right"], domain)
        raw_on = data.get("on", data.get("condition", ()))
        if isinstance(raw_on, dict):  # 允许 {"left_col": "right_col"} 形式
            raw_pairs = [list(pair) for pair in raw_on.items()]
        else:
            raw_pairs = list(raw_on)
        if not raw_pairs:
            raise QueryShapeError(
                f"{kind} 节点需要至少一个等值条件 on=[[左列, 右列], ...]"
            )
        left_schema = schema_of(left, domain) if domain is not None else None
        right_schema = schema_of(right, domain) if domain is not None else None
        on: list[tuple[int, int]] = []
        for pair in raw_pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise QueryShapeError(f"连接条件必须是二元组: {pair!r}")
            li, ri = pair
            if left_schema is None or right_schema is None:
                if not all(isinstance(x, int) and not isinstance(x, bool) for x in pair):
                    raise QueryShapeError("未提供 domain 时连接条件只能使用整数下标")
                on.append((li, ri))  # type: ignore[arg-type]
            else:
                on.append(
                    (
                        _resolve_ref(li, left_schema, "连接条件左列"),
                        _resolve_ref(ri, right_schema, "连接条件右列"),
                    )
                )
        node = (
            EquiJoin(left, right, tuple(on))
            if kind == "join"
            else LeftOuterJoin(left, right, tuple(on))
        )
        if domain is not None:
            schema_of(node, domain)
        return node

    if kind == "distinct":
        child = query_from_dict(data["child"], domain)
        node = Distinct(child)
        if domain is not None:
            schema_of(node, domain)
        return node

    if kind == "union":
        left = query_from_dict(data["left"], domain)
        right = query_from_dict(data["right"], domain)
        node = Union(left, right)
        if domain is not None:
            schema_of(node, domain)  # 校验元数一致
        return node

    raise QueryShapeError(f"未实现的算子 {op!r}")  # pragma: no cover
