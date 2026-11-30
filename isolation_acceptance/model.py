"""输入计划的领域模型与解析/静态校验。

输入为一个 JSON 可序列化的字典（schema 见 README），核心概念：

* ``zones``：虚拟区（有向连通关系图的顶点）；
* ``edges``：初始激活的有向边 ``(src, dst)``；
* ``constraints``：允许访问对（必要连通）与必须隔离对（隔离约束）；
* ``change_order``：预先批准的变更单，由若干 *批次* 组成。

批次是原子派发单位：同批步骤同拍派发；步骤给出边的启停动作、
所需前置回执（成功完成的步骤 id），以及失败后需要回退的步骤集合。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, FrozenSet, List, Mapping, Sequence, Tuple

Edge = Tuple[str, str]


class PlanError(ValueError):
    """变更单输入不合法（schema 错误、重复 id、依赖环、引用缺失等）。"""


@dataclass(frozen=True)
class Constraint:
    """一条验收约束。

    ``kind == "allow"`` 表示必要连通：``src`` 必须可达 ``dst``；
    ``kind == "forbid"`` 表示必须隔离：``src`` 必须不可达 ``dst``。
    """

    cid: str
    kind: str
    src: str
    dst: str

    @property
    def is_isolation(self) -> bool:
        return self.kind == "forbid"

    def describe(self) -> str:
        verb = "必须隔离" if self.is_isolation else "允许访问(必要连通)"
        return f"{self.cid}: {verb} {self.src} -> {self.dst}"


@dataclass(frozen=True)
class Step:
    """变更单中的一个原子步骤（一次边的启用或停用）。"""

    sid: str
    action: str  # "enable" | "disable"
    src: str
    dst: str
    requires: FrozenSet[str] = frozenset()
    rollback: FrozenSet[str] = frozenset()

    @property
    def edge(self) -> Edge:
        return (self.src, self.dst)

    def inverse(self) -> Tuple[str, Edge]:
        """返回回退该步骤所需的反向动作。"""
        if self.action == "enable":
            return "disable", self.edge
        return "enable", self.edge


@dataclass(frozen=True)
class Batch:
    """一个原子派发批次：同批步骤在同一拍全部派发。"""

    bid: str
    steps: Tuple[Step, ...]
    requires: FrozenSet[str] = frozenset()


@dataclass(frozen=True)
class Plan:
    """解析后的完整验收输入。"""

    zones: Tuple[str, ...]
    initial_edges: FrozenSet[Edge]
    constraints: Tuple[Constraint, ...]
    batches: Tuple[Batch, ...]
    steps: Mapping[str, Step] = field(default_factory=dict)
    effective_requires: Mapping[str, FrozenSet[str]] = field(default_factory=dict)

    @property
    def step_count(self) -> int:
        return len(self.steps)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PlanError(message)


def _as_str_list(value: Any, what: str) -> List[str]:
    _require(
        isinstance(value, list) and all(isinstance(x, str) for x in value),
        f"{what} 必须是字符串数组",
    )
    return list(value)


def parse_plan(data: Mapping[str, Any]) -> Plan:
    """解析并静态校验原始字典，产出 :class:`Plan`。

    校验内容包括：字段类型、虚拟区/边/约束引用的合法性、步骤 id 唯一、
    同一边不允许被多个步骤操作、批次与前置回执引用存在、依赖无环、
    以及初始有向图的弱连通性（题面给定输入是连通关系）。
    """

    _require(isinstance(data, Mapping), "输入必须是 JSON 对象/字典")

    zones = _as_str_list(data.get("zones", []), "zones")
    _require(len(zones) > 0, "zones 不能为空")
    _require(len(set(zones)) == len(zones), "zones 存在重复虚拟区")
    zone_set = set(zones)

    raw_edges = data.get("edges", [])
    _require(isinstance(raw_edges, list), "edges 必须是数组")
    edges: List[Edge] = []
    for item in raw_edges:
        _require(
            isinstance(item, list) and len(item) == 2,
            "edges 中每项必须是 [src, dst]",
        )
        src, dst = item
        _require(isinstance(src, str) and isinstance(dst, str), "边的端点必须是字符串")
        _require(src in zone_set and dst in zone_set, f"边 {src}->{dst} 引用了未知虚拟区")
        edges.append((src, dst))
    _require(len(edges) == len(set(edges)), "edges 存在重复边")

    raw_constraints = data.get("constraints", [])
    _require(isinstance(raw_constraints, list), "constraints 必须是数组")
    constraints: List[Constraint] = []
    seen_cids: set = set()
    for item in raw_constraints:
        _require(isinstance(item, Mapping), "constraints 中每项必须是对象")
        cid = item.get("id")
        kind = item.get("kind")
        src = item.get("src")
        dst = item.get("dst")
        _require(isinstance(cid, str) and cid, "约束 id 必须是非空字符串")
        _require(cid not in seen_cids, f"约束 id 重复: {cid}")
        _require(kind in ("allow", "forbid"), f"约束 {cid} 的 kind 必须是 allow/forbid")
        _require(isinstance(src, str) and isinstance(dst, str), f"约束 {cid} 的端点必须是字符串")
        _require(src in zone_set and dst in zone_set, f"约束 {cid} 引用了未知虚拟区")
        constraints.append(Constraint(cid=cid, kind=kind, src=src, dst=dst))
        seen_cids.add(cid)

    change_order = data.get("change_order", {})
    _require(isinstance(change_order, Mapping), "change_order 必须是对象")
    raw_batches = change_order.get("batches", [])
    _require(isinstance(raw_batches, list), "change_order.batches 必须是数组")

    steps: dict = {}
    batches: List[Batch] = []
    touched_edges: dict = {}
    # 每个步骤的完整前置 = 步骤级 requires ∪ 所属批次的批次级 requires。
    effective_requires: dict = {}

    for b_idx, raw_batch in enumerate(raw_batches):
        _require(isinstance(raw_batch, Mapping), f"批次 #{b_idx} 必须是对象")
        bid = raw_batch.get("id", f"batch-{b_idx}")
        _require(isinstance(bid, str) and bid, "批次 id 必须是非空字符串")
        _require(not any(b.bid == bid for b in batches), f"批次 id 重复: {bid}")

        raw_steps = raw_batch.get("steps", [])
        _require(isinstance(raw_steps, list) and len(raw_steps) > 0, f"批次 {bid} 至少包含一个步骤")
        batch_steps: List[Step] = []
        for raw_step in raw_steps:
            _require(isinstance(raw_step, Mapping), f"批次 {bid} 中存在非对象步骤")
            sid = raw_step.get("id")
            action = raw_step.get("action")
            src = raw_step.get("src")
            dst = raw_step.get("dst")
            _require(isinstance(sid, str) and sid, "步骤 id 必须是非空字符串")
            _require(sid not in steps, f"步骤 id 重复: {sid}")
            _require(action in ("enable", "disable"), f"步骤 {sid} 的 action 必须是 enable/disable")
            _require(isinstance(src, str) and isinstance(dst, str), f"步骤 {sid} 的端点必须是字符串")
            _require(src in zone_set and dst in zone_set, f"步骤 {sid} 引用了未知虚拟区")

            edge = (src, dst)
            _require(
                edge not in touched_edges,
                f"边 {src}->{dst} 被多个步骤操作（{touched_edges.get(edge)} 与 {sid}），不允许冲突操作",
            )
            touched_edges[edge] = sid

            requires = frozenset(_as_str_list(raw_step.get("requires", []), f"步骤 {sid}.requires"))
            rollback = frozenset(_as_str_list(raw_step.get("rollback", []), f"步骤 {sid}.rollback"))

            step = Step(sid=sid, action=action, src=src, dst=dst, requires=requires, rollback=rollback)
            steps[sid] = step
            batch_steps.append(step)

        batch_requires = frozenset(
            _as_str_list(raw_batch.get("requires", []), f"批次 {bid}.requires")
        )
        for step in batch_steps:
            effective_requires[step.sid] = step.requires | batch_requires
        batches.append(Batch(bid=bid, steps=tuple(batch_steps), requires=batch_requires))

    # 引用完整性：前置回执与回退范围都必须指向已声明步骤。
    for step in steps.values():
        for ref in effective_requires[step.sid]:
            _require(ref in steps, f"步骤 {step.sid} 的前置回执引用了未知步骤: {ref}")
            _require(ref != step.sid, f"步骤 {step.sid} 不能依赖自身")
        for ref in step.rollback:
            _require(ref in steps, f"步骤 {step.sid} 的回退范围引用了未知步骤: {ref}")
    for batch in batches:
        for ref in batch.requires:
            _require(ref in steps, f"批次 {batch.bid} 的前置回执引用了未知步骤: {ref}")

    _validate_no_cycles(steps, effective_requires)
    _validate_weakly_connected(zones, edges)

    return Plan(
        zones=tuple(zones),
        initial_edges=frozenset(edges),
        constraints=tuple(constraints),
        batches=tuple(batches),
        steps=dict(sorted(steps.items())),
        effective_requires={sid: frozenset(reqs) for sid, reqs in effective_requires.items()},
    )


def _validate_no_cycles(
    steps: Mapping[str, Step], effective_requires: Mapping[str, FrozenSet[str]]
) -> None:
    """对“前置回执 -> 步骤”的统一依赖图做 DFS 环检测（含批次级前置）。"""

    color: dict = {sid: 0 for sid in steps}

    def visit(node: str) -> None:
        color[node] = 1
        for nxt in sorted(effective_requires[node]):
            _require(color.get(nxt, 2) != 1, f"前置回执依赖存在环，涉及步骤: {node} -> {nxt}")
            if color.get(nxt) == 0:
                visit(nxt)
        color[node] = 2

    for sid in sorted(steps):
        if color[sid] == 0:
            visit(sid)


def _validate_weakly_connected(zones: Sequence[str], edges: Sequence[Edge]) -> None:
    """题面声明输入是连通关系：校验忽略方向后的基础图弱连通。"""

    if len(zones) <= 1:
        return
    adj: dict = {z: set() for z in zones}
    for src, dst in edges:
        adj[src].add(dst)
        adj[dst].add(src)
    seen = {zones[0]}
    stack = [zones[0]]
    while stack:
        cur = stack.pop()
        for nxt in adj[cur]:
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    missing = sorted(set(zones) - seen)
    if missing:
        raise PlanError(f"初始有向连通关系不满足弱连通，孤立虚拟区: {', '.join(missing)}")
