"""不可变数据模型：基表、连接条件、投影、删除请求与预演结果。

所有结果对象均为冻结 dataclass，可哈希、可直接相等比较，并提供 ``to_dict``
便于序列化或在断言中检查。
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any, Mapping, Sequence

# 重算对照中每个投影值的状态。
STATUS_OK = "ok"                      # 保持原样（含本来就不存在的值）
STATUS_REQUESTED = "requested"        # 按请求精确减少
STATUS_OVER_REDUCED = "over_reduced"  # 实际减少量超过请求（无解时的最近尝试）
STATUS_DEFICIT = "deficit"            # 实际减少量不足请求（无解时的最近尝试）
STATUS_SIDE_EFFECT = "side_effect"    # 未请求的值被改变（无解时的最近尝试）
STATUS_MISSING = "missing"            # 请求的值在原视图中不存在


def _freeze(value: Any) -> Any:
    """递归把 list/dict 转成 tuple/冻结结构，使 dataclass 可哈希。"""
    if is_dataclass(value):
        return value
    if isinstance(value, Mapping):
        return tuple(sorted((k, _freeze(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


def _to_dict(value: Any) -> Any:
    if is_dataclass(value):
        return {f.name: _to_dict(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {k: _to_dict(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_dict(v) for v in value]
    return value


@dataclass(frozen=True)
class _Frozen:
    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class BaseTable(_Frozen):
    """一张基表。

    name: 表名（连接图中的节点标识）。
    rows: 行列表，每行是 ``列名 -> 列值`` 的字典；行可重复（包语义）。
    key_columns: 稳定主键列。主键组合在表内唯一，用于标识行与排序。
    """

    name: str
    rows: tuple[Mapping[str, Any], ...]
    key_columns: tuple[str, ...]

    def __init__(
        self,
        name: str,
        rows: Sequence[Mapping[str, Any]],
        key_columns: Sequence[str],
    ) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("表名必须是非空字符串")
        key_cols = tuple(key_columns)
        if not key_cols:
            raise ValueError(f"表 {name!r} 必须声明至少一个稳定主键列")
        frozen_rows = tuple(dict(r) for r in rows)
        seen: set[tuple[Any, ...]] = set()
        for idx, row in enumerate(frozen_rows):
            missing = [c for c in key_cols if c not in row]
            if missing:
                raise ValueError(
                    f"表 {name!r} 第 {idx} 行缺少主键列: {missing}"
                )
            key = tuple(row[c] for c in key_cols)
            try:
                hash(key)
            except TypeError as exc:  # pragma: no cover - 防御性分支
                raise ValueError(f"表 {name!r} 主键值不可哈希: {key!r}") from exc
            if key in seen:
                raise ValueError(f"表 {name!r} 主键重复: {key!r}")
            seen.add(key)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "rows", frozen_rows)
        object.__setattr__(self, "key_columns", key_cols)

    def row_key(self, row_index: int) -> tuple[Any, ...]:
        return tuple(self.rows[row_index][c] for c in self.key_columns)


@dataclass(frozen=True)
class JoinCondition(_Frozen):
    """等值连接条件 ``left_table.left_column == right_table.right_column``。"""

    left_table: str
    left_column: str
    right_table: str
    right_column: str


@dataclass(frozen=True)
class ProjectionColumn(_Frozen):
    """投影列：取 ``table.column``，在结果中命名为 ``alias``。"""

    table: str
    column: str
    alias: str


@dataclass(frozen=True)
class DeletableRow(_Frozen):
    """一行允许删除的基表行及其删除代价（代价须非负）。"""

    table: str
    key: tuple[Any, ...]
    cost: float

    def __init__(self, table: str, key: Sequence[Any], cost: float) -> None:
        if not isinstance(table, str) or not table:
            raise ValueError("DeletableRow 的表名必须是非空字符串")
        key_tuple = tuple(key)
        if not key_tuple:
            raise ValueError("DeletableRow 必须提供非空主键")
        if cost < 0:
            raise ValueError(f"删除代价必须非负，得到 {cost!r}")
        object.__setattr__(self, "table", table)
        object.__setattr__(self, "key", key_tuple)
        object.__setattr__(self, "cost", cost)

    @property
    def qualified_id(self) -> tuple[Any, ...]:
        """全局限定主键：表名在前，主键值在后。"""
        return (self.table, *self.key)


@dataclass(frozen=True)
class DeleteRequest(_Frozen):
    """用户请求：把投影值 ``value`` 的重数消去 ``eliminate`` 份。

    value 是按投影别名对齐的投影值元组。
    """

    value: tuple[Any, ...]
    eliminate: int

    def __init__(self, value: Sequence[Any], eliminate: int) -> None:
        value_tuple = _freeze(tuple(value))
        if eliminate <= 0:
            raise ValueError("请求消去的重数必须是正整数")
        try:
            hash(value_tuple)
        except TypeError as exc:
            raise ValueError(f"投影值必须可哈希: {value_tuple!r}") from exc
        object.__setattr__(self, "value", value_tuple)
        object.__setattr__(self, "eliminate", int(eliminate))


@dataclass(frozen=True)
class Witness(_Frozen):
    """一个连接见证：实际基表行（表名 -> 行号）组成的连接结果。"""

    witness_id: int
    rows: Mapping[str, int]
    projected_value: tuple[Any, ...]

    @property
    def frozen_rows(self) -> tuple[tuple[str, int], ...]:
        return tuple(sorted(self.rows.items()))


@dataclass(frozen=True)
class DeletionItem(_Frozen):
    """修改清单中的一条：删除某张表的某个主键行。"""

    table: str
    key: tuple[Any, ...]
    cost: float
    witnesses_destroyed: tuple[int, ...]


@dataclass(frozen=True)
class MultiplicityRow(_Frozen):
    """重算对照中的一行：某个投影值删除前后的重数。"""

    value: tuple[Any, ...]
    old_multiplicity: int
    new_multiplicity: int
    requested_elimination: int
    status: str


@dataclass(frozen=True)
class ClosestAttempt(_Frozen):
    """无解时最接近可行的尝试。

    selected: 尝试删除的可删行全局限定主键序列（字典序最小的一个）。
    differences: 与原视图相比仍存在的差异（MultiplicityRow 列表）。
    remaining_deficit: 各请求值尚未消去的重数之和。
    side_effects: 未请求值被改变的总份数。
    total_cost: 该尝试的总代价。
    """

    selected: tuple[tuple[Any, ...], ...]
    differences: tuple[MultiplicityRow, ...]
    remaining_deficit: int
    side_effects: int
    total_cost: float


@dataclass(frozen=True)
class InfeasibilityEvidence(_Frozen):
    """单条不可行证据。

    reason 取值：
      uncoverable_witness        —— 某见证不含任何可删行，永远无法消去；
      forced_side_effect         —— 消去该见证必然波及未请求投影值；
      request_exceeds_available  —— 请求消去量超过该值的现有重数；
      missing_requested_value    —— 请求的投影值在原视图中不存在。
    """

    reason: str
    projected_value: tuple[Any, ...]
    witness_id: int | None
    detail: str
    forced_changes: tuple[MultiplicityRow, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Infeasibility(_Frozen):
    """完整的无解结论及证据。"""

    reason_codes: tuple[str, ...]
    evidence: tuple[InfeasibilityEvidence, ...]
    closest_attempt: ClosestAttempt


@dataclass(frozen=True)
class DeletePlan(_Frozen):
    """预演结果。

    feasible 为 True 时：deletions 是修改清单，recomputed 是重算对照，
    total_cost 是最小总代价，witnesses 是全部连接见证。
    feasible 为 False 时：infeasibility 给出证据，deletions 为空。
    """

    feasible: bool
    deletions: tuple[DeletionItem, ...]
    total_cost: float
    recomputed: tuple[MultiplicityRow, ...]
    witnesses: tuple[Witness, ...]
    infeasibility: Infeasibility | None = None
