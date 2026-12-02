"""底层网络流原语：Dinic 最大流与带下界可行流。

仅依赖标准库，所有容量均为非负整数。节点以 0 开始的整数编号，
调用方负责把业务对象映射到节点号。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class Edge:
    """网络流边。

    ``cap`` 为当前剩余容量；初始容量记在 ``initial_cap``。
    反边以同一条目的相反方向存在（Dinic 标准邻接表写法）。
    """

    to: int
    cap: int
    initial_cap: int
    rev: int
    key: Optional[Tuple[str, str]] = None  # 业务键


class Dinic:
    def __init__(self, n: int) -> None:
        self.n = n
        self.graph: List[List[Edge]] = [[] for _ in range(n)]

    def add_edge(
        self,
        u: int,
        v: int,
        cap: int,
        key: Optional[Tuple[str, str]] = None,
    ) -> Edge:
        fwd = Edge(to=v, cap=cap, initial_cap=cap,
                   rev=len(self.graph[v]), key=key)
        rev = Edge(to=u, cap=0, initial_cap=0,
                   rev=len(self.graph[u]), key=key)
        self.graph[u].append(fwd)
        self.graph[v].append(rev)
        return fwd

    def bfs_level(self, s: int, t: int) -> List[int]:
        level = [-1] * self.n
        level[s] = 0
        q = deque([s])
        while q:
            u = q.popleft()
            for e in self.graph[u]:
                if e.cap > 0 and level[e.to] < 0:
                    level[e.to] = level[u] + 1
                    q.append(e.to)
        return level

    def _dfs(self, u: int, t: int, pushed: int, level: List[int],
             it: List[int]) -> int:
        if u == t:
            return pushed
        while it[u] < len(self.graph[u]):
            e = self.graph[u][it[u]]
            if e.cap > 0 and level[e.to] == level[u] + 1:
                d = self._dfs(e.to, t, min(pushed, e.cap), level, it)
                if d > 0:
                    e.cap -= d
                    self.graph[e.to][e.rev].cap += d
                    return d
            it[u] += 1
        return 0

    def max_flow(self, s: int, t: int) -> int:
        flow = 0
        INF = 10**18
        while True:
            level = self.bfs_level(s, t)
            if level[t] < 0:
                return flow
            it = [0] * self.n
            while True:
                f = self._dfs(s, t, INF, level, it)
                if f == 0:
                    break
                flow += f

    def residual_adjacency(self) -> List[List[int]]:
        """返回残量图（剩余容量 > 0 的弧）的邻接表。"""
        adj: List[List[int]] = [[] for _ in range(self.n)]
        for u, edges in enumerate(self.graph):
            for e in edges:
                if e.cap > 0:
                    adj[u].append(e.to)
        return adj


def kosaraju_scc(adj: List[List[int]]) -> List[int]:
    """Kosaraju 强连通分量，返回每个节点的分量号。"""
    n = len(adj)
    visited = [False] * n
    order: List[int] = []

    def dfs1(u: int) -> None:
        stack = [(u, 0)]
        visited[u] = True
        while stack:
            node, idx = stack[-1]
            if idx < len(adj[node]):
                nxt = adj[node][idx]
                stack[-1] = (node, idx + 1)
                if not visited[nxt]:
                    visited[nxt] = True
                    stack.append((nxt, 0))
            else:
                order.append(node)
                stack.pop()

    for i in range(n):
        if not visited[i]:
            dfs1(i)

    radj: List[List[int]] = [[] for _ in range(n)]
    for u in range(n):
        for v in adj[u]:
            radj[v].append(u)

    comp = [-1] * n
    cid = 0
    for start in reversed(order):
        if comp[start] != -1:
            continue
        comp[start] = cid
        stack = [start]
        while stack:
            u = stack.pop()
            for v in radj[u]:
                if comp[v] == -1:
                    comp[v] = cid
                    stack.append(v)
        cid += 1
    return comp


@dataclass
class LowerBoundResult:
    feasible: bool
    dinic: Dinic
    # 每条原始边对应的 (起点, 在 graph[u] 中的下标)，便于读取实际流量
    edge_refs: List[Tuple[int, int]]
    s_node: int
    t_node: int
    demand: int


def lower_bound_feasible_flow(
    n: int,
    arcs: List[Tuple[int, int, int, int, Optional[Tuple[str, str]]]],
    s: int,
    t: int,
) -> LowerBoundResult:
    """带下界的可行流。

    arcs 元素为 ``(u, v, lower, upper, key)``，要求 ``0 <= lower <= upper``。
    节点号区间为 [0, n)；``s``、``t`` 是业务源汇。内部新增超源 SS、超汇 ST，
    并加一条 T->S 的无限容量弧把开放式 s-t 流转成循环流。

    实际弧流量 = lower + (initial_cap - 剩余 cap)，由调用方自行读取。
    """
    ss = n
    st = n + 1
    dinic = Dinic(n + 2)
    demand = [0] * (n + 2)
    edge_refs: List[Tuple[int, int]] = []

    INF = 10**12
    for u, v, low, high, key in arcs:
        if low > high or low < 0:
            raise ValueError(f"非法容量界 [{low}, {high}]：{key}")
        fwd = dinic.add_edge(u, v, high - low, key=key)
        edge_refs.append((u, dinic.graph[u].index(fwd)))
        demand[u] -= low
        demand[v] += low

    dinic.add_edge(t, s, INF, key=("meta", "T->S"))

    total_demand = 0
    for i in range(n):
        if demand[i] > 0:
            dinic.add_edge(ss, i, demand[i], key=("meta", f"SS->{i}"))
            total_demand += demand[i]
        elif demand[i] < 0:
            dinic.add_edge(i, st, -demand[i], key=("meta", f"{i}->ST"))

    got = dinic.max_flow(ss, st)
    return LowerBoundResult(
        feasible=(got == total_demand),
        dinic=dinic,
        edge_refs=edge_refs,
        s_node=s,
        t_node=t,
        demand=total_demand,
    )


def arc_flow(result: LowerBoundResult,
             arc_index: int, lower: int) -> int:
    """读取 lower_bound_feasible_flow 中第 arc_index 条弧的实际流量。"""
    u, idx = result.edge_refs[arc_index]
    e = result.dinic.graph[u][idx]
    return lower + (e.initial_cap - e.cap)
