"""把 :class:`DeletePlan` 渲染成人类可读的中文文本报告。"""

from __future__ import annotations

from .model import (
    DeletePlan,
    Infeasibility,
    MultiplicityRow,
)

_STATUS_TEXT = {
    "ok": "保持原样",
    "requested": "按请求精确减少",
    "over_reduced": "减少量超过请求",
    "deficit": "减少量不足请求",
    "side_effect": "未请求值被改变",
    "missing": "原视图中不存在",
}


def _fmt_value(value: tuple) -> str:
    return "(" + ", ".join(repr(v) for v in value) + ")"


def _fmt_key(key: tuple) -> str:
    return "(" + ", ".join(repr(v) for v in key) + ")"


def render_multiplicity_table(rows: tuple[MultiplicityRow, ...]) -> str:
    header = f"{'投影值':<24}{'原重数':>8}{'新重数':>8}{'请求消去':>10}  状态"
    lines = [header, "-" * len(header)]
    for row in rows:
        lines.append(
            f"{_fmt_value(row.value):<24}{row.old_multiplicity:>8}"
            f"{row.new_multiplicity:>8}{row.requested_elimination:>10}  "
            f"{_STATUS_TEXT.get(row.status, row.status)}"
        )
    return "\n".join(lines)


def render_plan(plan: DeletePlan) -> str:
    """渲染完整预演报告（可行方案或无解结论）。"""
    lines: list[str] = []
    if plan.feasible:
        lines.append("结论：可行")
        lines.append(f"最小总代价：{plan.total_cost}")
        lines.append(f"修改清单（共 {len(plan.deletions)} 条基表删除）：")
        if not plan.deletions:
            lines.append("  （空：无需删除任何基表行）")
        for item in plan.deletions:
            lines.append(
                f"  - 删除表 {item.table!r} 主键 {_fmt_key(item.key)}，"
                f"代价 {item.cost}，摧毁见证 {list(item.witnesses_destroyed)}"
            )
        lines.append("")
        lines.append("重算对照：")
        lines.append(render_multiplicity_table(plan.recomputed))
    else:
        lines.append("结论：无解")
        assert plan.infeasibility is not None
        lines.append(render_infeasibility(plan.infeasibility))
    return "\n".join(lines)


def render_infeasibility(infeasibility: Infeasibility) -> str:
    """渲染无解证据与最接近可行的尝试。"""
    lines: list[str] = ["无解原因代码：" + ", ".join(infeasibility.reason_codes), "证据："]
    if not infeasibility.evidence:
        lines.append("  （无单条见证级证据；任何满足请求的删除都会同时改变其他投影值）")
    for ev in infeasibility.evidence:
        lines.append(
            f"  - [{ev.reason}] 投影值 {_fmt_value(ev.projected_value)}"
            + (f"，见证 {ev.witness_id}" if ev.witness_id is not None else "")
        )
        lines.append(f"      {ev.detail}")
        for change in ev.forced_changes:
            lines.append(
                f"      必然波及：{_fmt_value(change.value)} 重数 "
                f"{change.old_multiplicity} -> {change.new_multiplicity}"
            )

    closest = infeasibility.closest_attempt
    lines.append("")
    lines.append("最接近可行的尝试：")
    if closest.selected:
        lines.append("  删除序列：" + ", ".join(_fmt_key(k) for k in closest.selected))
    else:
        lines.append("  删除序列：（空）")
    lines.append(f"  总代价：{closest.total_cost}")
    lines.append(f"  尚未消去的请求重数：{closest.remaining_deficit}")
    lines.append(f"  未请求值被改变的份数：{closest.side_effects}")
    if closest.differences:
        lines.append("  差异明细：")
        lines.append("    " + render_multiplicity_table(closest.differences).replace("\n", "\n    "))
    else:
        lines.append("  差异明细：（无）")
    return "\n".join(lines)
