"""Repair planning: choose edge-band copies and whole-block moves.

Given a :class:`~atlas_guard.model.Layout` and its
:class:`~atlas_guard.verify.VerificationReport`, the planner generates only
operations allowed by the task:

* ``band_copy`` -- copy a tenant texture's boundary edge strip into a strip
  inside one of the supplied free rectangles.  Destination cells become
  tenant-owned edge replicas; cost is the number of rewritten destination
  cells (strip area).
* ``move_block`` -- relocate one texture's rectangle at one level to a
  same-sized placement inside a supplied free rectangle.  The sampling maps
  are treated as fixed observational truth (the recomputable coordinates from
  verification are never edited); the moved block's ownership follows the new
  rectangle.  Cost is the block area (cells rewritten at the destination).

Candidate subsets are searched exhaustively with branch-and-bound and the
minimum total rewritten-cell count is returned (ties: fewer actions, then
stable action ids).  Every returned plan is re-verified on a simulated
repaired layout, so the result is backed by actual assertions rather than by
construction alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .geometry import Rect, frac_str
from .model import Layout, Owner, ReplicaBand
from .verify import VerificationReport, verify_layout

MAX_BAND_THICKNESS = 3


@dataclass
class Action:
    """One concrete repair operation."""

    kind: str  # "band_copy" | "move_block"
    action_id: str
    texture_id: str
    tenant_id: str
    level: int
    cost: int
    side: str | None = None
    dest: Rect | None = None
    target: Rect | None = None
    free_id: str | None = None
    note: str = ""

    def written_cells(self) -> list[tuple[int, int]]:
        if self.kind == "band_copy" and self.dest is not None:
            return list(self.dest.cells())
        if self.kind == "move_block" and self.target is not None:
            return list(self.target.cells())
        return []

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "kind": self.kind,
            "texture_id": self.texture_id,
            "tenant_id": self.tenant_id,
            "level": self.level,
            "cost": self.cost,
            "side": self.side,
            "dest": self.dest.to_dict() if self.dest else None,
            "target": self.target.to_dict() if self.target else None,
            "free_id": self.free_id,
            "note": self.note,
            "written_cells": [list(c) for c in self.written_cells()],
        }


@dataclass
class RepairPlan:
    feasible: bool
    actions: list[Action]
    cost: int
    report_before: VerificationReport
    report_after: VerificationReport | None
    candidate_count: int = 0
    nodes_evaluated: int = 0
    exhaustive: bool = True
    message: str = ""

    @property
    def action_ids(self) -> tuple[str, ...]:
        return tuple(a.action_id for a in self.actions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "feasible": self.feasible,
            "cost": self.cost,
            "message": self.message,
            "candidate_count": self.candidate_count,
            "nodes_evaluated": self.nodes_evaluated,
            "exhaustive": self.exhaustive,
            "actions": [a.to_dict() for a in self.actions],
            "findings_before": len(self.report_before.findings),
            "findings_after": (
                len(self.report_after.findings) if self.report_after else None
            ),
            "report_after": self.report_after.to_dict() if self.report_after else None,
        }

    def render_text(self) -> str:
        lines = ["=== 修整方案 ==="]
        if not self.feasible:
            lines.append(f"无可行方案: {self.message}")
            return "\n".join(lines)
        if not self.actions:
            lines.append("布局已满足全部采样安全要求，无需修整，改写格子数 = 0。")
            return "\n".join(lines)
        lines.append(f"最小总改写格子数: {self.cost}（共 {len(self.actions)} 个操作）")
        for a in self.actions:
            if a.kind == "band_copy":
                lines.append(
                    f"  - {a.action_id}: 复制纹理 {a.texture_id} L{a.level} "
                    f"边带({a.side or 'edge'}) -> 空闲矩形 {a.free_id} 的 "
                    f"{a.dest}，改写 {a.cost} 格"
                )
            else:
                lines.append(
                    f"  - {a.action_id}: 搬移纹理 {a.texture_id} L{a.level} 整块 "
                    f"-> 空闲矩形 {a.free_id} 的 {a.target}，改写 {a.cost} 格"
                )
        if self.report_after is not None:
            lines.append(
                f"修复后核验: 剩余越界读取 {len(self.report_after.findings)} 处"
            )
        return "\n".join(lines)


# Simulation ---------------------------------------------------------------


def simulate(layout: Layout, actions: list[Action]) -> Layout | None:
    """Apply actions to a copy of the layout.

    Returns ``None`` when the action set is internally conflicting
    (duplicate move, overlapping writes, target collision, out-of-atlas).
    The sampling maps are unchanged: verification recomputes the same
    coordinates against the repaired ownership.
    """
    # --- moves: at most one per (texture, level) ---
    move_targets: dict[tuple[str, int], Rect] = {}
    for a in actions:
        if a.kind == "move_block":
            key = (a.texture_id, a.level)
            if key in move_targets:
                return None
            if a.target is None:
                return None
            spec = layout.levels.get(a.level)
            t = a.target
            if spec is None or t.x < 0 or t.y < 0 or t.x1 > spec.width or t.y1 > spec.height:
                return None
            move_targets[key] = t

    # --- build post-move placements ---
    placements = []
    for p in layout.placements:
        target = move_targets.get((p.texture_id, p.level))
        if target is not None:
            if target.w != p.rect.w or target.h != p.rect.h:
                return None  # block move preserves block size
            placements.append(type(p)(
                texture_id=p.texture_id,
                tenant_id=p.tenant_id,
                level=p.level,
                rect=target,
                edge_rule=p.edge_rule,
            ))
        else:
            placements.append(p)

    # --- band replicas ---
    replicas = list(layout.replicas)
    band_dests: list[Rect] = []
    for a in actions:
        if a.kind != "band_copy":
            continue
        if a.dest is None:
            return None
        spec = layout.levels.get(a.level)
        d = a.dest
        if spec is None or d.x < 0 or d.y < 0 or d.x1 > spec.width or d.y1 > spec.height:
            return None
        for prev in band_dests:
            if d.intersects(prev):
                return None  # overlapping writes
        band_dests.append(d)
        replicas.append(ReplicaBand(
            texture_id=a.texture_id,
            tenant_id=a.tenant_id,
            level=a.level,
            rect=d,
            side=a.side,
        ))

    # --- pairwise placement collisions at the same level ---
    by_level: dict[int, list[tuple[str, Rect]]] = {}
    for p in placements:
        by_level.setdefault(p.level, []).append((p.texture_id, p.rect))
    for level, items in by_level.items():
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                tid_i, r_i = items[i]
                tid_j, r_j = items[j]
                if tid_i != tid_j and r_i.intersects(r_j):
                    return None

    # --- band destinations must not land on any (post-move) placement ---
    for a in actions:
        if a.kind != "band_copy" or a.dest is None:
            continue
        for p in placements:
            if p.level == a.level and a.dest.intersects(p.rect):
                return None

    return Layout(
        levels=layout.levels,
        placements=placements,
        samples=layout.samples,
        free_rects=layout.free_rects,
        replicas=replicas,
        name=layout.name + " (repaired)",
    )


def apply_plan(layout: Layout, plan: RepairPlan) -> Layout | None:
    return simulate(layout, plan.actions)


# Candidate generation -----------------------------------------------------


def _cells_owned_by_others(
    grid: dict[int, dict[tuple[int, int], list[Owner]]],
    level: int,
    rect: Rect,
    texture_id: str,
) -> bool:
    bucket = grid.get(level, {})
    for cell in rect.cells():
        for owner in bucket.get(cell, []):
            if owner.texture_id != texture_id:
                return True
    return False


def _dest_is_free(
    layout: Layout,
    grid: dict[int, dict[tuple[int, int], list[Owner]]],
    level: int,
    dest: Rect,
) -> bool:
    bucket = grid.get(level, {})
    for cell in dest.cells():
        if cell in bucket:
            return False
    spec = layout.levels[level]
    return (
        dest.x >= 0 and dest.y >= 0
        and dest.x1 <= spec.width and dest.y1 <= spec.height
    )


def generate_candidates(
    layout: Layout,
    report: VerificationReport,
    max_thickness: int = MAX_BAND_THICKNESS,
) -> list[Action]:
    """Generate all useful band/move candidates supported by free rects."""
    grid = layout.ownership_grid()
    unsafe: dict[tuple[str, int], set[tuple[int, int]]] = {}
    for f in report.findings:
        unsafe.setdefault((f.texture_id, f.level), set()).add(f.cell)

    candidates: list[Action] = []

    # Action ids are assigned after sorting for stability.
    for (tid, level), bad_cells in sorted(unsafe.items()):
        placement = layout.placement(tid, level)
        if placement is None:
            continue
        tenant = placement.tenant_id
        rect = placement.rect
        free_here = [fr for fr in layout.free_rects if fr.level == level]

        # ---- band copies: edge-length strips inside free rects ----
        # vertical strips copy a left/right edge of length rect.h;
        # horizontal strips copy a top/bottom edge of length rect.w.
        for axis, edge_len in (("v", rect.h), ("h", rect.w)):
            for thickness in range(1, max_thickness + 1):
                if axis == "v":
                    dw, dh = thickness, edge_len
                    side_guess = "left/right-edge"
                else:
                    dw, dh = edge_len, thickness
                    side_guess = "top/bottom-edge"
                for fr in free_here:
                    fr_rect = fr.rect
                    if fr_rect.w < dw or fr_rect.h < dh:
                        continue
                    for ox in range(fr_rect.x, fr_rect.x + fr_rect.w - dw + 1):
                        for oy in range(fr_rect.y, fr_rect.y + fr_rect.h - dh + 1):
                            dest = Rect(ox, oy, dw, dh)
                            if not dest.intersects_cells(list(bad_cells)):
                                continue
                            if not _dest_is_free(layout, grid, level, dest):
                                continue
                            cost = dest.area
                            candidates.append(Action(
                                action_id="",
                                kind="band_copy",
                                texture_id=tid,
                                tenant_id=tenant,
                                level=level,
                                cost=cost,
                                side=side_guess,
                                dest=dest,
                                free_id=fr.free_id,
                                note=(f"复制 {tid} L{level} {axis} 向边带 "
                                      f"厚度{thickness}"),
                            ))

        # ---- block moves: same-size placement inside a free rect ----
        for fr in free_here:
            fr_rect = fr.rect
            if fr_rect.w < rect.w or fr_rect.h < rect.h:
                continue
            for tx in range(fr_rect.x, fr_rect.x + fr_rect.w - rect.w + 1):
                for ty in range(fr_rect.y, fr_rect.y + fr_rect.h - rect.h + 1):
                    target = Rect(tx, ty, rect.w, rect.h)
                    if target == rect:
                        continue  # no-op move
                    if not _dest_is_free(layout, grid, level, target):
                        # Target may contain the block's own current cells only
                        # when it overlaps the old rect; moving is still valid
                        # if the only occupied cells are this texture's own.
                        bucket = grid.get(level, {})
                        occupied_by_other = any(
                            o.texture_id != tid
                            for cell in target.cells()
                            for o in bucket.get(cell, [])
                        )
                        if occupied_by_other:
                            continue
                    candidates.append(Action(
                        action_id="",
                        kind="move_block",
                        texture_id=tid,
                        tenant_id=tenant,
                        level=level,
                        cost=rect.area,
                        target=target,
                        free_id=fr.free_id,
                        note=f"搬移 {tid} L{level} 整块到 {target}",
                    ))

    # Stable ordering: cheaper first, then kind, then geometry.
    candidates.sort(key=lambda a: (
        a.cost, a.kind, a.level, a.texture_id,
        (a.dest or a.target).x if (a.dest or a.target) else 0,
        (a.dest or a.target).y if (a.dest or a.target) else 0,
    ))
    for i, a in enumerate(candidates, start=1):
        a.action_id = f"A{i:03d}"
    return candidates


# Exact minimum-cost search ------------------------------------------------


def solve_repair(
    layout: Layout,
    report: VerificationReport | None = None,
    max_nodes: int = 200_000,
) -> RepairPlan:
    """Find the minimum rewritten-cell plan making all samples safe."""
    if report is None:
        report = verify_layout(layout)

    if not report.findings:
        after = report
        return RepairPlan(
            feasible=True, actions=[], cost=0,
            report_before=report, report_after=after,
            candidate_count=0, nodes_evaluated=1,
            message="布局核验已通过，无需修整。",
        )

    candidates = generate_candidates(layout, report)
    if not candidates:
        return RepairPlan(
            feasible=False, actions=[], cost=0,
            report_before=report, report_after=None,
            candidate_count=0, nodes_evaluated=0, exhaustive=True,
            message="没有可用于违规格子的空闲矩形边带/搬移候选。",
        )

    best_cost: int | None = None
    best_n_actions = 10**9
    best_ids: tuple[str, ...] = ()
    best_actions: list[Action] | None = None
    best_after: VerificationReport | None = None
    nodes = 0
    truncated = False

    n = len(candidates)

    def evaluate(chosen: list[Action]) -> VerificationReport | None:
        nonlocal nodes
        nodes += 1
        if nodes > max_nodes:
            raise _SearchLimit
        repaired = simulate(layout, chosen)
        if repaired is None:
            return None
        return verify_layout(repaired)

    class _SearchLimit(Exception):
        pass

    def dfs(i: int, chosen: list[Action], cost: int) -> None:
        nonlocal best_cost, best_n_actions, best_ids
        nonlocal best_actions, best_after, truncated
        if best_cost is not None and cost > best_cost:
            return
        try:
            after = evaluate(chosen)
        except _SearchLimit:
            truncated = True
            return
        if after is not None and not after.findings:
            n_act = len(chosen)
            ids = tuple(a.action_id for a in chosen)
            if (best_cost is None
                    or cost < best_cost
                    or (cost == best_cost and n_act < best_n_actions)
                    or (cost == best_cost and n_act == best_n_actions and ids < best_ids)):
                best_cost = cost
                best_n_actions = n_act
                best_ids = ids
                best_actions = list(chosen)
                best_after = after
            return  # adding positive-cost actions cannot improve this prefix
        if i == n:
            return
        # Include candidate i first (cheap candidates sorted first -> good
        # incumbent early), then exclude it.
        dfs(i + 1, chosen + [candidates[i]], cost + candidates[i].cost)
        if truncated:
            return
        dfs(i + 1, chosen, cost)

    try:
        dfs(0, [], 0)
    except _SearchLimit:
        truncated = True

    if best_actions is None or best_after is None or best_cost is None:
        return RepairPlan(
            feasible=False, actions=[], cost=0,
            report_before=report, report_after=None,
            candidate_count=n, nodes_evaluated=nodes,
            exhaustive=not truncated,
            message=("搜索预算耗尽，未找到方案" if truncated
                     else "候选动作的任意组合都无法使所有允许采样只读本租户。"),
        )

    return RepairPlan(
        feasible=True,
        actions=best_actions,
        cost=best_cost,
        report_before=report,
        report_after=best_after,
        candidate_count=n,
        nodes_evaluated=nodes,
        exhaustive=not truncated,
        message=f"找到最小改写格子数方案，代价 {best_cost}。",
    )


def repair_layout(layout: Layout) -> tuple[VerificationReport, RepairPlan]:
    """Convenience pipeline: verify then solve the optimal repair."""
    report = verify_layout(layout)
    plan = solve_repair(layout, report)
    return report, plan
