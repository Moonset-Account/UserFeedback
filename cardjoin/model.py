"""离线基数校验库 cardjoin 的数据模型与公开结果类型。

题面语义（见 README）：

* 每张表给定总行数 ``total_rows``、每列的有限非空取值域 ``Column.values``、
  选定的单列/双列精确频数 ``Marginal``，以及至多 6 种允许出现的整行组合
  ``TableStats.allowed_rows``。
* 未列出的频数组合不受约束；``count=0`` 是显式零，必须成立。
* 可行表实例 = 在允许整行组合上分配的非负整数重数，满足总行数与全部频数等式。
* 普通等值联接跳过任一联接键为 NULL 的行；``JoinSpec.null_equal`` 逐列声明
  该列的 NULL 与 NULL 是否按相等处理。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence, Union

#: 可作为列取值/频数键的标量；``None`` 在本库中统一表示 SQL NULL。
Scalar = Optional[Union[str, int, float, bool]]

#: 题面规定的规模轮廓（库本身不强制拒绝超出轮廓的输入，只在枚举爆炸时保护）。
PROFILE_MAX_ROWS = 9
PROFILE_MAX_VALUES_PER_COLUMN = 3
PROFILE_MAX_ALLOWED_ROWS = 6

#: 枚举重数向量数量的安全上限；题面轮廓下最大为 C(9+6-1, 6-1) = 2002。
MAX_COMPOSITION_VECTORS = 200_000


class CardJoinError(Exception):
    """cardjoin 所有错误的基类。"""


class SpecError(CardJoinError):
    """输入规格本身不合法（未知列、键值越域、 arity 错误等）。"""


class ScaleLimitError(CardJoinError):
    """输入规模超出离线枚举可安全处理的范围。"""


class InfeasibleStatsError(CardJoinError):
    """某一侧表的统计频数不存在任何可行的整表实例。

    属性:
        side: ``"left"`` 或 ``"right"``，指明哪侧统计无可行实例。
        report: 该侧的 :class:`~cardjoin.engine.FeasibilityReport`。
    """

    def __init__(self, side: str, report: Any) -> None:
        self.side = side
        self.report = report
        side_cn = "左侧" if side == "left" else "右侧"
        core = getattr(report, "unsat_core", ())
        core_desc = "；".join(_marginal_brief(m) for m in core) if core else "全部约束"
        super().__init__(
            f"{side_cn}表统计无可行实例（表名={getattr(report.stats, 'name', '?')!r}）。"
            f" 无法同时满足的约束核: {core_desc}"
        )


def _marginal_brief(m: "Marginal") -> str:
    cols = ",".join(m.columns)
    key = ",".join("NULL" if k is None else repr(k) for k in m.key)
    return f"({cols})=({key}) 精确 {m.count} 行"


@dataclass(frozen=True)
class Column:
    """一列的有限取值域。

    ``values`` 只放非 NULL 的有限取值（题面要求每列至多 3 种）；NULL 不放进
    取值域，而是通过 ``allowed_rows`` 中的 ``None`` 或频数键中的 ``None`` 出现。
    """

    name: str
    values: tuple[Scalar, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", str(self.name))
        object.__setattr__(self, "values", tuple(self.values))

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Column":
        return cls(name=d["name"], values=tuple(d.get("values", ())))

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "values": list(self.values)}


@dataclass(frozen=True)
class Marginal:
    """一条选定的精确频数约束。

    ``columns`` 长度为 1（单列频数）或 2（双列频数），两列必须不同；
    ``key`` 与 ``columns`` 对齐，坐标为 ``None`` 表示该列的 NULL 桶；
    ``count`` 是该键组合在整张表中必须恰好出现的行数（0 即显式零）。
    """

    columns: tuple[str, ...]
    key: tuple[Scalar, ...]
    count: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", tuple(self.columns))
        object.__setattr__(self, "key", tuple(self.key))
        if isinstance(self.count, bool) or not isinstance(self.count, int):
            raise SpecError(f"频数 count 必须是非负整数，得到 {self.count!r}")
        if self.count < 0:
            raise SpecError(f"频数 count 不能为负: {self.count}")
        if len(self.columns) not in (1, 2):
            raise SpecError(f"Marginal 只支持单列或双列频数，得到 {self.columns!r}")
        if len(set(self.columns)) != len(self.columns):
            raise SpecError(f"双列频数的两列必须不同: {self.columns!r}")
        if len(self.key) != len(self.columns):
            raise SpecError(
                f"频数键 {self.key!r} 与列 {self.columns!r} 长度不一致"
            )

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Marginal":
        return cls(
            columns=tuple(d["columns"]),
            key=tuple(d["key"]),
            count=int(d["count"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": list(self.columns),
            "key": [None if k is None else k for k in self.key],
            "count": self.count,
        }


@dataclass(frozen=True)
class TableStats:
    """一张表的离线统计画像。

    ``allowed_rows`` 是题面给定的至多 6 种“允许出现的整行组合”，每个元素是与
    ``columns`` 对齐的元组（也可用 :meth:`from_dict` 传按列名组织的字典行）。
    库只在这些组合上装配重数；未列入的整行组合不属于本次校验的组装宇宙。
    """

    name: str
    total_rows: int
    columns: tuple[Column, ...]
    allowed_rows: tuple[tuple[Scalar, ...], ...]
    marginals: tuple[Marginal, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", str(self.name))
        object.__setattr__(self, "columns", tuple(self.columns))
        object.__setattr__(self, "allowed_rows", tuple(row for row in self.allowed_rows))
        object.__setattr__(self, "marginals", tuple(self.marginals))

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns)

    def column_map(self) -> dict[str, Column]:
        return {c.name: c for c in self.columns}

    def row_dicts(self) -> tuple[dict[str, Scalar], ...]:
        names = self.column_names
        return tuple(dict(zip(names, row)) for row in self.allowed_rows)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "TableStats":
        columns = tuple(Column.from_dict(c) for c in d["columns"])
        names = tuple(c.name for c in columns)
        raw_rows = d.get("allowed_rows", ()) or ()
        rows: list[tuple[Scalar, ...]] = []
        for raw in raw_rows:
            if isinstance(raw, Mapping):
                rows.append(tuple(raw.get(name) for name in names))
            else:
                rows.append(tuple(raw))
        marginals = tuple(Marginal.from_dict(m) for m in d.get("marginals", ()) or ())
        total = d["total_rows"]
        if isinstance(total, bool) or not isinstance(total, int):
            raise SpecError(f"total_rows 必须是整数，得到 {total!r}")
        return cls(
            name=d.get("name", "table"),
            total_rows=total,
            columns=columns,
            allowed_rows=tuple(rows),
            marginals=marginals,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "total_rows": self.total_rows,
            "columns": [c.to_dict() for c in self.columns],
            "allowed_rows": [list(r) for r in self.allowed_rows],
            "marginals": [m.to_dict() for m in self.marginals],
        }


#: 过滤谓词支持的算子。
PREDICATE_OPS = (
    "eq", "ne", "lt", "le", "gt", "ge",
    "in", "not_in", "is_null", "is_not_null",
)
_ORDER_OPS = {"lt", "le", "gt", "ge"}
_MEMBER_OPS = {"in", "not_in"}
_NULL_OPS = {"is_null", "is_not_null"}


@dataclass(frozen=True)
class Predicate:
    """单侧过滤条件；多个 :class:`Predicate` 之间按 AND 组合。

    语义是纯内存布尔判定（非完整 SQL 三值逻辑）：

    * ``eq`` / ``ne`` 直接使用 Python 相等性（因此 ``eq`` 的值为 ``None`` 时
      等价于匹配 NULL；要明确过滤 NULL 请用 ``is_null`` / ``is_not_null``）；
    * 排序算子遇到任一 ``None`` 坐标时判定为 False（不抛异常）；
    * ``in`` / ``not_in`` 的 ``value`` 必须是序列；
    * ``is_null`` / ``is_not_null`` 不需要 ``value``。
    """

    column: str
    op: str
    value: Any = None

    def __post_init__(self) -> None:
        if self.op not in PREDICATE_OPS:
            raise SpecError(
                f"不支持的过滤算子 {self.op!r}，可选: {', '.join(PREDICATE_OPS)}"
            )

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Predicate":
        return cls(column=d["column"], op=d["op"], value=d.get("value"))

    def matches(self, row: Mapping[str, Scalar]) -> bool:
        v = row[self.column]
        op = self.op
        if op == "eq":
            return v == self.value
        if op == "ne":
            return v != self.value
        if op in _ORDER_OPS:
            if v is None or self.value is None:
                return False
            try:
                if op == "lt":
                    return v < self.value
                if op == "le":
                    return v <= self.value
                if op == "gt":
                    return v > self.value
                return v >= self.value
            except TypeError:
                return False
        if op in _MEMBER_OPS:
            return (v in self.value) if op == "in" else (v not in self.value)
        if op == "is_null":
            return v is None
        if op == "is_not_null":
            return v is not None
        raise SpecError(f"未实现的算子 {op!r}")  # pragma: no cover

    def to_dict(self) -> dict[str, Any]:
        return {"column": self.column, "op": self.op, "value": self.value}


@dataclass(frozen=True)
class JoinSpec:
    """等值联接规格。

    ``left_columns`` 与 ``right_columns`` 按位置一一对应（题面为三列）。
    ``null_equal[j]`` 声明第 j 对联接列上 NULL 是否可与 NULL 相等：
    缺省全部为 ``False``，即普通等值联接——任一侧联接键含 NULL 的行不参与联接。
    """

    left_columns: tuple[str, ...]
    right_columns: tuple[str, ...]
    null_equal: tuple[bool, ...] = ()

    def __post_init__(self) -> None:
        lc = tuple(self.left_columns)
        rc = tuple(self.right_columns)
        ne = tuple(self.null_equal)
        if not lc or not rc:
            raise SpecError("联接列不能为空")
        if len(lc) != len(rc):
            raise SpecError(
                f"左右联接列数量不一致: {len(lc)} vs {len(rc)}"
            )
        if not ne:
            ne = (False,) * len(lc)
        if len(ne) != len(lc):
            raise SpecError(
                f"null_equal 长度 {len(ne)} 与联接列数 {len(lc)} 不一致"
            )
        for flag in ne:
            if not isinstance(flag, bool):
                raise SpecError("null_equal 的每个元素必须是 bool")
        object.__setattr__(self, "left_columns", lc)
        object.__setattr__(self, "right_columns", rc)
        object.__setattr__(self, "null_equal", ne)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "JoinSpec":
        return cls(
            left_columns=tuple(d["left_columns"]),
            right_columns=tuple(d["right_columns"]),
            null_equal=tuple(d.get("null_equal", ()) or ()),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "left_columns": list(self.left_columns),
            "right_columns": list(self.right_columns),
            "null_equal": list(self.null_equal),
        }


@dataclass(frozen=True)
class JoinRequest:
    """一次基数校验的完整请求：两张表 + 联接规格 + 双侧过滤。"""

    left: TableStats
    right: TableStats
    join: JoinSpec
    left_filters: tuple[Predicate, ...] = ()
    right_filters: tuple[Predicate, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "left_filters", tuple(self.left_filters))
        object.__setattr__(self, "right_filters", tuple(self.right_filters))

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "JoinRequest":
        return cls(
            left=TableStats.from_dict(d["left"]),
            right=TableStats.from_dict(d["right"]),
            join=JoinSpec.from_dict(d["join"]),
            left_filters=tuple(Predicate.from_dict(p) for p in d.get("left_filters", ()) or ()),
            right_filters=tuple(Predicate.from_dict(p) for p in d.get("right_filters", ()) or ()),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "left": self.left.to_dict(),
            "right": self.right.to_dict(),
            "join": self.join.to_dict(),
            "left_filters": [p.to_dict() for p in self.left_filters],
            "right_filters": [p.to_dict() for p in self.right_filters],
        }


# ---------------------------------------------------------------------------
# 结果类型
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SampleRow:
    """样表中的一行及其重数（该整行组合在实例中出现的次数）。"""

    values: tuple[Scalar, ...]
    multiplicity: int

    def expanded(self) -> list[tuple[Scalar, ...]]:
        return [tuple(self.values) for _ in range(self.multiplicity)]

    def to_dict(self) -> dict[str, Any]:
        return {"values": list(self.values), "multiplicity": self.multiplicity}


@dataclass(frozen=True)
class SampleTable:
    """带重数的具体样表（一个可行的整表实例）。"""

    side: str  # "left" | "right"
    table_name: str
    columns: tuple[str, ...]
    rows: tuple[SampleRow, ...]
    total_rows: int

    def row_dicts(self) -> list[dict[str, Scalar]]:
        out: list[dict[str, Scalar]] = []
        for sr in self.rows:
            for _ in range(sr.multiplicity):
                out.append(dict(zip(self.columns, sr.values)))
        return out

    def expanded_rows(self) -> list[tuple[Scalar, ...]]:
        out: list[tuple[Scalar, ...]] = []
        for sr in self.rows:
            out.extend(sr.expanded())
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "table_name": self.table_name,
            "columns": list(self.columns),
            "total_rows": self.total_rows,
            "rows": [r.to_dict() for r in self.rows],
            "expanded": [list(r) for r in self.expanded_rows()],
        }


@dataclass(frozen=True)
class JoinGroup:
    """极值端点上某个联接键组的实际联接贡献。"""

    key: tuple[Scalar, ...]
    left_count: int
    right_count: int
    result_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": [None if k is None else k for k in self.key],
            "left_count": self.left_count,
            "right_count": self.right_count,
            "result_count": self.result_count,
        }


@dataclass(frozen=True)
class Endpoint:
    """最小或最大端点：达到该极值的一对样表及其联接明细。"""

    kind: str  # "min" | "max"
    join_rows: int
    left_sample: SampleTable
    right_sample: SampleTable
    groups: tuple[JoinGroup, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "join_rows": self.join_rows,
            "left_sample": self.left_sample.to_dict(),
            "right_sample": self.right_sample.to_dict(),
            "join_groups": [g.to_dict() for g in self.groups],
        }


@dataclass(frozen=True)
class JoinResult:
    """一次联接基数校验的完整结果。"""

    min_rows: int
    max_rows: int
    minimum: Endpoint
    maximum: Endpoint
    left_solution_count: int
    right_solution_count: int
    left_signature_count: int
    right_signature_count: int
    evaluated_signature_pairs: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_rows": self.min_rows,
            "max_rows": self.max_rows,
            "left_solution_count": self.left_solution_count,
            "right_solution_count": self.right_solution_count,
            "left_signature_count": self.left_signature_count,
            "right_signature_count": self.right_signature_count,
            "evaluated_signature_pairs": self.evaluated_signature_pairs,
            "minimum": self.minimum.to_dict(),
            "maximum": self.maximum.to_dict(),
        }

    def json(self, indent: Optional[int] = 2, ensure_ascii: bool = False) -> str:
        import json

        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=ensure_ascii, default=str)
