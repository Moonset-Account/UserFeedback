"""带边上下界（lower/upper 容量）的最小费用流。

只使用 Python 标准库。算法分两个阶段：

1. **可行性（Dinic 最大流）**。对每条边 ``(u, v, lower, upper, cost)`` 先
   假定 ``lower`` 单位流量已流通，残量图中只保留容量 ``upper - lower``
   的弧；节点平衡量 ``balance[v] = 入边下界和 - 出边下界和``。新增超源
   ``ss``、超汇 ``tt``：``balance > 0`` 的节点补 ``ss -> 节点``，
   ``balance < 0`` 的节点补 ``节点 -> tt``；显式源汇问题再补一条无限
   容量的 ``t -> s`` 回流边。Dinic 能把超源流量全部送出当且仅当原问题
   存在满足全部下界的可行流。
2. **最优性（严格负费用环消除）**。可行流的残量图中，每个负费用环都
   对应一次降低总费用的环流调整。反复用 n 轮 Bellman-Ford 检测负环并
   沿环增广，直到不存在严格负环。容量均为非负整数，每次严格负环增广
   都严格降低总费用，残量状态有限，因此必然终止；零费用环不改善目标，
   显式跳过。

最终总费用直接由各外部边的最终流量乘以费用求和得到，避免分阶段记账
的累计误差。费用允许为负数或浮点数。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class Edge:
    """一条（带下界的）边的外部描述与解后流量。"""

    u: int
    v: int
    lower: int
    upper: int
    cost: float
    key: object = None
    # 求解后填充：最终通过该边的总流量（含下界部分）。
    flow: int = 0


class _Arc:
    __slots__ = ("to", "rev", "cap", "cost", "edge")

    def __init__(self, to, rev, cap, cost, edge=None):
        self.to = to
        self.rev = rev
        self.cap = cap
        self.cost = cost
        self.edge = edge


class BoundedMinCostFlow:
    """构造一个带边上下界的最小费用流问题并求解。"""

    def __init__(self, n: int):
        self.n = n
        self.edges: List[Edge] = []

    def add_edge(
        self,
        u: int,
        v: int,
        lower: int,
        upper: int,
        cost: float,
        key: object = None,
    ) -> Edge:
        if lower < 0 or upper < lower:
            raise ValueError(f"非法容量区间 [{lower}, {upper}]")
        e = Edge(u=u, v=v, lower=lower, upper=upper, cost=cost, key=key)
        self.edges.append(e)
        return e

    # ------------------------------------------------------------------
    def solve(
        self,
        source: Optional[int] = None,
        sink: Optional[int] = None,
    ) -> Optional[float]:
        """求解。

        :param source: 源点下标；为 ``None`` 时按纯环流处理
        :param sink: 汇点下标（与 source 同时给出）
        :returns: 最小总费用；不可行返回 ``None``
        """
        if (source is None) != (sink is None):
            raise ValueError("source 与 sink 必须同时给出或同时省略")

        n = self.n
        ss = n
        tt = n + 1
        graph: List[List[_Arc]] = [[] for _ in range(n + 2)]
        balance = [0] * n

        def add_arc(u, v, cap, cost, edge=None):
            forward = _Arc(v, len(graph[v]), cap, cost, edge)
            backward = _Arc(u, len(graph[u]), 0, -cost, edge)
            graph[u].append(forward)
            graph[v].append(backward)
            return forward

        residual_arcs: List[Tuple[Edge, "_Arc"]] = []
        for e in self.edges:
            balance[e.v] += e.lower
            balance[e.u] -= e.lower
            arc = add_arc(e.u, e.v, e.upper - e.lower, e.cost, edge=e)
            residual_arcs.append((e, arc))

        if source is not None:
            # 回流边：外部不可见，不参与流量回填。
            add_arc(sink, source, 10**12, 0)

        required = 0
        for node, b in enumerate(balance):
            if b > 0:
                add_arc(ss, node, b, 0)
                required += b
            elif b < 0:
                add_arc(node, tt, -b, 0)

        # 1) 可行性：Dinic 最大流满足全部超源/超汇平衡。
        if self._max_flow(graph, ss, tt) != required:
            return None

        # 2) 最优性：严格负费用环消除。
        self._cancel_negative_cycles(graph)

        # 3) 回填外部边流量 = 下界 + 残量弧已用容量，并直接重算总费用。
        total_cost = 0.0
        for e, arc in residual_arcs:
            e.flow = e.lower + ((e.upper - e.lower) - arc.cap)
            total_cost += e.flow * e.cost
        return total_cost

    # ------------------------------------------------------------------
    @staticmethod
    def _max_flow(graph: List[List[_Arc]], s: int, t: int) -> int:
        """Dinic 最大流（容量均为非负整数）。"""
        n = len(graph)
        total = 0
        inf = 10**18
        while True:
            level = [-1] * n
            level[s] = 0
            q = deque([s])
            while q:
                u = q.popleft()
                for arc in graph[u]:
                    if arc.cap > 0 and level[arc.to] < 0:
                        level[arc.to] = level[u] + 1
                        q.append(arc.to)
            if level[t] < 0:
                return total
            it = [0] * n

            def dfs(u, pushed_flow):
                if u == t:
                    return pushed_flow
                while it[u] < len(graph[u]):
                    arc = graph[u][it[u]]
                    if arc.cap > 0 and level[arc.to] == level[u] + 1:
                        d = dfs(arc.to, min(pushed_flow, arc.cap))
                        if d:
                            arc.cap -= d
                            graph[arc.to][arc.rev].cap += d
                            return d
                    it[u] += 1
                return 0

            while True:
                pushed_flow = dfs(s, inf)
                if not pushed_flow:
                    break
                total += pushed_flow

    @staticmethod
    def _cancel_negative_cycles(graph: List[List[_Arc]]) -> None:
        """反复检测并增广残量图中的严格负费用环，直到不存在为止。"""
        n = len(graph)
        eps = 1e-12
        # 残量状态有限（整数容量），严格负环每次都严格降费，设一个宽松
        # 的迭代上限作为防御性兜底；正常情况下远不会触达。
        max_iterations = 10000
        for _ in range(max_iterations):
            # 所有节点距离初始化为 0，使任意连通分量里的负环都能被发现。
            dist = [0.0] * n
            pred_v = [-1] * n
            pred_a = [-1] * n
            relaxed_node = -1
            for _ in range(n):
                relaxed_node = -1
                for u in range(n):
                    base = dist[u]
                    for idx, arc in enumerate(graph[u]):
                        if arc.cap > 0 and dist[arc.to] > base + arc.cost:
                            dist[arc.to] = base + arc.cost
                            pred_v[arc.to] = u
                            pred_a[arc.to] = idx
                            relaxed_node = arc.to
                if relaxed_node == -1:
                    break
            if relaxed_node == -1:
                return  # 已无负环，当前流即最小费用流。

            # 沿前驱链回溯 n 步，定位环上一个节点，再收集整环。
            x = relaxed_node
            for _ in range(n):
                x = pred_v[x]
            cycle_arcs = []
            y = x
            while True:
                u = pred_v[y]
                cycle_arcs.append((u, pred_a[y]))
                y = u
                if y == x:
                    break

            cycle_cost = sum(graph[u][idx].cost for u, idx in cycle_arcs)
            if cycle_cost >= -eps:
                # 零费用（或数值误差造成的非负）环不改善目标，停止。
                return

            bottleneck = min(graph[u][idx].cap for u, idx in cycle_arcs)
            for u, idx in cycle_arcs:
                arc = graph[u][idx]
                arc.cap -= bottleneck
                graph[arc.to][arc.rev].cap += bottleneck
        raise RuntimeError("负环消除超过迭代上限，未能收敛")


def edge_flows(flow: BoundedMinCostFlow) -> List[Tuple[object, int]]:
    """便捷工具：返回 ``(key, 最终流量)`` 列表。"""
    return [(e.key, e.flow) for e in flow.edges]
