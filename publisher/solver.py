"""联合方案求解。

形式化
------
对每个路标 ``i``，发布方案在该位置选择一个动作：

* ``mute``：静音，播报串该位置为 ``M``（可观察符号，但静音是方案级决定，
  对所有候选都相同，因此不带来几何筛选）；代价为 ``mute_cost_i``
  （题面未给静音代价，默认 0）。
* ``report``：播报**实际起点**方位在路标允许宽度网格下的扇区编号
  ``q*_i``（必须真实）；代价为该路标的 ``error_cost_i``。

对候选起点 ``c``，它在播报串第 ``i`` 位能生成相同编号，当且仅当
``sector_i(bearing(c, landmark_i)) == q*_i``（仅对 report 位置施加约束）。
于是方案的审核候选集是若干“等值掩码”的按位与；要求其大小 ``>= k``。

目标：在所有 ``2^m`` 个联合动作方案中，取总代价最小者；代价用
:class:`fractions.Fraction` 精确求和。平局规则（题面未规定，这里固化并在
README 说明）：代价相同则播报路标更少（更安静），再按路标顺序取
``0=mute, 1=report`` 的字典序最小模式。

实现提供两条独立路径以便复核：

* :func:`publish`：DFS + 位掩码 + 代价/基数剪枝的分支限界；
* :func:`enumerate_plans` / :func:`solve_exhaustive`：无剪枝全枚举，
  作为测试中的独立预言机。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterator, Sequence

from .geometry import SectorGrid, bearing_vector
from .model import Broadcast, BroadcastEntry, Cell, Landmark, Problem


@dataclass(frozen=True)
class Action:
    """单个路标的方案动作。"""

    landmark_id: str
    landmark_index: int
    choice: str  # "mute" | "report"
    sector: int | None
    cost: Fraction


@dataclass(frozen=True)
class Plan:
    """一个完整联合方案（与路标顺序对齐）。"""

    actions: tuple[Action, ...]
    pattern: tuple[int, ...]  # 每位：0=mute，1=report
    cost: Fraction


@dataclass
class Solution:
    """:func:`publish` 的结果：访客播报 + 仅供审核的候选集合。"""

    feasible: bool
    k: int
    plan: Plan | None
    broadcast: Broadcast | None
    auditor: tuple[Cell, ...]
    auditor_mask: int
    anonymity_size: int
    candidate_count: int
    total_plans: int
    examined_leaves: int
    note: str | None = None

    @property
    def cost(self) -> Fraction | None:
        return self.plan.cost if self.plan is not None else None

    @property
    def auditor_ids(self) -> tuple[Cell, ...]:
        """审核员核对用的候选起点集合（与 :attr:`auditor` 相同，语义别名）。"""
        return self.auditor


@dataclass(frozen=True)
class LandmarkView:
    """一个路标的预计算几何与候选等值掩码。"""

    index: int
    landmark: Landmark
    grid: SectorGrid
    actual_sector: int
    constraint_mask: int
    label_masks: dict[int, int]


def build_views(problem: Problem) -> tuple[LandmarkView, ...]:
    """计算每个路标下各候选的扇区标签掩码，以及实际起点对应的约束掩码。"""
    views: list[LandmarkView] = []
    for i, lm in enumerate(problem.landmarks):
        grid = lm.grid(problem.rays)
        actual_vec = bearing_vector(problem.actual, lm.position)
        actual_sector = grid.classify(actual_vec)
        label_masks: dict[int, int] = {}
        for ci, candidate in enumerate(problem.candidates):
            q = grid.classify(bearing_vector(candidate, lm.position))
            label_masks[q] = label_masks.get(q, 0) | (1 << ci)
        constraint_mask = label_masks.get(actual_sector, 0)
        views.append(
            LandmarkView(
                index=i,
                landmark=lm,
                grid=grid,
                actual_sector=actual_sector,
                constraint_mask=constraint_mask,
                label_masks=label_masks,
            )
        )
    return tuple(views)


def _tie_key(cost: Fraction, pattern: Sequence[int]) -> tuple[Fraction, int, tuple[int, ...]]:
    return (cost, sum(pattern), tuple(pattern))


def auditor_cells(problem: Problem, mask: int) -> tuple[Cell, ...]:
    return tuple(c for i, c in enumerate(problem.candidates) if (mask >> i) & 1)


def build_broadcast(problem: Problem, plan: Plan) -> Broadcast:
    """根据选定方案构造公开播报（不含任何候选信息）。"""
    entries: list[BroadcastEntry] = []
    for action in plan.actions:
        lm = problem.landmarks[action.landmark_index]
        if action.choice == "mute":
            entries.append(
                BroadcastEntry(
                    landmark_id=lm.id,
                    landmark_name=lm.name or lm.id,
                    kind="mute",
                    sector=None,
                    width_deg=lm.width_degrees,
                )
            )
        else:
            entries.append(
                BroadcastEntry(
                    landmark_id=lm.id,
                    landmark_name=lm.name or lm.id,
                    kind="sector",
                    sector=action.sector,
                    width_deg=lm.width_degrees,
                )
            )
    return Broadcast(tuple(entries))


def candidates_matching_broadcast(problem: Problem, broadcast: Broadcast) -> tuple[Cell, ...]:
    """审核员视角：从发布串反推能生成同一串编号的候选起点。

    对每个 ``sector`` 位置，候选在该路标网格下的扇区必须等于播报编号；
    ``mute`` 位置是方案级静音符号，对所有候选相同，不施加几何约束。
    """
    views = {v.index: v for v in build_views(problem)}
    # 广播条目按路标顺序；用 id 映射回索引以防顺序假设。
    id_to_index = {lm.id: i for i, lm in enumerate(problem.landmarks)}
    mask = (1 << len(problem.candidates)) - 1
    for entry in broadcast.entries:
        if entry.kind != "sector":
            continue
        i = id_to_index[entry.landmark_id]
        view = views[i]
        # 播报编号必须是该网格的合法编号，且必须等于实际起点的真实扇区
        # （发布内容 truthful；这里只做集合反推，不重复真实性判定）。
        matching = view.label_masks.get(entry.sector, 0)
        mask &= matching
    return auditor_cells(problem, mask)


def enumerate_plans(problem: Problem) -> Iterator[tuple[Plan, int, int]]:
    """无剪枝枚举全部 ``2^m`` 方案。

    :yield: ``(plan, auditor_mask, anonymity_size)``，按二进制模式位序产生
        （第 i 位为 1 表示路标 i 播报）。
    """
    views = build_views(problem)
    m = len(problem.landmarks)
    n = len(problem.candidates)
    all_mask = (1 << n) - 1
    for bits in range(1 << m):
        pattern = tuple((bits >> i) & 1 for i in range(m))
        mask = all_mask
        cost = Fraction(0)
        actions: list[Action] = []
        for i, code in enumerate(pattern):
            lm = problem.landmarks[i]
            view = views[i]
            if code == 0:
                mute_cost = problem.mute_cost_for(lm)
                actions.append(Action(lm.id, i, "mute", None, mute_cost))
                cost += mute_cost
            else:
                mask &= view.constraint_mask
                report_cost = lm.error_cost
                actions.append(
                    Action(lm.id, i, "report", view.actual_sector, report_cost)
                )
                cost += report_cost
        plan = Plan(tuple(actions), pattern, cost)
        yield plan, mask, mask.bit_count()


def solve_exhaustive(problem: Problem) -> Solution:
    """用全枚举选择最优方案（独立于 :func:`publish` 的分支限界路径）。"""
    best_key: tuple[Fraction, int, tuple[int, ...]] | None = None
    best_plan: Plan | None = None
    best_mask = 0
    best_size = 0
    leaves = 0
    total = 1 << len(problem.landmarks)
    for plan, mask, size in enumerate_plans(problem):
        if size < problem.k:
            continue
        leaves += 1
        key = _tie_key(plan.cost, plan.pattern)
        if best_key is None or key < best_key:
            best_key = key
            best_plan = plan
            best_mask = mask
            best_size = size
    return _make_solution(problem, best_plan, best_mask, best_size, total, leaves)


def publish(problem: Problem) -> Solution:
    """求最低代价联合方案并返回访客播报与审核候选集（分支限界精确求解）。"""
    views = build_views(problem)
    m = len(problem.landmarks)
    n = len(problem.candidates)
    k = problem.k
    all_mask = (1 << n) - 1
    total_plans = 1 << m

    best_key: tuple[Fraction, int, tuple[int, ...]] | None = None
    best_plan: Plan | None = None
    best_mask = 0
    best_size = 0
    examined_leaves = 0

    def dfs(
        i: int,
        mask: int,
        cost: Fraction,
        pattern: list[int],
        actions: list[Action],
    ) -> None:
        nonlocal best_key, best_plan, best_mask, best_size, examined_leaves

        # 后续动作只会增加扇区约束（掩码只缩不胀）；当前已不足 k 则无解分支。
        if mask.bit_count() < k:
            return
        if i == m:
            size = mask.bit_count()
            if size < k:
                return
            examined_leaves += 1
            key = _tie_key(cost, pattern)
            if best_key is None or key < best_key:
                best_key = key
                best_plan = Plan(tuple(actions), tuple(pattern), cost)
                best_mask = mask
                best_size = size
            return

        view = views[i]
        lm = problem.landmarks[i]
        options = [
            (0, "mute", None, problem.mute_cost_for(lm)),
            (1, "report", view.actual_sector, lm.error_cost),
        ]
        # 代价低的动作先探索，便于尽早得到可用于剪枝的上界。
        options.sort(key=lambda opt: (opt[3], opt[0]))

        for code, kind, sector, action_cost in options:
            new_cost = cost + action_cost
            if best_key is not None and new_cost > best_key[0]:
                # 所有剩余代价非负，最终代价不可能低于当前最优。
                continue
            if code == 0:
                new_mask = mask
            else:
                new_mask = mask & view.constraint_mask
            if new_mask.bit_count() < k:
                # 该选择之后无论静音还是播报都无法把候选数变回 k。
                continue
            actions.append(Action(lm.id, i, kind, sector, action_cost))
            pattern.append(code)
            dfs(i + 1, new_mask, new_cost, pattern, actions)
            pattern.pop()
            actions.pop()

    dfs(0, all_mask, Fraction(0), [], [])
    return _make_solution(
        problem, best_plan, best_mask, best_size, total_plans, examined_leaves
    )


def _make_solution(
    problem: Problem,
    plan: Plan | None,
    mask: int,
    size: int,
    total_plans: int,
    examined_leaves: int,
) -> Solution:
    if plan is None:
        note = (
            f"没有任何方案能使至少 {problem.k} 个候选生成同一串编号："
            f"候选总数仅 {problem.candidate_count}（全部静音时匿名集最大）。"
        )
        return Solution(
            feasible=False,
            k=problem.k,
            plan=None,
            broadcast=None,
            auditor=(),
            auditor_mask=0,
            anonymity_size=0,
            candidate_count=problem.candidate_count,
            total_plans=total_plans,
            examined_leaves=examined_leaves,
            note=note,
        )
    broadcast = build_broadcast(problem, plan)
    auditor = auditor_cells(problem, mask)
    return Solution(
        feasible=True,
        k=problem.k,
        plan=plan,
        broadcast=broadcast,
        auditor=auditor,
        auditor_mask=mask,
        anonymity_size=size,
        candidate_count=problem.candidate_count,
        total_plans=total_plans,
        examined_leaves=examined_leaves,
        note=None,
    )


def verify_solution(problem: Problem, solution: Solution) -> bool:
    """独立复核：用发布串反推候选集，必须与 :attr:`Solution.auditor` 一致且 ≥ k。"""
    if not solution.feasible or solution.broadcast is None:
        return False
    recomputed = candidates_matching_broadcast(problem, solution.broadcast)
    if len(recomputed) < problem.k:
        return False
    return tuple(recomputed) == tuple(solution.auditor)
