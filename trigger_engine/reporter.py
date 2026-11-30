"""文本报告渲染：最终表内容 + 带父子关系的实际执行记录。"""

from __future__ import annotations

from typing import Any, List, Mapping, Optional

from trigger_engine.records import (
    FAILED,
    FIRED,
    ROLLED_BACK,
    SKIPPED,
    UNDONE,
    ExecRecord,
    ExecutionResult,
)

_STATUS_TAG = {
    FIRED: "✓",
    SKIPPED: "○",
    UNDONE: "⊘",
    ROLLED_BACK: "↺",
    FAILED: "✗",
}

_KIND_TAG = {
    "statement": "语句",
    "row": "行",
    "trigger": "触发器",
}


def render_report(result: ExecutionResult, *, title: Optional[str] = None
                  ) -> str:
    """渲染完整报告：事务结局、最终表、父子执行记录树。"""
    lines: List[str] = []
    if title:
        lines.append(f"=== {title} ===")
    outcome = "提交" if result.outcome == "committed" else "中止回滚"
    lines.append(f"事务结局: {outcome}")
    if result.abort_message:
        lines.append(f"中止原因: {result.abort_message}")
    lines.append("")
    lines.append(_render_tables(result.final_tables))
    lines.append("")
    lines.append("实际执行记录（父子关系）:")
    lines.extend(_render_tree(result.records))
    return "\n".join(lines)


def _render_tables(tables: Mapping[str, Mapping[Any, Mapping[str, Any]]]
                   ) -> str:
    blocks = ["最终表内容:"]
    for table_name in sorted(tables):
        rows = tables[table_name]
        blocks.append(f"  表 {table_name}（{len(rows)} 行）")
        if not rows:
            blocks.append("    <空>")
            continue
        # 列顺序取所有行键的并集，主键风格列优先；值统一字符串化
        columns: List[str] = []
        for row in rows.values():
            for col in row:
                if col not in columns:
                    columns.append(col)
        header = "    " + " | ".join(columns)
        blocks.append(header)
        blocks.append("    " + "-+-".join("-" * len(c) for c in columns))
        for key in sorted(rows, key=lambda v: (type(v).__name__, v)):
            vals = [_stringify(rows[key].get(c, "")) for c in columns]
            blocks.append("    " + " | ".join(vals))
    return "\n".join(blocks)


def _render_tree(records: List[ExecRecord]) -> List[str]:
    lines: List[str] = []

    def walk(rec: ExecRecord, prefix: str) -> None:
        tag = _STATUS_TAG.get(rec.status, "?")
        kind = _KIND_TAG.get(rec.kind, rec.kind)
        line = f"{prefix}{tag} [#{rec.node_id} {kind}] {rec.name}"
        detail = _compact_detail(rec)
        if detail:
            line += f"  {detail}"
        lines.append(line)
        if rec.message and rec.status != FIRED:
            lines.append(f"{prefix}    └─ {rec.status}: {rec.message}")
        child_prefix = prefix + "    "
        for child in rec.children:
            walk(child, child_prefix)

    for rec in records:
        walk(rec, "  ")
    return lines


def _compact_detail(rec: ExecRecord) -> str:
    parts: List[str] = []
    detail = rec.detail
    if rec.kind == "statement":
        parts.append(
            f"{detail.get('op')} {detail.get('table')} "
            f"depth={detail.get('depth')} "
            f"applied={detail.get('applied_rows', '-')}"
        )
    elif rec.kind == "row":
        parts.append(f"key={detail.get('key')!r} depth={detail.get('depth')}")
        if detail.get("policy"):
            parts.append(f"policy={detail['policy']}")
    elif rec.kind == "trigger":
        parts.append(
            f"ordinal={detail.get('ordinal')} "
            f"{detail.get('timing')}/{detail.get('event')} "
            f"depth={detail.get('depth')}"
        )
        if detail.get("policy"):
            parts.append(f"policy={detail['policy']}")
    return " ".join(parts)


def _stringify(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)
