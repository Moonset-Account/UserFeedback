"""Result objects and human-readable report rendering."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from .numerics import fmt


def _jsonable(value: Any) -> Any:
    if isinstance(value, Fraction):
        return float(value)
    if isinstance(value, (tuple, list)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if hasattr(value, "__dataclass_fields__"):
        return {k: _jsonable(v) for k, v in value.__dict__.items()}
    return value


@dataclass
class SegmentTrace:
    t: int
    node_id: int
    branch_label: str
    action_u: int
    action_kind: str  # "charge" | "discharge" | "idle"
    soc_start: int
    soc_end: int
    grid_draw: Fraction
    energy_cost: Fraction
    window_average: Fraction
    window_indices: tuple[int, ...]
    peak_demand_mean: Fraction
    scenario_cap: Fraction | None
    floor_required: int | None


@dataclass
class ScenarioResult:
    scenario_id: str
    kind: str
    feasible: bool
    traces: list[SegmentTrace]
    grid_draws: list[Fraction]
    soc_at_end: list[int]
    energy_cost: Fraction
    demand_peak_mean: Fraction  # max 3-segment mean energy per segment
    demand_peak_power_kw: Fraction
    demand_charge: Fraction
    total_bill: Fraction
    peak_window_end: int
    violations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "kind": self.kind,
            "feasible": self.feasible,
            "energy_cost": float(self.energy_cost),
            "demand_peak_mean": float(self.demand_peak_mean),
            "demand_peak_power_kw": float(self.demand_peak_power_kw),
            "demand_charge": float(self.demand_charge),
            "total_bill": float(self.total_bill),
            "peak_window_end": self.peak_window_end,
            "grid_draws": [float(g) for g in self.grid_draws],
            "soc_at_end": list(self.soc_at_end),
            "violations": list(self.violations),
            "segments": [
                {
                    "t": tr.t,
                    "node_id": tr.node_id,
                    "branch": tr.branch_label,
                    "action_u": tr.action_u,
                    "action_kind": tr.action_kind,
                    "soc_start": tr.soc_start,
                    "soc_end": tr.soc_end,
                    "grid_draw": float(tr.grid_draw),
                    "energy_cost": float(tr.energy_cost),
                    "window_average": float(tr.window_average),
                    "peak_demand_mean": float(tr.peak_demand_mean),
                    "scenario_cap": float(tr.scenario_cap) if tr.scenario_cap is not None else None,
                    "floor_required": tr.floor_required,
                }
                for tr in self.traces
            ],
        }


@dataclass
class ActionRow:
    """One row of the notification-branched action table."""

    t: int
    node_id: int
    branch_label: str
    notice_ids: tuple[str, ...]
    member_scenario_ids: tuple[str, ...]
    action_u: int
    action_kind: str
    soc_start: int
    soc_end: int
    grid_draw: Fraction
    group_cap: Fraction | None
    floor_required: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "t": self.t,
            "node_id": self.node_id,
            "branch": self.branch_label,
            "notice_ids": list(self.notice_ids),
            "scenarios": list(self.member_scenario_ids),
            "action_u": self.action_u,
            "action_kind": self.action_kind,
            "soc_start": self.soc_start,
            "soc_end": self.soc_end,
            "grid_draw": float(self.grid_draw),
            "group_cap": float(self.group_cap) if self.group_cap is not None else None,
            "floor_required": self.floor_required,
        }


@dataclass
class ClairvoyantResult:
    scenario_id: str
    bill: Fraction
    actions: list[int]
    soc_at_end: list[int]
    grid_draws: list[Fraction]
    demand_charge: Fraction
    energy_cost: Fraction

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "bill": float(self.bill),
            "actions": list(self.actions),
            "soc_at_end": list(self.soc_at_end),
            "grid_draws": [float(g) for g in self.grid_draws],
            "demand_charge": float(self.demand_charge),
            "energy_cost": float(self.energy_cost),
        }


@dataclass
class SolverStats:
    elapsed_seconds: float = 0.0
    dp_states: int = 0
    action_evaluations: int = 0
    tree_nodes: int = 0
    tree_roots: int = 0


@dataclass
class Solution:
    problem: Any
    tree: Any
    action_rows: list[ActionRow]
    policy_action: dict[int, int]
    scenario_results: dict[str, ScenarioResult]
    worst_bill: Fraction
    worst_scenario_id: str
    dp_worst_bill: Fraction
    root_values: dict[int, Fraction]
    stats: SolverStats
    clairvoyant: dict[str, ClairvoyantResult] = field(default_factory=dict)
    showcase_check: dict[str, Any] = field(default_factory=dict)

    # ---- serialisation -------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "horizon_segments": self.problem.T,
            "scenario_ids": [s.scenario_id for s in self.problem.scenarios],
            "worst_bill": float(self.worst_bill),
            "worst_scenario_id": self.worst_scenario_id,
            "dp_worst_bill": float(self.dp_worst_bill),
            "all_feasible": all(r.feasible for r in self.scenario_results.values()),
            "action_table": [r.to_dict() for r in self.action_rows],
            "scenarios": {
                sid: r.to_dict() for sid, r in self.scenario_results.items()
            },
            "clairvoyant": {
                sid: c.to_dict() for sid, c in self.clairvoyant.items()
            },
            "showcase_check": _jsonable(self.showcase_check),
            "stats": {
                "elapsed_seconds": self.stats.elapsed_seconds,
                "dp_states": self.stats.dp_states,
                "action_evaluations": self.stats.action_evaluations,
                "tree_nodes": self.stats.tree_nodes,
                "tree_roots": self.stats.tree_roots,
            },
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    # ---- text reports ---------------------------------------------------
    def action_table_text(self) -> str:
        lines = [
            "按通知分叉的动作表（每行是一个信息状态在该段的共享充放电动作）",
            "-" * 118,
            f"{'段':>2} | {'节点':>4} | {'通知分叉':<42} | {'适用情景':<22} | {'u':>3} | {'方式':<6} | {'网格取电':>9} | {'段末SOC':>8} | {'上限':>7}",
            "-" * 118,
        ]
        for r in self.action_rows:
            branch = r.branch_label
            if len(branch) > 40:
                branch = branch[:39] + "…"
            members = ",".join(r.member_scenario_ids)
            if len(members) > 20:
                members = members[:19] + "…"
            cap = fmt(r.group_cap, 2) if r.group_cap is not None else "-"
            lines.append(
                f"{r.t:>2} | {r.node_id:>4} | {branch:<42} | {members:<22} | "
                f"{r.action_u:+3d} | {r.action_kind:<6} | {fmt(r.grid_draw):>9} | "
                f"{r.soc_end:>3}/{self.problem.battery.capacity_steps:<3} | {cap:>7}"
            )
        return "\n".join(lines)

    def action_tree_text(self) -> str:
        lines = ["动作分叉树（同一节点内情景共享同一动作）"]

        def walk(nid: int, prefix: str) -> None:
            node = self.tree.nodes[nid]
            u = self.policy_action.get(nid)
            row = next((r for r in self.action_rows if r.node_id == nid), None)
            members = ",".join(node.member_indices and [
                self.problem.scenarios[i].scenario_id for i in node.member_indices
            ])
            kind = "充电" if (u or 0) > 0 else "放电" if (u or 0) < 0 else "待机"
            g = fmt(row.grid_draw) if row else "-"
            lines.append(
                f"{prefix}t={node.depth:<2} [{node.label}] "
                f"情景{{{members}}} -> u={u:+d} {kind}, g={g}"
            )
            for k, cid in enumerate(node.child_ids):
                connector = "└─ " if k == len(node.child_ids) - 1 else "├─ "
                walk(cid, prefix + connector)

        for rid in self.tree.roots:
            walk(rid, "")
        return "\n".join(lines)

    def bill_table_text(self) -> str:
        lines = [
            "逐情景账单（电费 + 只收一次的三段窗需量费）",
            "-" * 96,
            f"{'情景':<12} | {'可行':<4} | {'电费':>10} | {'需量峰值(均)':>12} | "
            f"{'需量功率kW':>11} | {'需量费':>10} | {'总账单':>12} | 峰值窗结束段",
            "-" * 96,
        ]
        for sid, r in self.scenario_results.items():
            lines.append(
                f"{sid:<12} | {'是' if r.feasible else '否':<4} | "
                f"{fmt(r.energy_cost, 2):>10} | {fmt(r.demand_peak_mean):>12} | "
                f"{fmt(r.demand_peak_power_kw):>11} | {fmt(r.demand_charge, 2):>10} | "
                f"{fmt(r.total_bill, 2):>12} | {r.peak_window_end:>10}"
            )
        lines.append("-" * 96)
        lines.append(
            f"最坏总费用（minimax）: {fmt(self.worst_bill, 4)}  "
            f"元  @情景 {self.worst_scenario_id}"
        )
        return "\n".join(lines)

    def soc_text(self) -> str:
        cap = self.problem.battery.capacity_steps
        width = 6
        lines = [
            f"逐段荷电（段末 SOC，离散单位 0..{cap}）与逐段网格取电 g",
            "-" * (14 + width * self.problem.T),
            "段末SOC".ljust(12) + "".join(f"t{t:^{width - 1}}" for t in range(self.problem.T)),
        ]
        for sid, r in self.scenario_results.items():
            lines.append(sid.ljust(12) + "".join(f"{s:^{width - 1}}" for s in r.soc_at_end))
        lines.append("-" * (14 + width * self.problem.T))
        lines.append("网格取电 g".ljust(12) + "".join(f"t{t:^{width - 1}}" for t in range(self.problem.T)))
        for sid, r in self.scenario_results.items():
            lines.append(
                sid.ljust(12)
                + "".join(f"{fmt(g, 2):^{width - 1}}" for g in r.grid_draws)
            )
        return "\n".join(lines)

    def clairvoyant_text(self) -> str:
        if not self.clairvoyant:
            return ""
        lines = [
            "预知计划对照（每条情景单独拥有全部通知的事后最优；现场受共同前缀约束无法选边）",
            "-" * 104,
            f"{'情景':<12} | {'预知最优账单':>14} | {'现场策略该情景账单':>20} | "
            f"{'差额':>10} | {'相对多付':>9}",
            "-" * 104,
        ]
        for sid, c in self.clairvoyant.items():
            robust = self.scenario_results[sid].total_bill
            gap = robust - c.bill
            pct = (gap / c.bill * 100) if c.bill > 0 else Fraction(0)
            lines.append(
                f"{sid:<12} | {fmt(c.bill, 4):>14} | {fmt(robust, 4):>20} | "
                f"{fmt(gap, 4):>10} | {fmt(pct, 2)}%".rjust(0)
            )
        check = self.showcase_check
        if check:
            lines.append("-" * 104)
            for key, val in check.items():
                if isinstance(val, (list, tuple)):
                    lines.append(f"{key}: {val}")
                else:
                    lines.append(f"{key}: {val}")
        return "\n".join(lines)

    def render_report(self, *, with_clairvoyant: bool = True) -> str:
        parts = [
            "=" * 118,
            "机房需量调度：按通知分叉的 minimax 调度结果",
            "=" * 118,
            self.action_tree_text(),
            "",
            self.action_table_text(),
            "",
            self.bill_table_text(),
            "",
            self.soc_text(),
        ]
        if with_clairvoyant and self.clairvoyant:
            parts += ["", self.clairvoyant_text()]
        parts += [
            "",
            f"求解统计: 树节点 {self.stats.tree_nodes}, 根信息状态 {self.stats.tree_roots}, "
            f"DP 状态 {self.stats.dp_states}, 动作枚举 {self.stats.action_evaluations}, "
            f"耗时 {self.stats.elapsed_seconds:.3f}s",
        ]
        return "\n".join(parts)
