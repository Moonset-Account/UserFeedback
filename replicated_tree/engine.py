"""目录节点移动的复制合并引擎。

背景
----
协同服务的多个副本可离线对同一棵目录树执行移动操作。副本间以消息形式
交换操作，每条消息可能以不同顺序到达各副本。本模块保证：给定相同的初始
树和相同的消息集合，无论收受顺序如何，合并结果（父级关系与每项移动的
生效原因）完全一致，且父级关系始终是一棵树。

消息
----
:class:`Move`       一次移动：稳定的节点编号、新父节点、固定排序键、所依赖
                    的操作编号集合。
:class:`Withdrawal` 撤回：点名取消某次移动。撤回目标即使尚未到达也必须生效。

规则
----
1. 重复传输按操作编号合并（同编号移动只保留一份）。
2. 撤回按目标操作编号记录；撤回先于移动到达时，移动一旦到达即被撤回。
3. 移动的依赖若既没有对应的已知移动、也没有被撤回，则该移动暂存
   （缺前驱）；依赖一个暂存移动同样视为缺前驱（传递性）。
4. 可重放的移动按"先依赖、再排序键"决定唯一顺序：在依赖图上做 Kahn
   拓扑排序，就绪集合中按 ``(排序键, 操作编号)`` 弹出，操作编号兜底保证
   顺序唯一且确定。
5. 重放时若移动会造成环（新父是节点自身、或节点现存的子孙），跳过该移动，
   树保持不变。撤回会改变参与重放的操作集合，后续快照整体重放，因此后到
   的撤回可以让先前因环被跳过的移动变为有效。
6. 撤回的移动不参与重放，也不阻塞依赖它的移动。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

__all__ = [
    "Move",
    "Withdrawal",
    "Outcome",
    "ReconcileResult",
    "Replica",
    "is_tree",
    "reconcile",
]


# 状态码与生效原因 ----------------------------------------------------------

APPLIED = "applied"
"""移动已重放并生效。"""

SKIPPED_CYCLE = "skipped_cycle"
"""移动会造成环，已跳过，树保持不变。"""

PENDING = "pending"
"""缺前驱，暂存等待。"""

WITHDRAWN = "withdrawn"
"""移动已被撤回，不参与重放。"""

BLOCKED_CYCLE = "blocked_dep_cycle"
"""依赖图自身成环（如自依赖），拓扑上无法就绪。"""


def _is_descendant(parent: Mapping[str, str], node: str, candidate: str) -> bool:
    """``candidate`` 是否为 ``node`` 的子孙（沿父指针向上判断）。"""
    cur = candidate
    seen: set[str] = set()
    while cur in parent and cur not in seen:
        if cur == node:
            return True
        seen.add(cur)
        cur = parent[cur]
    return False


def is_tree(parent: Mapping[str, str]) -> bool:
    """判断父级映射是否构成一棵树。

    合法条件：每个节点要么没有父（根，父值为 ``None`` 或映射中缺省），要么
    指向一个存在的节点；沿父指针向上最终都能到达同一个根，且无环。
    """
    nodes = set(parent)
    roots: set[str] = set()
    for node in nodes:
        seen: set[str] = set()
        cur = node
        while cur is not None:
            if cur in seen:  # 父指针成环
                return False
            if cur not in nodes:  # 父指向不存在的节点
                return False
            seen.add(cur)
            p = parent.get(cur)
            if p is None:
                break
            cur = p
        roots.add(cur)
        if len(roots) > 1:  # 出现多个根 → 森林，不是一棵树
            return False
    return len(roots) == 1


def _validate_initial_tree(parent: Mapping[str, str]) -> None:
    if not isinstance(parent, Mapping):
        raise TypeError("initial parent map must be a mapping")
    nodes = set(parent)
    if not nodes:
        raise ValueError("initial tree must contain at least one node")
    for node, p in parent.items():
        if not isinstance(node, str):
            raise TypeError(f"node id must be str, got {type(node).__name__}")
        if p is not None and not isinstance(p, str):
            raise TypeError(
                f"parent of {node!r} must be str or None, got {type(p).__name__}"
            )
        if p is not None and p not in nodes:
            raise ValueError(f"node {node!r} references unknown parent {p!r}")
    if not is_tree(parent):
        raise ValueError("initial parent map does not form a single tree")


@dataclass(frozen=True)
class Move:
    """一次目录移动消息。

    :param op_id: 稳定的操作编号，重复传输按它合并。
    :param node: 要移动的节点（稳定编号）。
    :param new_parent: 新父节点编号，必须是初始树中存在的节点。
    :param sort_key: 固定排序键，依赖顺序之外的次序依据。
    :param deps: 所依赖的操作编号集合。
    """

    op_id: str
    node: str
    new_parent: str
    sort_key: Any
    deps: frozenset[str] = field(default_factory=frozenset)

    def __init__(
        self,
        op_id: str,
        node: str,
        new_parent: str,
        sort_key: Any,
        deps: Iterable[str] = (),
    ) -> None:
        if not isinstance(op_id, str) or not op_id:
            raise ValueError("op_id must be a non-empty str")
        if not isinstance(node, str) or not node:
            raise ValueError("node must be a non-empty str")
        if not isinstance(new_parent, str) or not new_parent:
            raise ValueError("new_parent must be a non-empty str")
        dep_set = frozenset(deps)
        for d in dep_set:
            if not isinstance(d, str) or not d:
                raise ValueError("dependency ids must be non-empty str")
        # frozen dataclass 上自定义 __init__，用 object.__setattr__ 赋值。
        object.__setattr__(self, "op_id", op_id)
        object.__setattr__(self, "node", node)
        object.__setattr__(self, "new_parent", new_parent)
        object.__setattr__(self, "sort_key", sort_key)
        object.__setattr__(self, "deps", dep_set)


@dataclass(frozen=True)
class Withdrawal:
    """撤回消息，点名取消编号为 ``target_op`` 的移动。"""

    target_op: str

    def __init__(self, target_op: str) -> None:
        if not isinstance(target_op, str) or not target_op:
            raise ValueError("target_op must be a non-empty str")
        object.__setattr__(self, "target_op", target_op)


@dataclass(frozen=True)
class Outcome:
    """单项移动在当前快照下的生效结论。"""

    op_id: str
    status: str
    reason: str


@dataclass(frozen=True)
class ReconcileResult:
    """一次合并快照的完整输出。

    :param parents: 各节点当前父级（根为 ``None``），始终构成一棵树。
    :param outcomes: 操作编号 → 生效结论。
    :param replay_order: 实际进入重放的操作编号，按唯一重放顺序排列。
    :param withdrawals: 已生效的撤回目标操作编号集合。
    """

    parents: dict[str, str | None]
    outcomes: dict[str, Outcome]
    replay_order: tuple[str, ...]
    withdrawals: frozenset[str]


class Replica:
    """单个副本：收受消息并产出与收受顺序无关的合并快照。

    状态只保存"收到过什么"（去重后的移动、撤回编号），所有重放结论都在
    :meth:`snapshot` 中由当前消息集合整体推导，因此天然支持后到撤回让先前
    跳过的移动复活。
    """

    def __init__(self, initial_parents: Mapping[str, str | None]) -> None:
        _validate_initial_tree(initial_parents)
        self._nodes: frozenset[str] = frozenset(initial_parents)
        self._initial: dict[str, str | None] = dict(initial_parents)
        self._moves: dict[str, Move] = {}
        self._withdrawn: set[str] = set()

    # 消息收受 --------------------------------------------------------------

    def deliver(self, message: Move | Withdrawal) -> None:
        """收受一条消息（移动或撤回），重复消息按编号幂等合并。"""
        if isinstance(message, Move):
            if message.node not in self._nodes:
                raise ValueError(f"move {message.op_id!r}: unknown node {message.node!r}")
            if message.new_parent not in self._nodes:
                raise ValueError(
                    f"move {message.op_id!r}: unknown new_parent {message.new_parent!r}"
                )
            # 重复传输按操作编号合并：先到的一份为准。
            if message.op_id in self._moves:
                return
            self._moves[message.op_id] = message
        elif isinstance(message, Withdrawal):
            # 撤回目标即使尚未到达也要生效：先记账，移动后到立即撤回。
            self._withdrawn.add(message.target_op)
        else:
            raise TypeError(
                "message must be a Move or Withdrawal, got "
                f"{type(message).__name__}"
            )

    def deliver_batch(self, messages: Iterable[Move | Withdrawal]) -> None:
        """按给定迭代顺序收受一批消息。"""
        for message in messages:
            self.deliver(message)

    @property
    def known_op_ids(self) -> frozenset[str]:
        """已到达的移动操作编号。"""
        return frozenset(self._moves)

    @property
    def withdrawn_op_ids(self) -> frozenset[str]:
        """已收受撤回所点名的操作编号（目标可能尚未到达）。"""
        return frozenset(self._withdrawn)

    def is_pending(self, op_id: str) -> bool:
        """该移动当前是否因缺前驱而暂存。"""
        if op_id not in self._moves or op_id in self._withdrawn:
            return False
        active = frozenset(self._moves) - self._withdrawn
        _, pending = self._ready_ops(active)
        return op_id in pending

    # 合并推导 --------------------------------------------------------------

    def _ready_ops(self, active: frozenset[str]) -> tuple[set[str], set[str]]:
        """在活跃移动集合上做就绪分析。

        依赖满足条件：依赖编号是已知移动（无论是否活跃），或已被撤回。
        对已知但暂存的依赖做传递闭包：依赖一个暂存移动，自身也暂存。

        :returns: ``(就绪集合, 暂存集合)``，二者划分 ``active``。
        """
        pending: set[str] = set()
        changed = True
        while changed:
            changed = False
            for op_id in active:
                if op_id in pending:
                    continue
                move = self._moves[op_id]
                for dep in move.deps:
                    if dep in self._withdrawn:
                        continue  # 撤回的前驱不产生约束
                    dep_move = self._moves.get(dep)
                    if dep_move is None or dep in pending:
                        # 前驱尚未到达，或前驱本身暂存 → 缺前驱（传递）
                        pending.add(op_id)
                        changed = True
                        break
        return set(active) - pending, pending

    def snapshot(self) -> ReconcileResult:
        """基于当前收受的消息集合推导合并结果（纯函数，不修改副本状态）。"""
        outcomes: dict[str, Outcome] = {}
        moves = self._moves
        withdrawn = frozenset(self._withdrawn)

        # 1) 已撤回的移动（含先撤回、后到达的情况）。
        for op_id in withdrawn:
            if op_id in moves:
                outcomes[op_id] = Outcome(
                    op_id,
                    WITHDRAWN,
                    f"移动 {op_id} 已被撤回，不参与重放",
                )

        active = frozenset(moves) - withdrawn

        # 2) 缺前驱暂存（含传递性暂存）。
        ready, pending = self._ready_ops(active)
        for op_id in sorted(pending):
            missing = sorted(
                dep
                for dep in moves[op_id].deps
                if dep not in withdrawn and dep not in moves
            )
            if missing:
                reason = f"缺前驱操作，暂存等待：{', '.join(missing)}"
            else:
                reason = "依赖的前驱操作仍处于暂存状态，传递等待"
            outcomes[op_id] = Outcome(op_id, PENDING, reason)

        # 3) 就绪移动构建依赖图：仅保留两个端点都就绪的已知移动依赖边。
        indegree: dict[str, int] = {op_id: 0 for op_id in ready}
        dependents: dict[str, list[str]] = {op_id: [] for op_id in ready}
        for op_id in ready:
            for dep in moves[op_id].deps:
                if dep in ready:
                    dependents[dep].append(op_id)
                    indegree[op_id] += 1

        # Kahn + 堆：先依赖、再 (排序键, 操作编号)，顺序唯一确定。
        heap: list[tuple[Any, str]] = []
        for op_id in ready:
            if indegree[op_id] == 0:
                heapq.heappush(heap, (moves[op_id].sort_key, op_id))

        replay_order: list[str] = []
        parents: dict[str, str | None] = dict(self._initial)

        while heap:
            _, op_id = heapq.heappop(heap)
            replay_order.append(op_id)
            move = moves[op_id]

            # 环判定：新父是节点自身，或节点现存的子孙。
            if move.new_parent == move.node or _is_descendant(
                parents, move.node, move.new_parent
            ):
                outcomes[op_id] = Outcome(
                    op_id,
                    SKIPPED_CYCLE,
                    (
                        f"将 {move.node} 挂到 {move.new_parent} 下会形成环，"
                        "跳过该移动，树保持不变"
                    ),
                )
            else:
                parents[move.node] = move.new_parent
                outcomes[op_id] = Outcome(
                    op_id,
                    APPLIED,
                    (
                        f"按重放顺序生效：节点 {move.node} 的父级置为 "
                        f"{move.new_parent}"
                    ),
                )

            for nxt in dependents[op_id]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    heapq.heappush(heap, (moves[nxt].sort_key, nxt))

        # 4) 依赖图自身成环（如自依赖、就绪集合内部的循环依赖）。
        processed = set(replay_order)
        for op_id in sorted(ready - processed):
            outcomes[op_id] = Outcome(
                op_id,
                BLOCKED_CYCLE,
                "依赖关系自身成环，拓扑上无法就绪，未参与重放",
            )

        result = ReconcileResult(
            parents=parents,
            outcomes=dict(sorted(outcomes.items())),
            replay_order=tuple(replay_order),
            withdrawals=withdrawn,
        )
        assert is_tree(result.parents), "内部不变量被破坏：合并结果不是一棵树"
        return result


def reconcile(
    initial_parents: Mapping[str, str | None],
    messages: Iterable[Move | Withdrawal],
) -> ReconcileResult:
    """一次性便利接口：收受一组消息并返回合并快照。

    结果只取决于消息集合而非迭代顺序（迭代仅影响内部收受次序，去重后等价）。
    """
    replica = Replica(initial_parents)
    replica.deliver_batch(messages)
    return replica.snapshot()
