"""变量层相邻交换与换序路径规划。

换序原语 :func:`adjacent_swap` 交换决策图变量顺序中两个相邻的变量层，
经典做法是对上层变量 ``u`` 的每个节点做局部改写：把

  ``f = (u ? f1 : f0)``，其中 ``fk = (v ? gk1 : gk0)``

改写为

  ``f = (v ? (u ? g11 : g01) : (u ? g10 : g00))``，

不在 ``u`` 层上的节点原样复用。由于节点由全局唯一表 hash-cons，新旧
决策图共用的节点始终是同一个对象，只占一份内存。

规划器 :func:`plan_reorder` 在变量排列图（七个变量最多 ``7! = 5040``
个状态）上做 Dijkstra 式搜索，边权是“完成本次交换后的常驻节点数”，
从而找到使整个发布过程最高常驻节点数最低的交换路径；旧根在换序全程
被正在读取的批次钉住，最后一步发布新根后才能释放旧批次独占节点。
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Sequence

from .compiler import BDD
from .nodes import Node

__all__ = [
    "SwapStep",
    "ReorderPlan",
    "adjacent_swap",
    "plan_reorder",
    "equivalent",
]


def _ids(nodes) -> tuple[int, ...]:
    return tuple(sorted(node.node_id for node in nodes))


# ---------------------------------------------------------------------------
# 相邻变量层交换
# ---------------------------------------------------------------------------


def adjacent_swap(bdd: BDD, index: int) -> tuple[BDD, frozenset[Node]]:
    """交换 ``bdd.variables[index]`` 与 ``[index+1]`` 两个相邻变量层。

    返回换序后的新 :class:`BDD` 与本次操作**新建**的节点集合。
    层外节点全部原样复用；新 BDD 与旧 BDD 共享同一个
    :class:`~ordbdd.nodes.NodeFactory`，公用节点只有一份。
    """
    n = len(bdd.variables)
    if not 0 <= index < n - 1:
        raise IndexError("交换位置必须落在相邻变量层之间")

    old_u = bdd.variables[index]       # 旧顺序的上层变量
    old_v = bdd.variables[index + 1]   # 旧顺序的下层变量
    new_variables = list(bdd.variables)
    new_variables[index], new_variables[index + 1] = old_v, old_u
    new_variables = tuple(new_variables)
    new_rank = {name: i for i, name in enumerate(new_variables)}

    factory = bdd.factory
    before = factory.snapshot()
    memo: dict[Node, Node] = {}

    def decompose(child: Node) -> tuple[Node, Node]:
        """把 f_k 展开成 (v 取 0, v 取 1)；不含 v 判断时两支相同。"""
        if child.is_terminal or child.variable != old_v:
            return child, child
        return child.low, child.high

    def transform(node: Node) -> Node:
        cached = memo.get(node)
        if cached is not None:
            return cached

        if node.is_terminal:
            result = node
        else:
            rank = new_rank[node.variable]
            if rank < index:
                # 两个交换层之上：结构完全不变。
                result = node
            elif rank == index and node.variable == old_v:
                # 未被 u 节点支配的 v 节点（其下不含 u），递归后重建，
                # 子节点不变时唯一表会返回原对象。
                result = factory.make_node(
                    old_v, transform(node.low), transform(node.high)
                )
            elif rank == index + 1 and node.variable == old_u:
                # 核心改写：u 层下沉、v 层上浮。
                f0 = transform(node.low)
                f1 = transform(node.high)
                g00, g01 = decompose(f0)
                g10, g11 = decompose(f1)
                u_low = factory.make_node(old_u, g00, g10)
                u_high = factory.make_node(old_u, g01, g11)
                result = factory.make_node(old_v, u_low, u_high)
            else:
                # 两个交换层之下：仅递归子节点，自身通常原样 intern。
                result = factory.make_node(
                    node.variable, transform(node.low), transform(node.high)
                )

        memo[node] = result
        return result

    new_roots = {name: transform(root) for name, root in bdd.roots.items()}
    created = factory.snapshot() - before
    new_bdd = BDD(new_variables, factory=factory, roots=new_roots)
    return new_bdd, frozenset(created)


# ---------------------------------------------------------------------------
# 等价性核对（全赋值枚举）
# ---------------------------------------------------------------------------


def equivalent(bdd_a: BDD, bdd_b: BDD, root_names: Sequence[str] | None = None) -> bool:
    """用全部 ``2^n`` 个赋值核对两个 BDD 的各根取值是否一致。"""
    if set(bdd_a.variables) != set(bdd_b.variables):
        raise ValueError("两个 BDD 的变量集合不同")
    names = list(root_names) if root_names is not None else list(bdd_a.roots)
    if set(names) != set(bdd_a.roots) or set(names) != set(bdd_b.roots):
        raise ValueError("两个 BDD 的根集合不一致")

    variables = bdd_a.variables
    for bits in itertools.product((0, 1), repeat=len(variables)):
        assignment = dict(zip(variables, bits))
        for name in names:
            if bdd_a.evaluate(bdd_a.roots[name], assignment) != bdd_b.evaluate(
                bdd_b.roots[name], assignment
            ):
                return False
    return True


# ---------------------------------------------------------------------------
# 换序路径规划
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SwapStep:
    """一次相邻交换的内存核算记录。"""

    index: int
    upper_variable: str
    lower_variable: str
    order_before: tuple[str, ...]
    order_after: tuple[str, ...]
    created_node_ids: tuple[int, ...]
    reclaimed_node_ids: tuple[int, ...]
    resident_node_ids: tuple[int, ...]

    @property
    def resident_count(self) -> int:
        return len(self.resident_node_ids)


@dataclass(frozen=True)
class ReorderPlan:
    """换序发布计划。"""

    feasible: bool
    capacity: int | None
    initial_order: tuple[str, ...]
    target_order: tuple[str, ...]
    initial_resident: int
    peak_resident: int
    final_resident: int
    steps: tuple[SwapStep, ...]
    final_released_node_ids: tuple[int, ...]
    states_explored: int
    assignments_checked: int
    target_bdd: BDD = field(compare=False)

    @property
    def swap_count(self) -> int:
        return len(self.steps)


def plan_reorder(bdd: BDD, target_order: Sequence[str], capacity: int | None = None) -> ReorderPlan:
    """寻找峰值常驻节点数最低的相邻交换路径。

    参数
      bdd: 持有多个具名根的当前决策图（旧批次仍在读取，根被钉住）。
      target_order: 目标变量顺序，必须是当前变量的一个排列。
      capacity: 节点容量上限；为空时只优化不判定。

    语义保证
      - 旧根在全部交换步骤期间保持存活，可回收节点只统计“新图已不可达
        且旧图也不持有”的节点；被旧批次占用的公共子图不会提早释放。
      - 最后一步发布新根并释放旧批次，``final_released_node_ids`` 给出
        此时才能回收的旧批次独占节点。
    """
    target = tuple(target_order)
    start = tuple(bdd.variables)
    if len(target) != len(start) or set(target) != set(start):
        raise ValueError("目标顺序必须是当前变量的一个排列")
    if capacity is not None and capacity < 0:
        raise ValueError("容量不能为负数")

    factory = bdd.factory
    old_reach = factory.reachable(list(bdd.roots.values()))
    initial_resident = len(old_reach)

    # 每个排列状态缓存其规范 BDD 与新根可达集合（规范 ROBDD 与路径无关）。
    cached_bdd: dict[tuple[str, ...], BDD] = {start: bdd}
    cached_reach: dict[tuple[str, ...], frozenset[Node]] = {start: old_reach}

    # dist: order -> (峰值, 交换次数, 路径下标元组, 父状态, 边记录)
    dist: dict[tuple[str, ...], tuple[int, int, tuple[int, ...], object, object]] = {
        start: (initial_resident, 0, (), None, None)
    }
    heap = [(initial_resident, 0, (), start)]
    explored = 0

    while heap:
        peak_so_far, steps, path, order = heap.pop(0)
        record = dist.get(order)
        if record is None or record[0] != peak_so_far or record[1] != steps or record[2] != path:
            continue  # 过期条目
        explored += 1
        if order == target:
            break

        current_bdd = cached_bdd[order]
        current_reach = cached_reach[order]
        for i in range(len(order) - 1):
            new_order = list(order)
            new_order[i], new_order[i + 1] = new_order[i + 1], new_order[i]
            new_order = tuple(new_order)

            if new_order in cached_bdd:
                next_bdd = cached_bdd[new_order]
                created = frozenset()
            else:
                next_bdd, created = adjacent_swap(current_bdd, i)
                cached_bdd[new_order] = next_bdd
            new_reach = factory.reachable(list(next_bdd.roots.values()))
            cached_reach[new_order] = new_reach

            resident = old_reach | new_reach
            next_peak = max(peak_so_far, len(resident))
            next_key = (next_peak, steps + 1, path + (i,))
            old = dist.get(new_order)
            if old is None or next_key < old[:3]:
                edge = {
                    "index": i,
                    "created": created,
                    "reclaimed": (current_reach - new_reach) - old_reach,
                    "resident": resident,
                    "order_before": order,
                    "order_after": new_order,
                }
                dist[new_order] = (next_peak, steps + 1, path + (i,), order, edge)
                heap.append((next_peak, steps + 1, path + (i,), new_order))
                heap.sort()

    if target not in dist:  # pragma: no cover - 排列图必然连通
        raise RuntimeError("未能到达目标顺序")

    # 回溯路径。
    chain: list[dict] = []
    cursor = target
    while dist[cursor][3] is not None:
        _, _, _, parent, edge = dist[cursor]
        chain.append(edge)
        cursor = parent
    chain.reverse()

    swap_steps: list[SwapStep] = []
    for edge in chain:
        swap_steps.append(
            SwapStep(
                index=edge["index"],
                upper_variable=edge["order_before"][edge["index"]],
                lower_variable=edge["order_before"][edge["index"] + 1],
                order_before=edge["order_before"],
                order_after=edge["order_after"],
                created_node_ids=_ids(edge["created"]),
                reclaimed_node_ids=_ids(edge["reclaimed"]),
                resident_node_ids=_ids(edge["resident"]),
            )
        )

    target_bdd = cached_bdd[target]
    target_reach = cached_reach[target]

    # 发布：旧批次读完，释放旧图独占节点；公用节点仍被新根持有。
    final_released = old_reach - target_reach
    final_resident = len(target_reach)
    peak_resident = max(dist[target][0], final_resident)

    # 沿最终路径用全部赋值核对每个状态与旧图语义相同。
    assignments_checked = 0
    check_order = start
    check_bdd = bdd
    root_names = list(bdd.roots)
    if not equivalent(check_bdd, check_bdd, root_names):  # pragma: no cover - 自反
        raise RuntimeError("内部错误：起始 BDD 自等价检查失败")
    for edge in chain:
        check_order = edge["order_after"]
        check_bdd = cached_bdd[check_order]
        if not equivalent(bdd, check_bdd, root_names):
            raise RuntimeError(f"交换到 {check_order} 后语义发生变化")
        assignments_checked += 2 ** len(start)

    feasible = capacity is None or peak_resident <= capacity
    return ReorderPlan(
        feasible=feasible,
        capacity=capacity,
        initial_order=start,
        target_order=target,
        initial_resident=initial_resident,
        peak_resident=peak_resident,
        final_resident=final_resident,
        steps=tuple(swap_steps),
        final_released_node_ids=_ids(final_released),
        states_explored=explored,
        assignments_checked=assignments_checked,
        target_bdd=target_bdd,
    )
