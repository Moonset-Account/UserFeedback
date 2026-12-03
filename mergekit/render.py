"""Small human-readable rendering of a :class:`MergeReport` (for demos/logs)."""

from __future__ import annotations

from typing import Any

from .model import records_from_database
from .solver import MergeReport


def _fmt(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}={_fmt(v)}" for k, v in value.items()) + "}"
    return repr(value)


def _cell(value: Any) -> str:
    """Table-cell rendering: plain strings, explicit NULL, repr otherwise."""
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return value
    return repr(value)


def render_tables(records_by_table: dict[str, list[dict[str, Any]]]) -> str:
    lines: list[str] = []
    for table, records in records_by_table.items():
        lines.append(f"  表 {table}（{len(records)} 行）:")
        if not records:
            lines.append("    <空表>")
            continue
        columns = [k for k in records[0].keys() if k != "_rid"]
        header = ["_rid"] + columns
        lines.append("    | " + " | ".join(header) + " |")
        for rec in records:
            lines.append(
                "    | " + " | ".join(_cell(rec.get(col)) for col in header) + " |"
            )
    return "\n".join(lines)


def render_report(report: MergeReport) -> str:
    out: list[str] = []
    out.append("=" * 72)
    out.append("合并分析报告")
    out.append("=" * 72)
    out.append(f"冲突数量: {len(report.conflicts)}；枚举搭配数: {report.leaves_examined}")
    out.append(f"是否存在满足全库约束的组合: {'是' if report.feasible else '否'}")
    out.append("")

    if report.conflicts:
        out.append("待选项（冲突）:")
        for conflict in report.conflicts:
            out.append(f"  - [{conflict.id}] ({conflict.kind}) {conflict.title}")
            for opt in conflict.options:
                if conflict.kind == "column_value":
                    out.append(f"      * 选项 {opt.id} ({opt.source}): {_fmt(opt.value)}")
                elif opt.deleted:
                    out.append(f"      * 选项 {opt.id} ({opt.source}): 删除该行")
                else:
                    out.append(
                        f"      * 选项 {opt.id} ({opt.source}): 保留行 "
                        f"{_fmt(dict(opt.row_values or {}))}"
                    )
        out.append("")

    if report.feasible:
        out.append("每个冲突仍能延伸成完整可行库的取值:")
        for analysis in report.conflict_analyses:
            viable = [_cell(v) for v in analysis.viable_values]
            out.append(
                f"  - {analysis.conflict.id}: 可行取值 [{', '.join(viable) or '无'}] "
                f"[可行组合总数={analysis.feasible_combo_count}]"
            )
        out.append("")
        out.append(f"可行样表（共 {report.feasible_count} 组，每组都是同一版本发布的整库）:")
        for index, combo in enumerate(report.combinations):
            out.append(f"  --- 样表 #{index + 1}  assignment={combo.assignment}")
            out.append(render_tables(records_from_database(combo.database)))
    else:
        core = report.unsat_core
        out.append("无解：保留原基线快照，未发布合并版本。")
        if core is not None:
            out.append("")
            out.append("互不相容的约束与改动（unsat core）:")
            out.append(f"  摘要: {core.summary}")
            out.append("  最小约束核心:")
            for item in core.minimal_constraint_core:
                out.append(f"    * [{item.constraint_id}] {item.description}")
            if len(core.constraint_items) != len(core.minimal_constraint_core):
                out.append("  全部观测到的冲突约束:")
                for item in core.constraint_items:
                    marker = "核心" if item.in_minimal_core else "诊断"
                    out.append(
                        f"    * ({marker}, {item.violating_combinations} 种搭配) "
                        f"[{item.constraint_id}] {item.description}"
                    )
            out.append("  改动/待选项:")
            for change in core.change_items:
                out.append(f"    * [{change.change_id}] {change.description}")
            out.append("  代表性反例:")
            for evidence in core.evidence:
                out.append(f"    - assignment={evidence['assignment']}")
                for v in evidence["violations"]:
                    out.append(f"        violation {v['constraint_id']}: {v['message']}")
        out.append("")
        out.append("保留的原快照:")
        out.append(render_tables(records_from_database(report.retained_snapshot())))

    out.append("=" * 72)
    return "\n".join(out)
