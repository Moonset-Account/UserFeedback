"""Human-readable rendering of :class:`~recovery_drill.planner.DrillPlan`."""

from __future__ import annotations

from .planner import DrillPlan, RosterPlan, ScenarioPlan


def _format_assignment(plan_like: RosterPlan | ScenarioPlan) -> list[str]:
    lines = []
    for assignment in plan_like.slot_assignments:
        slot = assignment.slot
        who = assignment.guardian_id or "（空缺）"
        lines.append(f"    - {slot.slot_id:<16} -> {who}")
    return lines


def format_roster(roster: RosterPlan) -> str:
    lines = [
        "== 待命名单（最低总维护成本） ==",
        f"  名单成员: {', '.join(roster.roster_ids)}",
        f"  总维护成本: {roster.total_maintenance_cost}",
        "  名义状态下的位置安排:",
    ]
    lines.extend(_format_assignment(roster))
    return "\n".join(lines)


def format_scenario(result: ScenarioPlan) -> str:
    status = "可行（全部位置已覆盖）" if result.feasible else (
        f"不可行：最大可填 {result.max_fillable}/{result.total_positions} 个位置"
    )
    lines = [
        f"== 失联情景 {result.scenario_id} =="
        + (f"（{result.label}）" if result.label else ""),
        f"  结论: {status}",
        f"  候选名单: {', '.join(result.pool_guardian_ids) or '（空）'}",
        f"  名单中失联: {', '.join(result.unavailable_guardian_ids) or '无'}",
    ]
    if result.ignored_member_ids:
        lines.append(
            f"  失联集合中的非监护人成员(不影响作证): "
            f"{', '.join(result.ignored_member_ids)}"
        )
    lines.append("  具体安排:")
    lines.extend(_format_assignment(result))
    return "\n".join(lines)


def format_drill_plan(plan: DrillPlan) -> str:
    parts = [
        f"演练规划报告: {plan.request_name or '(未命名)'}",
        "",
        format_roster(plan.roster),
        "",
    ]
    for scenario in plan.scenarios:
        parts.append(format_scenario(scenario))
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"
