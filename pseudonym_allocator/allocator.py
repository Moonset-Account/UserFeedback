"""匿名送审化名分配器。

见 README.md 获取完整形式化说明。公开入口为 :func:`allocate`。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Hashable, Mapping, Optional, Sequence

__all__ = [
    "Change",
    "ConflictChain",
    "Solution",
    "allocate",
]

MAX_PARAGRAPHS = 8


@dataclass(frozen=True)
class Change:
    """一次段落边界上的化名更换记录。"""

    paragraph: int
    author: Hashable
    previous_name: Optional[str]
    new_name: str
    cost: int


@dataclass(frozen=True)
class ConflictChain:
    """不可行时，导致禁止关联的一条关联链。"""

    forbidden_pair: tuple
    chain: tuple
    paragraphs: tuple


@dataclass(frozen=True)
class Solution:
    """分配结果。

    feasible 为 False 时 assignment/changes 为空、total_cost 为 None，
    具体原因见 conflict。
    """

    feasible: bool
    assignment: dict = field(default_factory=dict)
    names_by_paragraph: list = field(default_factory=list)
    total_cost: Optional[int] = None
    changes: list = field(default_factory=list)
    conflict: Optional[ConflictChain] = None


class _RollbackDSU:
    """带快照回滚的并查集，合并时可直接检测禁止对连通。

    不做路径压缩，保证回滚后结构完全复原。
    """

    def __init__(self, nodes: Sequence, forbidden: Mapping):
        self._parent = {n: n for n in nodes}
        self._size = {n: 1 for n in nodes}
        self._members = {n: {n} for n in nodes}
        self._forbidden = forbidden  # node -> set(不可同分量的 node)
        self._history: list = []

    def find(self, x):
        while self._parent[x] != x:
            x = self._parent[x]
        return x

    def union(self, a, b):
        """合并 a、b。

        返回 (status, conflict)：
        - status="same"：原本已连通，结构无变化；
        - status="merged"：成功合并，可用 :meth:`rollback` 撤销；
        - status="conflict"：合并后出现禁止对，结构已自动回滚，
          conflict 给出触发的禁止对。
        """
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return "same", None
        if self._size[ra] < self._size[rb]:
            ra, rb = rb, ra
        snapshot = (rb, ra, self._size[ra], self._members[ra])
        self._parent[rb] = ra
        self._size[ra] += self._size[rb]
        self._members[ra] = self._members[ra] | self._members[rb]

        conflict = None
        for x in self._members[rb]:
            for y in self._forbidden.get(x, ()):  # noqa: SIM118 - 普通 dict 查询
                if self.find(y) == ra and y in self._members[ra]:
                    conflict = (x, y)
                    break
            if conflict is not None:
                break
        if conflict is not None:
            # 立即回滚，不留历史；调用方不得再调 rollback。
            self._parent[rb] = rb
            self._size[ra] = snapshot[2]
            self._members[ra] = snapshot[3]
            return "conflict", conflict
        self._history.append(snapshot)
        return "merged", None

    def rollback(self) -> None:
        rb, ra, old_size, old_members = self._history.pop()
        self._parent[rb] = rb
        self._size[ra] = old_size
        self._members[ra] = old_members


def _bfs_chain(adj: Mapping, src, dst) -> list:
    """在已知关系图上求 src 到 dst 的最短节点链。"""
    if src == dst:
        return [src]
    prev = {src: None}
    queue = deque([src])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt in prev:
                continue
            prev[nxt] = cur
            if nxt == dst:
                chain = [dst]
                while prev[chain[-1]] is not None:
                    chain.append(prev[chain[-1]])
                chain.reverse()
                return chain
            queue.append(nxt)
    raise RuntimeError("内部错误：禁止对已连通却找不到关联链")  # pragma: no cover


def _normalize_cost(change_cost, n_paragraphs: int) -> list:
    """返回每段边界（下标 1..n-1）的校对成本，下标 0 占位为 0。"""
    if isinstance(change_cost, int):
        if change_cost < 0:
            raise ValueError("change_cost 不能为负数")
        return [0] + [change_cost] * max(0, n_paragraphs - 1)
    if isinstance(change_cost, Mapping):
        n_bounds = max(0, n_paragraphs - 1)
        expected = set(range(1, n_paragraphs))
        given = set(change_cost)
        if given != expected:
            raise ValueError(
                f"映射式成本必须覆盖全部边界 {sorted(expected)}，"
                f"实际给出 {sorted(given)}"
            )
        costs = [0] * n_paragraphs
        for key, value in change_cost.items():
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"边界 {key} 的成本必须是非负整数")
            costs[key] = value
        return costs
    if isinstance(change_cost, Sequence):
        seq = list(change_cost)
        if len(seq) != max(0, n_paragraphs - 1):
            raise ValueError(
                f"边界成本序列长度应为 {max(0, n_paragraphs - 1)}，实际为 {len(seq)}"
            )
        if any((not isinstance(v, int)) or v < 0 for v in seq):
            raise ValueError("边界成本必须全部为非负整数")
        return [0] + seq
    raise TypeError("change_cost 必须是 int、Mapping 或 Sequence")


def allocate(
    paragraphs: Sequence[Sequence[Hashable]],
    forbidden_pairs: Sequence = (),
    known_links: Sequence = (),
    change_cost=1,
    name_prefix: str = "P",
) -> Solution:
    """为最多八段的小稿分配送审化名。

    参数
    ----
    paragraphs:
        每段为作者标识序列（作者标识需可哈希），段内不可重复，段数 1..8。
    forbidden_pairs:
        明确禁止被读者关联的跨段出现对，每项为 ((段, 作者), (段, 作者))。
    known_links:
        已公布的同人关系（跨段出现对），读者可据此传递关联。
    change_cost:
        段落边界换名的校对成本：非负整数表示统一成本；也可传长度
        len(paragraphs)-1 的序列，或以段落号为键的映射逐边界指定。
    name_prefix:
        化名前缀，默认 "P"，生成 P1、P2 ……

    返回
    ----
    :class:`Solution`。可行时给出最优（换名总成本最低）分配与逐次换名记录；
    不可行时 conflict 给出导致关联的出现链与段落链。
    """
    if not isinstance(paragraphs, Sequence) or isinstance(paragraphs, (str, bytes)):
        raise TypeError("paragraphs 必须是序列")
    n = len(paragraphs)
    if n == 0:
        raise ValueError("至少需要一个段落")
    if n > MAX_PARAGRAPHS:
        raise ValueError(f"段落数最多为 {MAX_PARAGRAPHS}，实际为 {n}")

    normalized: list[list] = []
    for p, para in enumerate(paragraphs):
        if not isinstance(para, Sequence) or isinstance(para, (str, bytes)):
            raise TypeError(f"段落 {p} 必须是作者序列")
        if len(para) == 0:
            raise ValueError(f"段落 {p} 为空")
        row = list(para)
        if len(set(row)) != len(row):
            raise ValueError(f"段落 {p} 内存在重复作者")
        normalized.append(row)

    boundary_cost = _normalize_cost(change_cost, n)
    if not isinstance(name_prefix, str) or not name_prefix:
        raise ValueError("name_prefix 必须是非空字符串")

    nodes = [(p, a) for p, row in enumerate(normalized) for a in row]
    node_set = set(nodes)

    def _check_pair(pair, label):
        if (
            not isinstance(pair, Sequence)
            or len(pair) != 2
            or any(not isinstance(x, Sequence) or len(x) != 2 for x in pair)
        ):
            raise ValueError(f"{label} 必须是 ((段, 作者), (段, 作者)) 形式")
        u, v = tuple(pair[0]), tuple(pair[1])
        if u not in node_set or v not in node_set:
            raise ValueError(f"{label} 引用了不存在的出现: {pair!r}")
        if u == v:
            raise ValueError(f"{label} 的两端不能是同一出现: {pair!r}")
        return u, v

    forbidden_map: dict = {}
    forbidden_list: list = []
    for pair in forbidden_pairs:
        u, v = _check_pair(pair, "forbidden_pairs")
        forbidden_list.append((u, v))
        forbidden_map.setdefault(u, set()).add(v)
        forbidden_map.setdefault(v, set()).add(u)

    adj: dict = {}
    checked_links = []
    for pair in known_links:
        u, v = _check_pair(pair, "known_links")
        if u[0] == v[0]:
            raise ValueError(
                f"known_links 只能连接不同段落的出现: {pair!r}（同段异人必须异名）"
            )
        checked_links.append((u, v))
        adj.setdefault(u, set()).add(v)
        adj.setdefault(v, set()).add(u)

    # 搜索前先合并已知同人关系；若禁止对已被连通，则问题本身不可行。
    base = _RollbackDSU(nodes, forbidden_map)
    for u, v in checked_links:
        status, conflict = base.union(u, v)
        if conflict is not None:
            x, y = conflict
            # 找到输入中对应的禁止对，使链方向与书写方向一致
            pair = next(
                (
                    (fu, fv)
                    for fu, fv in forbidden_list
                    if {fu, fv} == {x, y}
                ),
                (x, y),
            )
            src, dst = pair
            chain = _bfs_chain(adj, src, dst)
            seen, para_chain = set(), []
            for occ in chain:
                if occ[0] not in seen:
                    seen.add(occ[0])
                    para_chain.append(occ[0])
            return Solution(
                feasible=False,
                conflict=ConflictChain(
                    forbidden_pair=pair,
                    chain=tuple(chain),
                    paragraphs=tuple(para_chain),
                ),
            )

    # ---- 回溯搜索：逐段、逐作者枚举“沿用旧名 / 启用新名” ----
    # 新名 ID 全局单调递增，保证不同段落启用的“新化名”绝不相同。
    name_of: dict = {}
    best_cost = [float("inf")]
    best_assignment: list[Optional[dict]] = [None]
    memo: dict = {}
    inf = float("inf")
    id_counter = [0]

    def state_key(p: int):
        done = [
            (node, name_of[node])
            for q in range(p)
            for a in normalized[q]
            for node in [(q, a)]
        ]
        return (p, tuple(done))

    def dfs(p: int, current_cost: int) -> None:
        if current_cost >= best_cost[0]:
            return
        if p == n:
            best_cost[0] = current_cost
            best_assignment[0] = dict(name_of)
            return
        key = state_key(p)
        if memo.get(key, inf) <= current_cost:
            return
        memo[key] = current_cost

        row = normalized[p]
        para_nodes = [(p, a) for a in row]
        previous_row = set(normalized[p - 1]) if p > 0 else set()

        def enumerate_positions(i: int, used_names: set, cost_here: int):
            if current_cost + cost_here >= best_cost[0]:
                return
            if i == len(para_nodes):
                dfs(p + 1, current_cost + cost_here)
                return
            node = para_nodes[i]
            author = node[1]

            # 选项 1：沿用上一段同名（零成本，优先尝试以便尽快得到上界）。
            if p > 0 and author in previous_row:
                kept = name_of[(p - 1, author)]
                if kept not in used_names:
                    status, conflict = base.union(node, (p - 1, author))
                    if conflict is None:
                        name_of[node] = kept
                        used_names.add(kept)
                        enumerate_positions(i + 1, used_names, cost_here)
                        used_names.discard(kept)
                        del name_of[node]
                    if status == "merged":
                        base.rollback()

            # 选项 2：启用全新化名。仅当作者在上一段也出现时，
            # 这才算一次“边界换名”并支付该边界成本；首次出现免费。
            fresh = id_counter[0]
            id_counter[0] += 1
            fresh_cost = (
                boundary_cost[p] if p > 0 and author in previous_row else 0
            )
            name_of[node] = fresh
            used_names.add(fresh)
            enumerate_positions(i + 1, used_names, cost_here + fresh_cost)
            used_names.discard(fresh)
            del name_of[node]
            id_counter[0] -= 1

        enumerate_positions(0, set(), 0)

    dfs(0, 0)

    if best_assignment[0] is None:  # pragma: no cover - 新名方案理论上总能成功
        raise RuntimeError("内部错误：搜索未找到可行方案")

    canonical = best_assignment[0]
    rendered = {node: f"{name_prefix}{idx + 1}" for node, idx in canonical.items()}
    names_by_paragraph = [
        [rendered[(p, a)] for a in row] for p, row in enumerate(normalized)
    ]

    changes: list[Change] = []
    total = 0
    for p in range(1, n):
        for a in normalized[p]:
            if a not in normalized[p - 1]:
                continue
            prev_name = rendered[(p - 1, a)]
            new_name = rendered[(p, a)]
            if prev_name != new_name:
                c = boundary_cost[p]
                total += c
                changes.append(
                    Change(
                        paragraph=p,
                        author=a,
                        previous_name=prev_name,
                        new_name=new_name,
                        cost=c,
                    )
                )
    assert total == best_cost[0]

    return Solution(
        feasible=True,
        assignment=rendered,
        names_by_paragraph=names_by_paragraph,
        total_cost=best_cost[0],
        changes=changes,
    )
