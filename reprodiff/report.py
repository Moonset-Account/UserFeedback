"""Human-readable rendering of :class:`~reprodiff.model.DiffReport`."""

from __future__ import annotations

from typing import Any

from .model import DiffReport, SemanticDiff

__all__ = ["render_text", "format_value"]


def format_value(value: Any, max_bytes: int = 24) -> str:
    if value is None:
        return "—"
    if isinstance(value, bytes):
        if len(value) <= max_bytes:
            return f"bytes({value.hex()})"
        return f"bytes({len(value)}B, {value[:max_bytes].hex()}...)"
    if isinstance(value, (set, frozenset)):
        return "{" + ", ".join(format_value(v, max_bytes) for v in sorted(value, key=repr)) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(format_value(v, max_bytes) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {format_value(v, max_bytes)}" for k, v in value.items()) + "}"
    return repr(value)


def _render_diff(index: int, diff: SemanticDiff) -> list[str]:
    lines = [f"  [{index}] {diff.kind}  ({diff.severity})"]
    lines.append(f"      路径: {diff.path_text}")
    lines.append(f"      说明: {diff.message}")
    if diff.left is not None or diff.right is not None:
        lines.append(f"      左值: {format_value(diff.left)}")
        lines.append(f"      右值: {format_value(diff.right)}")
    return lines


def render_text(report: DiffReport, limit: int | None = None) -> str:
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("可复现构建资源包语义比较报告")
    lines.append("=" * 72)
    left_label = report.left_label or "<left>"
    right_label = report.right_label or "<right>"
    lines.append(f"  左包: {left_label}")
    lines.append(f"  右包: {right_label}")
    lines.append("")

    if report.equivalent:
        lines.append("结论: 两份包语义等价 —— 差异仅来自许可噪声")
        lines.append("      （对齐填充字节、对象物理排布/重排、构建时间字段）。")
    else:
        lines.append(f"结论: 发现 {len(report.diffs)} 处语义差异，两份包并非仅存在许可噪声。")
        if report.first is not None:
            lines.append(f"第一处可从导出根到达的差异路径: {report.first.path_text}")
            lines.append(f"  类型: {report.first.kind}")
            lines.append(f"  说明: {report.first.message}")
    lines.append("")

    ignored_counts: dict[str, int] = {}
    for item in report.ignored:
        ignored_counts[item.kind] = ignored_counts.get(item.kind, 0) + 1
    if report.ignored:
        breakdown = ", ".join(f"{kind} x {count}" for kind, count in sorted(ignored_counts.items()))
        lines.append(f"已忽略的许可噪声字段: {len(report.ignored)} 个（{breakdown}）")
    else:
        lines.append("已忽略的许可噪声字段: 0 个")

    if report.cycles:
        lines.append(f"循环引用: 检测到 {len(report.cycles)} 条回边，遍历已安全终止：")
        for cycle in report.cycles:
            chain = " -> ".join(f"#{oid}" for oid in cycle.cycle)
            lines.append(f"  - 环 {chain}  (经路径 {cycle.path})")
    lines.append("")

    if report.diffs:
        shown = report.diffs if limit is None else report.diffs[:limit]
        lines.append("语义差异明细（按导出根遍历顺序）:")
        for index, diff in enumerate(shown, start=1):
            lines.extend(_render_diff(index, diff))
            lines.append("")
        if limit is not None and len(report.diffs) > limit:
            lines.append(f"  ... 其余 {len(report.diffs) - limit} 处差异使用 JSON 输出或 report.diffs 查看。")
            lines.append("")

    lines.append("=" * 72)
    return "\n".join(lines)
