"""查询树等价性对照与最小反例搜索。

搜索次序严格按题面：

1. 枚举输入域的全部重数向量，次序键为
   ``(基表总行数 sum(k_i), 重数向量按候选顺序的字典序)``；
2. 若启用约束（默认），跳过违反可空/唯一约束的向量——约束界定了
   “约定输入范围”；可空列在 :class:`~bagquery.model.TableSpec`
   构造时校验，唯一约束在向量级别判定（含空键允许多行）；
3. 每个合法向量只构造一次实例，两棵树在同一实例上求值并比较袋；
4. 返回第一个不一致向量——它就是 ``(总行数, 向量)`` 字典序最小的反例；
5. 若全部合法向量都一致，返回等价结论与完整检查边界。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from bagquery.ast import QueryNode, schema_of
from bagquery.evaluate import evaluate
from bagquery.model import (
    DiffEntry,
    Instance,
    QueryDomain,
    Row,
    TableSpec,
    row_sort_key,
)

ORDER_DESCRIPTION = "基表总行数 ASC，同总行数内按给定候选顺序的重数向量字典序 ASC"


@dataclass(frozen=True)
class TableBoundary:
    """单张基表的输入边界描述。"""

    name: str
    columns: tuple[str, ...]
    nullable: tuple[str, ...]
    unique_keys: tuple[tuple[str, ...], ...]
    candidates: tuple[Row, ...]
    caps: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "columns": list(self.columns),
            "nullable": list(self.nullable),
            "unique_keys": [list(key) for key in self.unique_keys],
            "candidates": [list(row) for row in self.candidates],
            "max_multiplicities": list(self.caps),
        }

    def describe(self) -> str:
        lines = [
            f"  表 {self.name}: 列 {list(self.columns)}"
            + (f"，可空列 {list(self.nullable)}" if self.nullable else "，无可空列")
        ]
        cand_parts = [
            f"{list(row)}×上限{cap}" for row, cap in zip(self.candidates, self.caps)
        ]
        lines.append(f"    候选元组(按给定顺序): {'; '.join(cand_parts)}")
        if self.unique_keys:
            keys = ", ".join(str(list(key)) for key in self.unique_keys)
            lines.append(f"    唯一约束: {keys}（键含 NULL 的行不参与冲突）")
        else:
            lines.append("    唯一约束: 无")
        return "\n".join(lines)


@dataclass(frozen=True)
class BoundaryInfo:
    """一次对照所覆盖的完整输入边界与枚举计数。"""

    tables: tuple[TableBoundary, ...]
    slot_labels: tuple[str, ...]
    raw_vector_count: int
    valid_vector_count: int
    constraint_filtered_count: int
    evaluated_vector_count: int
    enforce_constraints: bool = True
    ordering: str = ORDER_DESCRIPTION

    def to_dict(self) -> dict[str, Any]:
        return {
            "tables": [table.to_dict() for table in self.tables],
            "slot_order": list(self.slot_labels),
            "ordering": self.ordering,
            "raw_vector_count": self.raw_vector_count,
            "valid_vector_count": self.valid_vector_count,
            "constraint_filtered_count": self.constraint_filtered_count,
            "evaluated_vector_count": self.evaluated_vector_count,
            "enforce_constraints": self.enforce_constraints,
        }

    def describe(self) -> str:
        lines = [
            "完整检查输入边界：",
            f"  表数量: {len(self.tables)}（上限 3）；候选槽位总数: "
            f"{len(self.slot_labels)}（每表上限 4 个候选）",
            f"  重数向量槽位顺序: {list(self.slot_labels)}",
            f"  枚举次序: {self.ordering}",
            f"  原始重数向量数 Π(cap_i+1): {self.raw_vector_count}",
        ]
        for table in self.tables:
            lines.append(table.describe())
        if self.enforce_constraints:
            lines.append(
                f"  因唯一约束被排除的向量: {self.constraint_filtered_count}；"
                f"实际纳入对照的合法向量: {self.valid_vector_count}"
            )
        else:
            lines.append("  未启用约束过滤，全部原始向量均纳入对照")
        lines.append(f"  实际求值比较的向量数: {self.evaluated_vector_count}")
        lines.append(
            "  语义约定: 连接空值按未知（NULL=NULL 不匹配）；"
            "DISTINCT 同位置空值相等；唯一约束允许多行含空键。"
        )
        return "\n".join(lines)


@dataclass(frozen=True)
class Counterexample:
    """最小反例：触发差异的重数向量、实例与两侧输出重数差。"""

    vector: tuple[int, ...]
    total_base_rows: int
    vector_label: str
    instance: Instance
    diff: tuple[DiffEntry, ...]
    q1_bag: Any = field(repr=False, default=None)
    q2_bag: Any = field(repr=False, default=None)

    def instance_view(self) -> dict[str, list[dict[str, Any]]]:
        """JSON 友好的实例视图：每张表的 ``(行, 实际重数)`` 列表。"""
        view: dict[str, list[dict[str, Any]]] = {}
        for table_name, relation in self.instance.items():
            view[table_name] = [
                {"row": list(row), "multiplicity": multiplicity}
                for row, multiplicity in sorted(
                    relation.bag.items(),
                    key=lambda item: row_sort_key(item[0]),
                )
            ]
        return view

    def output_view(self, bag: Any) -> list[list[Any]]:
        return [
            [list(row), count]
            for row, count in sorted(bag.items(), key=lambda item: row_sort_key(item[0]))
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "vector": list(self.vector),
            "total_base_rows": self.total_base_rows,
            "vector_label": self.vector_label,
            "instance": self.instance_view(),
            "q1_output": self.output_view(self.q1_bag),
            "q2_output": self.output_view(self.q2_bag),
            "multiplicity_diff": [entry.to_dict() for entry in self.diff],
        }

    def describe(self) -> str:
        lines = [
            "发现差异（最小反例）：",
            f"  重数向量: {self.vector_label} = {list(self.vector)}",
            f"  基表总行数: {self.total_base_rows}",
            "  两侧输出重数差 (q1 为第一棵树, q2 为第二棵树):",
        ]
        for entry in self.diff:
            lines.append(
                f"    行 {list(entry.row)}: q1={entry.q1_count}, "
                f"q2={entry.q2_count}, delta={entry.delta:+d}"
            )
        return "\n".join(lines)


@dataclass(frozen=True)
class EquivalenceReport:
    """对照结论：是否等价、边界信息，以及（若有）最小反例。"""

    equivalent: bool
    boundary: BoundaryInfo
    counterexample: Counterexample | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "equivalent": self.equivalent,
            "boundary": self.boundary.to_dict(),
            "counterexample": (
                self.counterexample.to_dict() if self.counterexample else None
            ),
        }

    def to_json(self, indent: int | None = 2, ensure_ascii: bool = False) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=ensure_ascii, indent=indent)

    def describe(self) -> str:
        parts = [self.boundary.describe(), ""]
        if self.equivalent:
            parts.append(
                f"结论: 在上述全部 {self.boundary.valid_vector_count} 个合法输入实例上，"
                "两棵查询树的袋输出完全一致，约定输入范围内等价。"
            )
        else:
            assert self.counterexample is not None
            parts.append("结论: 两棵查询树在约定输入范围内不等价。")
            parts.append(self.counterexample.describe())
        return "\n".join(parts)


def _table_boundary(table: TableSpec) -> TableBoundary:
    return TableBoundary(
        name=table.name,
        columns=table.columns,
        nullable=tuple(sorted(table.nullable, key=lambda c: table.columns.index(c))),
        unique_keys=table.unique_keys,
        candidates=table.candidates,
        caps=table.caps,
    )


def check_equivalence(
    domain: QueryDomain,
    q1: QueryNode,
    q2: QueryNode,
    *,
    enforce_constraints: bool = True,
) -> EquivalenceReport:
    """在 ``domain`` 的约定输入范围内对照两棵查询树。

    :param domain: 共享基表输入域（表/候选/上限/可空/唯一约束）。
    :param q1: 第一棵查询树（“规则一”）。
    :param q2: 第二棵查询树（“规则二”）。
    :param enforce_constraints: 是否把违反唯一约束的向量排除出检查范围
        （默认 True，即题面约定的合法实例范围）；False 时枚举全部向量，
        仅用于无约束口径的对照。
    :returns: :class:`EquivalenceReport`；有差异时
        ``report.counterexample`` 为按题面次序选出的最小反例。
    """
    # 提前做一次树形状/模式校验，给出清晰错误而不是求值时下标异常。
    schema_of(q1, domain)
    schema_of(q2, domain)

    ordered_vectors = list(domain.iter_vectors())
    raw_count = len(ordered_vectors)
    if raw_count != domain.raw_vector_count():  # 防御性一致性检查
        raise RuntimeError("向量枚举数量与 raw_vector_count 不一致")

    if enforce_constraints:
        valid_vectors = [
            vector
            for vector in ordered_vectors
            if not domain.constraint_problems_for_vector(vector)
        ]
        filtered_count = raw_count - len(valid_vectors)
    else:
        valid_vectors = ordered_vectors
        filtered_count = 0

    evaluated = 0
    counterexample: Counterexample | None = None

    for vector in valid_vectors:
        evaluated += 1
        instance = domain.build_instance(vector)
        output1 = evaluate(q1, instance)
        output2 = evaluate(q2, instance)
        if output1.bag != output2.bag:
            diff = output1.bag.diff(output2.bag)
            counterexample = Counterexample(
                vector=vector,
                total_base_rows=sum(vector),
                vector_label=domain.vector_label(vector),
                instance=instance,
                diff=diff,
                q1_bag=output1.bag,
                q2_bag=output2.bag,
            )
            break

    boundary = BoundaryInfo(
        tables=tuple(_table_boundary(table) for table in domain.tables),
        slot_labels=domain.slot_labels,
        raw_vector_count=raw_count,
        valid_vector_count=len(valid_vectors),
        constraint_filtered_count=filtered_count,
        evaluated_vector_count=evaluated,
        enforce_constraints=enforce_constraints,
    )

    return EquivalenceReport(
        equivalent=counterexample is None,
        boundary=boundary,
        counterexample=counterexample,
    )


def find_counterexample(
    domain: QueryDomain,
    q1: QueryNode,
    q2: QueryNode,
    *,
    enforce_constraints: bool = True,
) -> Counterexample | None:
    """:func:`check_equivalence` 的便捷包装，只返回最小反例（无差异为 None）。"""
    return check_equivalence(
        domain, q1, q2, enforce_constraints=enforce_constraints
    ).counterexample
