"""规划求解：分支定界精确搜索。

目标按字典序：
  1. 最大化已接入申请的总优先权；
  2. 在总优先权最大的方案中，最小化使用的转换槽总数。

同为最优时按确定性的搜索顺序取先找到的方案（申请按 优先权降序、标识升序
排列；同一申请的候选方案按 槽数、路径、波长 字典序排列），因此同一输入
必然得到同一输出。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Tuple

from .model import (
    Lightpath,
    Network,
    NetworkError,
    Node,
    PlanResult,
    Request,
    Wavelength,
)

#: 即使独占全网资源，也没有任何端到端可行的逐跳波长方案
#: （典型情形：每段各自有空波长，但无公共波长且无可用转换）。
NO_FEASIBLE_PATH = "no_feasible_path"
#: 单独看存在可行方案，但在整体最优中因资源竞争未入选。
RESOURCE_CONTENTION = "resource_contention"


@dataclass(frozen=True)
class _Candidate:
    """某申请在某一候选路径上的一种端到端逐跳波长方案（仅扣除已有占用）。"""

    path: Tuple[Node, ...]
    wavelengths: Tuple[Wavelength, ...]
    conv_nodes: Tuple[Node, ...]  # 需要转换的节点（路径顺序，简单路径故无重复）
    link_waves: FrozenSet[Tuple[Node, Node, Wavelength]]

    @property
    def slots(self) -> int:
        return len(self.conv_nodes)


def _validate(network: Network, requests: List[Request]) -> None:
    seen = set()
    for r in requests:
        if r.rid in seen:
            raise NetworkError(f"申请标识重复: {r.rid!r}")
        seen.add(r.rid)
        if r.priority < 0:
            raise NetworkError(f"申请 {r.rid!r} 的优先权不能为负")
        for path in r.paths:
            path = tuple(path)
            if not path:
                raise NetworkError(f"申请 {r.rid!r} 存在空候选路径")
            if path[0] != r.source or path[-1] != r.target:
                raise NetworkError(
                    f"申请 {r.rid!r} 的候选路径起终点与申请不符: {path}"
                )
            if len(set(path)) != len(path):
                raise NetworkError(f"申请 {r.rid!r} 的候选路径不是简单路径: {path}")
            for u, v in zip(path, path[1:]):
                if (u, v) not in network.links:
                    raise NetworkError(
                        f"申请 {r.rid!r} 的候选路径经过未知光纤段 {u}->{v}"
                    )


def _enumerate_path(network: Network, path: Tuple[Node, ...]) -> List[_Candidate]:
    """枚举一条候选路径上所有满足连续性/转换约束且避开已有占用的波长方案。"""
    hops = list(zip(path, path[1:]))
    results: List[_Candidate] = []
    assign: List[Wavelength] = []

    def dfs(i: int) -> None:
        if i == len(hops):
            waves = tuple(assign)
            conv_nodes = tuple(
                path[k] for k in range(1, len(path) - 1) if waves[k - 1] != waves[k]
            )
            results.append(
                _Candidate(
                    path=path,
                    wavelengths=waves,
                    conv_nodes=conv_nodes,
                    link_waves=frozenset(
                        (u, v, w) for (u, v), w in zip(hops, waves)
                    ),
                )
            )
            return
        u, v = hops[i]
        for w in network.wavelengths:
            if (u, v, w) in network.occupied:
                continue  # 已有专线占用，必须保留
            if i > 0:
                prev = assign[i - 1]
                if w != prev:
                    node = path[i]
                    conv = network.converters.get(node)
                    if conv is None or (prev, w) not in conv.pairs:
                        continue  # 普通中继必须沿用入波长；转换对需在清单内
                    if conv.slots - conv.used_slots < 1:
                        continue  # 该站没有剩余转换槽
            assign.append(w)
            dfs(i + 1)
            assign.pop()

    dfs(0)
    return results


def _enumerate_candidates(network: Network, request: Request) -> List[_Candidate]:
    found: set[_Candidate] = set()
    for path in request.paths:
        found.update(_enumerate_path(network, tuple(path)))
    return sorted(found, key=lambda c: (c.slots, c.path, c.wavelengths))


def plan(network: Network, requests: Iterable[Request]) -> PlanResult:
    """为一批专线申请同时规划路径与逐跳波长。

    字典序目标：先最大化接入总优先权，再最小化转换槽总数。
    已有专线占用与转换器已用槽数始终保留。
    """
    requests = list(requests)
    _validate(network, requests)

    cand: Dict[str, List[_Candidate]] = {
        r.rid: _enumerate_candidates(network, r) for r in requests
    }

    order = sorted(requests, key=lambda r: (-r.priority, r.rid))
    n = len(order)
    suffix = [0] * (n + 1)  # suffix[i] = 第 i..n-1 个申请的优先权之和（上界用）
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] + order[i].priority

    capacity = {
        node: c.slots - c.used_slots for node, c in network.converters.items()
    }
    used_lw: set[Tuple[Node, Node, Wavelength]] = set()
    node_used: Dict[Node, int] = {}
    chosen: List[Tuple[str, _Candidate]] = []

    best_prio = -1
    best_slots = 0
    best_chosen: List[Tuple[str, _Candidate]] = []

    def dfs(i: int, prio: int, slots: int) -> None:
        nonlocal best_prio, best_slots, best_chosen
        bound = prio + suffix[i]
        if bound < best_prio or (bound == best_prio and slots >= best_slots):
            return  # 之后槽数只会增加，无法严格更优
        if i == n:
            best_prio = prio
            best_slots = slots
            best_chosen = list(chosen)
            return
        r = order[i]
        # 分支一：以某个可行候选方案接入该申请
        for c in cand[r.rid]:
            if c.link_waves & used_lw:
                continue  # 与已选线路在某段同波长冲突
            if any(
                node_used.get(nd, 0) + 1 > capacity.get(nd, 0) for nd in c.conv_nodes
            ):
                continue  # 转换槽超限
            used_lw.update(c.link_waves)
            for nd in c.conv_nodes:
                node_used[nd] = node_used.get(nd, 0) + 1
            chosen.append((r.rid, c))
            dfs(i + 1, prio + r.priority, slots + c.slots)
            chosen.pop()
            for nd in c.conv_nodes:
                node_used[nd] -= 1
            used_lw.difference_update(c.link_waves)
        # 分支二：放弃该申请
        dfs(i + 1, prio, slots)

    dfs(0, 0, 0)

    admitted: Dict[str, Lightpath] = {}
    slot_usage: Dict[Node, int] = {}
    for rid, c in best_chosen:
        admitted[rid] = Lightpath(c.path, c.wavelengths)
        for nd in c.conv_nodes:
            slot_usage[nd] = slot_usage.get(nd, 0) + 1

    rejected: Dict[str, str] = {}
    for r in requests:
        if r.rid not in admitted:
            rejected[r.rid] = (
                NO_FEASIBLE_PATH if not cand[r.rid] else RESOURCE_CONTENTION
            )

    return PlanResult(
        admitted=admitted,
        rejected=rejected,
        total_priority=sum(r.priority for r in requests if r.rid in admitted),
        total_slots=sum(slot_usage.values()),
        slot_usage=slot_usage,
    )
