"""不可变输入模型：主键表、增删改语句、行级触发器、脚本。

所有输入对象都是冻结 dataclass，只含普通数据（触发器函数无副作用、
不持有可变状态），因此同一份 :class:`Script` 可以被反复重放并产生
逐字节相同的结果。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, FrozenSet, Mapping, Optional, Sequence, Tuple

# 行操作类型
INSERT = "INSERT"
UPDATE = "UPDATE"
DELETE = "DELETE"

# 触发时机
BEFORE = "BEFORE"
AFTER = "AFTER"

_OP_TYPES = (INSERT, UPDATE, DELETE)
_TIMINGS = (BEFORE, AFTER)

# 触发器函数签名：(TriggerContext) -> None
TriggerFn = Callable[..., None]


@dataclass(frozen=True)
class TableSpec:
    """主键表定义。

    :param name: 表名
    :param columns: 列名序列；主键列自动加入列集合，放在最前
    :param key_column: 单列主键名，默认 ``"id"``
    """

    name: str
    columns: Tuple[str, ...]
    key_column: str = "id"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("表名必须是非空字符串")
        if not isinstance(self.columns, tuple):
            object.__setattr__(self, "columns", tuple(self.columns))
        cols = self.columns
        if self.key_column not in cols:
            object.__setattr__(
                self, "columns", (self.key_column,) + tuple(cols)
            )
        if len(set(self.columns)) != len(self.columns):
            raise ValueError(f"表 {self.name} 存在重复列名")
        if not all(isinstance(c, str) and c for c in self.columns):
            raise ValueError("列名必须是非空字符串")


class Schema:
    """表定义集合，按表名索引。"""

    def __init__(self, tables: Sequence[TableSpec]) -> None:
        seen: dict[str, TableSpec] = {}
        for spec in tables:
            if not isinstance(spec, TableSpec):
                raise TypeError("Schema 只接受 TableSpec")
            if spec.name in seen:
                raise ValueError(f"表 {spec.name} 重复定义")
            seen[spec.name] = spec
        self._tables = dict(seen)

    @property
    def table_names(self) -> Tuple[str, ...]:
        return tuple(self._tables)

    def get(self, table: str) -> TableSpec:
        if table not in self._tables:
            raise KeyError(f"未知表: {table}")
        return self._tables[table]

    def __contains__(self, table: object) -> bool:
        return table in self._tables

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Schema) and other._tables == self._tables

    def __repr__(self) -> str:
        return f"Schema({list(self._tables.values())!r})"


@dataclass(frozen=True)
class Statement:
    """一条只针对单表主键行的增 / 删 / 改语句。

    同一条语句可以携带多行（``rows``），按声明顺序逐行执行；
    每行都是独立的行级触发器触发单元。

    * INSERT 行：完整列值（必须含主键）
    * UPDATE 行：主键 + 待改列（``changes`` 语义，未列出的列保持不变）
    * DELETE 行：只需主键，用 ``{key_column: 值}`` 表达
    """

    op: str
    table: str
    rows: Tuple[Mapping[str, Any], ...]
    label: Optional[str] = None

    def __post_init__(self) -> None:
        if self.op not in _OP_TYPES:
            raise ValueError(f"不支持的操作类型: {self.op}")
        if not isinstance(self.table, str) or not self.table:
            raise ValueError("表名必须是非空字符串")
        if not isinstance(self.rows, tuple):
            object.__setattr__(self, "rows", tuple(self.rows))
        if not self.rows:
            raise ValueError("语句至少包含一行")
        for row in self.rows:
            if not isinstance(row, Mapping):
                raise TypeError("语句行必须是映射")
            if not row:
                raise ValueError("语句行不能为空")


def insert_row(table: str, *rows: Mapping[str, Any],
               label: Optional[str] = None) -> Statement:
    """构造插入语句（可一次多行）。"""
    return Statement(INSERT, table, tuple(rows), label)


def update_row(table: str, *rows: Mapping[str, Any],
               label: Optional[str] = None) -> Statement:
    """构造更新语句；每行含主键与待改列。"""
    return Statement(UPDATE, table, tuple(rows), label)


def delete_row(table: str, *rows: Mapping[str, Any],
               label: Optional[str] = None) -> Statement:
    """构造删除语句；每行至少含主键。"""
    return Statement(DELETE, table, tuple(rows), label)


@dataclass(frozen=True)
class Trigger:
    """行级触发器声明。

    :param ordinal: 稳定的声明序号，同表同事件同时机的触发器严格按
        序号升序执行；序号在整个 Schema 范围内必须唯一
    :param table: 挂载的表
    :param event: INSERT / UPDATE / DELETE
    :param timing: BEFORE / AFTER
    :param fn: 触发器函数 ``fn(ctx)``，可通过 ``ctx.exec(...)`` 发出
        子语句，或抛出 :class:`~trigger_engine.errors.RuleViolation`
    :param name: 可读名称（写入执行记录），缺省用序号生成
    :param when: 可选条件谓词 ``when(ctx) -> bool``，返回假值则跳过
        本触发器（跳过会记录为 skipped）；谓词读取的是当前工作视图
    """

    ordinal: int
    table: str
    event: str
    timing: str
    fn: TriggerFn
    name: Optional[str] = None
    when: Optional[Callable[[Any], bool]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.ordinal, int) or self.ordinal < 0:
            raise ValueError("ordinal 必须是非负整数")
        if self.event not in _OP_TYPES:
            raise ValueError(f"不支持的触发器事件: {self.event}")
        if self.timing not in _TIMINGS:
            raise ValueError(f"不支持的触发时机: {self.timing}")
        if not callable(self.fn):
            raise TypeError("触发器 fn 必须可调用")
        if self.when is not None and not callable(self.when):
            raise TypeError("when 必须可调用")
        if self.name is None:
            object.__setattr__(
                self,
                "name",
                f"T{self.ordinal}:{self.table}.{self.timing}_{self.event}",
            )


@dataclass(frozen=True)
class Script:
    """一次事务的完整可重放输入。

    :param schema: 表定义
    :param triggers: 触发器声明（内部会校验全局序号唯一并按序号排序）
    :param statements: 外层语句序列，按序执行
    :param initial_data: 表名 -> 初始行（主键 -> 列值映射）
    """

    schema: Schema
    triggers: Tuple[Trigger, ...]
    statements: Tuple[Statement, ...]
    initial_data: Mapping[str, Mapping[Any, Mapping[str, Any]]] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        if not isinstance(self.triggers, tuple):
            object.__setattr__(self, "triggers", tuple(self.triggers))
        if not isinstance(self.statements, tuple):
            object.__setattr__(self, "statements", tuple(self.statements))
        ordinals = [t.ordinal for t in self.triggers]
        if len(set(ordinals)) != len(ordinals):
            raise ValueError("触发器 ordinal 必须全局唯一")
        for trig in self.triggers:
            if trig.table not in self.schema:
                raise ValueError(
                    f"触发器 {trig.name} 挂载在未知表 {trig.table}"
                )
        # 提前按声明序号排好，执行期不再做任何不确定排序
        object.__setattr__(
            self, "triggers", tuple(sorted(self.triggers, key=lambda t: t.ordinal))
        )
        if not isinstance(self.initial_data, Mapping):
            raise TypeError("initial_data 必须是映射")
        self._validate_initial_data()

    def _validate_initial_data(self) -> None:
        """构造期校验初始数据：表存在、键一致、列名与列完整性。"""
        for table, rows in self.initial_data.items():
            spec = self.schema.get(table)  # 未知表抛 KeyError
            for key, row in rows.items():
                if not isinstance(row, Mapping):
                    raise TypeError(
                        f"初始数据 {table} 的行必须是映射"
                    )
                if row.get(spec.key_column) != key:
                    raise ValueError(
                        f"初始数据 {table} 的键 {key!r} 与行主键不一致"
                    )
                unknown = set(row) - set(spec.columns)
                if unknown:
                    raise ValueError(
                        f"初始数据 {table} 存在未知列: {sorted(unknown)}"
                    )
                missing = set(spec.columns) - set(row)
                if missing:
                    raise ValueError(
                        f"初始数据 {table} 键 {key!r} 缺少列: "
                        f"{sorted(missing)}"
                    )

    def triggers_for(self, table: str, event: str, timing: str
                     ) -> Tuple[Trigger, ...]:
        """返回某表某事件某时机下按声明序号排好的触发器。"""
        return tuple(
            t
            for t in self.triggers
            if t.table == table
            and t.event == event
            and t.timing == timing
        )

    @property
    def initial_tables(self) -> FrozenSet[str]:
        return frozenset(self.initial_data)
