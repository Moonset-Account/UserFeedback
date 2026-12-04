"""受限执行器的计划生成器。

搜索空间
~~~~~~~~
候选产生式总数 ``M <= 12``。按目标名分组：同一目标的若干候选是互相排斥的
可选实现，一个合法计划对每个目标至多选择一个实现，也可以不选（除非该目标
是公开输出契约要求的结果向量）。对每个目标的选择数为 ``1 + k_g``（含“不选”），
配置总数为 ``prod_g (1 + k_g) <= 2^M <= 4096``，因此可以精确穷举并给出
全局最优，而不是启发式近似。

每个配置依次经过：

1. 依赖闭合：每个被选产生式引用的命名项必须是根输入或某个被选目标；
2. 拓扑排序（按候选编号做确定性 tie-break），有环则该配置不可执行；
3. 整数符号执行 + 契约核对（公开输出等式、其余槽为零）；
4. 代价 = 被选 rotate 产生式数量（每个目标只选一个实现、只执行一次，
   所以被多个后续步骤共享的中间项其轮换只计一次）。

在所有合法计划中取 ``(轮换数, 步骤数, 执行序列id)`` 字典序最小者；
轮换数是题面唯一优化目标，后两者仅用于确定性 tie-break 与精简。
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from typing import Any

from .model import (
    MAX_CANDIDATE_ITEMS,
    CandidateLimitExceeded,
    Production,
    Spec,
)
from .symbolic import check_symbolic_contract, run_symbolic


@dataclass(frozen=True)
class Plan:
    """一个合法计划：规格、拓扑有序的执行序列、所选配置与代价。"""

    spec: Spec
    steps: tuple[Production, ...]
    #: 按目标首次出现顺序记录的选择：``(target, chosen_pid_or_empty)``
    config: tuple[tuple[str, str], ...]
    cost_rotations: int
    #: 执行序列中的产生式 id（拓扑顺序）
    ordered_ids: tuple[str, ...]

    @property
    def selected_ids(self) -> tuple[str, ...]:
        """被选产生式 id，按候选表中的原始顺序（非执行顺序）。"""
        index_of = {p.pid: i for i, p in enumerate(self.spec.productions)}
        return tuple(p.pid for p in sorted(self.steps, key=lambda p: index_of[p.pid]))

    def sequence_dicts(self) -> list[dict[str, Any]]:
        """可直接交给受限执行器/复算脚本的有序执行序列。"""
        seq: list[dict[str, Any]] = []
        for order, p in enumerate(self.steps, start=1):
            step = {"order": order, **p.to_dict()}
            step["rotation_uses"] = p.rotation_count
            seq.append(step)
        return seq

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.spec.name,
            "cost_rotations": self.cost_rotations,
            "execution_order": list(self.ordered_ids),
            "selected_production_ids": list(self.selected_ids),
            "target_choices": [
                {"target": t, "production_id": pid or None} for t, pid in self.config
            ],
            "sequence": self.sequence_dicts(),
            "spec": self.spec.to_dict(),
        }


@dataclass
class PlanResult:
    """规划结果。``ok=False`` 时 ``best`` 为 ``None`` 并给出原因计数。"""

    ok: bool
    best: Plan | None
    feasible: tuple[Plan, ...]
    configs_evaluated: int
    configs_feasible: int
    configs_missing_dependency: int
    configs_cyclic: int
    configs_symbolic_failed: int
    configs_missing_output_target: int
    reason: str | None = None

    @property
    def plan(self) -> Plan | None:
        """便于 ``result.plan`` 直接取用最优计划。"""
        return self.best


def _topological_order(
    selected: list[Production], index_of: dict[str, int]
) -> tuple[list[str] | None, dict[str, Production]]:
    """对所选产生式做 Kahn 拓扑排序；返回 (pid 顺序或 None 表示有环, pid->p)。"""
    by_target: dict[str, Production] = {}
    pid_to_p: dict[str, Production] = {}
    for p in selected:
        by_target[p.target] = p
        pid_to_p[p.pid] = p

    indeg = {p.pid: 0 for p in selected}
    dependents: dict[str, list[str]] = {p.pid: [] for p in selected}
    for p in selected:
        for ref in p.refs:
            dep = by_target.get(ref)
            if dep is None:
                continue
            # 注意：ref 解析到 p 自身目标即自依赖（自环），必须计入入度，
            # Kahn 便无法处理该节点，最终按环配置丢弃。
            indeg[p.pid] += 1
            dependents[dep.pid].append(p.pid)

    ready: list[tuple[int, str]] = [
        (index_of[p.pid], p.pid) for p in selected if indeg[p.pid] == 0
    ]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        _, pid = heapq.heappop(ready)
        order.append(pid)
        for dpid in dependents[pid]:
            indeg[dpid] -= 1
            if indeg[dpid] == 0:
                heapq.heappush(ready, (index_of[dpid], dpid))

    if len(order) != len(selected):
        return None, pid_to_p
    return order, pid_to_p


def plan(
    spec: Spec,
    *,
    max_candidate_items: int = MAX_CANDIDATE_ITEMS,
) -> PlanResult:
    """在候选产生式上穷举求最小轮换合法计划。

    参数
    ----
    spec:
        已通过 :func:`ringplanner.model.spec_from_dict` 校验的规格。
    max_candidate_items:
        候选产生式数量上限（题面为 12）；超出抛 :class:`CandidateLimitExceeded`。
    """
    m = len(spec.productions)
    if m > max_candidate_items:
        raise CandidateLimitExceeded(
            f"候选产生式数量 {m} 超过题面上限 {max_candidate_items}；"
            "本模块只对至多 12 个候选中间项做精确穷举"
        )

    index_of = {p.pid: i for i, p in enumerate(spec.productions)}

    # 按目标首次出现顺序分组；每组候选保持输入顺序。
    group_order: list[str] = []
    groups: dict[str, list[Production]] = {}
    for p in spec.productions:
        if p.target not in groups:
            groups[p.target] = []
            group_order.append(p.target)
        groups[p.target].append(p)

    required_targets: list[str] = []
    for o in spec.outputs:
        if o.target != spec.input_name and o.target not in required_targets:
            required_targets.append(o.target)

    # 每个目标的选择支：None（不选）或某个候选实现。
    choice_lists: list[list[Production | None]] = [
        [None, *groups[t]] for t in group_order
    ]

    feasible_plans: list[Plan] = []
    evaluated = 0
    n_missing_dep = 0
    n_cyclic = 0
    n_sym_failed = 0
    n_missing_out = 0

    for choice_indices in itertools.product(
        *(range(len(choices)) for choices in choice_lists)
    ):
        evaluated += 1
        config: dict[str, Production | None] = {
            t: choice_lists[gi][choice_indices[gi]]
            for gi, t in enumerate(group_order)
        }

        # 公开输出要求的结果目标必须有被选实现（根输入除外）。
        if any(config.get(t) is None for t in required_targets):
            n_missing_out += 1
            continue

        selected = [p for p in config.values() if p is not None]

        # 依赖闭合：每个引用名必须是根输入或某个被选目标。
        missing_dep = False
        chosen_targets = {t for t, p in config.items() if p is not None}
        for p in selected:
            for ref in p.refs:
                if ref == spec.input_name:
                    continue
                if ref not in chosen_targets:
                    missing_dep = True
                    break
            if missing_dep:
                break
        if missing_dep:
            n_missing_dep += 1
            continue

        order_ids, pid_to_p = _topological_order(selected, index_of)
        if order_ids is None:
            n_cyclic += 1
            continue

        steps = tuple(pid_to_p[pid] for pid in order_ids)
        env = run_symbolic(spec, steps)
        report = check_symbolic_contract(spec, env)
        if not report.ok:
            n_sym_failed += 1
            continue

        cost = sum(p.rotation_count for p in steps)
        config_record = tuple(
            (t, config[t].pid if config[t] is not None else "") for t in group_order
        )
        feasible_plans.append(
            Plan(
                spec=spec,
                steps=steps,
                config=config_record,
                cost_rotations=cost,
                ordered_ids=tuple(order_ids),
            )
        )

    # 主目标：轮换次数最少；tie-break：步骤更少、执行序列 id 字典序更小。
    feasible_plans.sort(
        key=lambda pl: (
            pl.cost_rotations,
            len(pl.steps),
            pl.ordered_ids,
        )
    )
    best = feasible_plans[0] if feasible_plans else None

    reason: str | None = None
    if best is None:
        reason = (
            f"共枚举 {evaluated} 个目标实现配置，没有配置满足符号契约；"
            f"其中缺少输出目标 {n_missing_out}、依赖不闭合 {n_missing_dep}、"
            f"依赖环 {n_cyclic}、符号契约失败 {n_sym_failed}。"
            "请检查候选产生式是否足以构造约定线性和，或掩码/轮换钥是否齐备。"
        )

    return PlanResult(
        ok=best is not None,
        best=best,
        feasible=tuple(feasible_plans),
        configs_evaluated=evaluated,
        configs_feasible=len(feasible_plans),
        configs_missing_dependency=n_missing_dep,
        configs_cyclic=n_cyclic,
        configs_symbolic_failed=n_sym_failed,
        configs_missing_output_target=n_missing_out,
        reason=reason,
    )
