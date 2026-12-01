"""合并求解器。

搜索策略（规模受合并后至多 8 级约束，输入均为小型合成数据）：

1. 将 ``recognize`` 边的等价闭包选择建模为并查集划分枚举，剪去
   同侧标签同块、违反 ``distinguish`` 的划分；
2. 按“引入中间等级数 k”从少到多枚举中间等级子集与划分；
3. 固定划分后，共同体系的骨架由两侧原始闭包嵌入得到（R0），
   再在 ``allowed_relations`` 投影出的候选边上做取舍 DFS，
   增量维护传递闭包，剪去环、同侧新增流向、越出允许集合的可达对；
4. 叶节点核验“共同体系是格”与两侧原有 lub/glb 保持；
5. 字典序最优 (新增等级数, 闭包新增非自反有序对数)，
   同费用按规范键确定性打破平局；
6. 无解时对全部约束做删除式极小不可满足核提取，并对核中每条约束
   复算“移除即有解”的证据。
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from .model import (
    ConflictCore,
    MergeTableRow,
    MergeResult,
    MergeSpec,
    Ref,
    SIDE_L,
    SIDE_M,
    SIDE_R,
)
from .poset import Poset

# ---------------------------------------------------------------------------
# 通用位集偏序工具
# ---------------------------------------------------------------------------


def _bit_vertices(mask: int) -> List[int]:
    out: List[int] = []
    while mask:
        low = mask & -mask
        out.append(low.bit_length() - 1)
        mask ^= low
    return out


def _lub(reach: Sequence[int], n: int, i: int, j: int) -> Optional[int]:
    ups = reach[i] & reach[j]
    if ups == 0:
        return None
    candidates = _bit_vertices(ups)
    for t in candidates:
        # t 是最小上界 ⇔ 每个共同上界 u 都满足 t <= u。
        if all((reach[t] >> u) & 1 for u in candidates):
            return t
    return None


def _glb(reach: Sequence[int], n: int, i: int, j: int) -> Optional[int]:
    # 共同下界：满足 k<=i 且 k<=j 的元素集合。
    lows_mask = 0
    for k in range(n):
        if (reach[k] >> i) & 1 and (reach[k] >> j) & 1:
            lows_mask |= 1 << k
    if lows_mask == 0:
        return None
    lows = _bit_vertices(lows_mask)
    for t in lows:
        # t 是最大下界 ⇔ 每个共同下界 u 都满足 u <= t。
        if all((reach[u] >> t) & 1 for u in lows):
            return t
    return None

def _is_lattice(reach: Sequence[int], n: int) -> bool:
    for i in range(n):
        for j in range(i, n):
            if _lub(reach, n, i, j) is None:
                return False
            if _glb(reach, n, i, j) is None:
                return False
    return True


def _close(n: int, reach: List[int]) -> List[int]:
    """对当前位集关系做 Floyd 闭包（假设无环）。"""
    for k in range(n):
        bit_k = 1 << k
        row_k = reach[k]
        for i in range(n):
            if reach[i] & bit_k:
                reach[i] |= row_k
    return reach


def _add_edge(reach: Sequence[int], a: int, b: int) -> Optional[List[int]]:
    """加入 a<=b 后的新闭包；成环返回 None。"""
    if (reach[b] >> a) & 1:
        return None
    n = len(reach)
    ancestors = [i for i in range(n) if (reach[i] >> a) & 1]
    desc_mask = 0
    for d in range(n):
        if (reach[b] >> d) & 1:
            desc_mask |= reach[d]
    new = list(reach)
    for i in ancestors:
        new[i] |= desc_mask
    return new


# ---------------------------------------------------------------------------
# 约束索引
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConstraintIndex:
    descriptions: Dict[str, str]
    # 侧别 -> 闭包有序对 (i, j) -> 约束 id
    order_ids: Dict[str, Dict[Tuple[int, int], str]]
    # 侧别 -> (id, i, j, lub 下标或 None, glb 下标或 None)
    joinmeet: Dict[str, List[Tuple[str, int, int, Optional[int], Optional[int]]]]
    distinguish: List[Tuple[str, Ref, Ref]]
    flow_sep: List[Tuple[str, str, Ref, Ref]]
    allow_id: str
    lattice_id: str
    size_id: str

    @property
    def all_ids(self) -> Tuple[str, ...]:
        ids: List[str] = []
        for side in (SIDE_L, SIDE_R):
            ids.extend(sorted(self.order_ids[side].values()))
        ids.extend(c[0] for c in self.joinmeet[SIDE_L])
        ids.extend(c[0] for c in self.joinmeet[SIDE_R])
        ids.extend(c[0] for c in self.distinguish)
        ids.extend(c[0] for c in self.flow_sep)
        ids.extend([self.allow_id, self.lattice_id, self.size_id])
        return tuple(ids)


def _ref_str(ref: Ref) -> str:
    return f"{ref[0]}:{ref[1]}"


def build_constraint_index(spec: MergeSpec, left: Poset, right: Poset) -> ConstraintIndex:
    descriptions: Dict[str, str] = {}
    order_ids: Dict[str, Dict[Tuple[int, int], str]] = {SIDE_L: {}, SIDE_R: {}}
    joinmeet: Dict[str, List[Tuple[str, int, int, Optional[int], Optional[int]]]] = {
        SIDE_L: [],
        SIDE_R: [],
    }
    flow_sep: List[Tuple[str, str, Ref, Ref]] = []

    for side, poset in (
        (SIDE_L, left),
        (SIDE_R, right),
    ):
        ref_ctor = lambda name, _s=side: (_s, name)
        n = poset.n
        for i in range(n):
            for j in range(n):
                if i != j and poset.le_index(i, j):
                    cid = f"ord:{side}:{poset.labels[i]}<={poset.labels[j]}"
                    order_ids[side][(i, j)] = cid
                    descriptions[cid] = (
                        f"保持{side}侧原有可流向关系 "
                        f"{poset.labels[i]} <= {poset.labels[j]}"
                    )
        for i in range(n):
            for j in range(i + 1, n):
                u = poset.lub(i, j)
                d = poset.glb(i, j)
                if u is None and d is None:
                    continue
                cid = f"joinmeet:{side}:{poset.labels[i]},{poset.labels[j]}"
                joinmeet[side].append((cid, i, j, u, d))
                u_name = poset.labels[u] if u is not None else "无"
                d_name = poset.labels[d] if d is not None else "无"
                descriptions[cid] = (
                    f"保持{side}侧 {poset.labels[i]} 与 {poset.labels[j]} "
                    f"已有的最小上界({u_name})/最大下界({d_name})"
                )
        # 同侧原先互不可达的标签对：禁止在共同体系中新增流向。
        for i in range(n):
            for j in range(i + 1, n):
                if not poset.le_index(i, j) and not poset.le_index(j, i):
                    cid = f"flowsep:{side}:{poset.labels[i]}||{poset.labels[j]}"
                    flow_sep.append(
                        (cid, side, ref_ctor(poset.labels[i]), ref_ctor(poset.labels[j]))
                    )
                    descriptions[cid] = (
                        f"禁止在{side}侧原本互不可达的 "
                        f"{poset.labels[i]} 与 {poset.labels[j]} 之间新增流向"
                    )

    distinguish: List[Tuple[str, Ref, Ref]] = []
    for a, b in sorted(spec.distinguish, key=lambda p: tuple(map(_ref_str, p))):
        cid = f"distinguish:{_ref_str(a)}!={_ref_str(b)}"
        distinguish.append((cid, a, b))
        descriptions[cid] = f"禁止互认，必须保持区分: {_ref_str(a)} != {_ref_str(b)}"

    allow_id = "allow:all"
    lattice_id = "lattice:all"
    size_id = f"size:max<={spec.max_levels}"
    descriptions[allow_id] = "共同体系的新增可达关系只能由 allowed_relations 产生"
    descriptions[lattice_id] = "共同体系中每对元素都必须有唯一的最小上界与最大下界（构成格）"
    descriptions[size_id] = f"合并后体系级数不超过 {spec.max_levels}"

    return ConstraintIndex(
        descriptions=descriptions,
        order_ids=order_ids,
        joinmeet=joinmeet,
        distinguish=distinguish,
        flow_sep=flow_sep,
        allow_id=allow_id,
        lattice_id=lattice_id,
        size_id=size_id,
    )


# ---------------------------------------------------------------------------
# 识别划分枚举（并查集 + 剪枝 + 规范化去重）
# ---------------------------------------------------------------------------


def _enumerate_partitions(
    spec: MergeSpec,
    universe: Tuple[Ref, ...],
    disabled: Set[str],
    cindex: ConstraintIndex,
) -> List[Tuple[FrozenSet[Ref], ...]]:
    parent = {ref: ref for ref in universe}

    def find(x: Ref) -> Ref:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    side_of = {ref: ref[0] for ref in universe}
    # 去重后的 recognize 边。
    edges = sorted(
        {tuple(sorted((a, b), key=_ref_str)) for a, b in spec.recognize},
        key=lambda p: (_ref_str(p[0]), _ref_str(p[1])),
    )
    active_distinguish = [
        (a, b) for cid, a, b in cindex.distinguish if cid not in disabled
    ]

    def blocks_of() -> Tuple[FrozenSet[Ref], ...]:
        groups: Dict[Ref, List[Ref]] = {}
        for ref in universe:
            groups.setdefault(find(ref), []).append(ref)
        return tuple(frozenset(group) for group in groups.values())

    seen: Set[Tuple[Ref, ...]] = set()
    results: List[Tuple[FrozenSet[Ref], ...]] = []

    def canonical() -> Tuple[Ref, ...]:
        roots = {ref: find(ref) for ref in universe}
        rep: Dict[Ref, Ref] = {}
        groups: Dict[Ref, List[Ref]] = {}
        for ref in universe:
            groups.setdefault(roots[ref], []).append(ref)
        for root, members in groups.items():
            r = min(members, key=_ref_str)
            for m in members:
                rep[m] = r
        return tuple(rep[ref] for ref in universe)

    def union_valid(x: Ref, y: Ref) -> bool:
        rx, ry = find(x), find(y)
        if rx == ry:
            return True
        # 注意：必须基于当前 find 结果重新收集块成员，不能缓存根，
        # 否则路径压缩后旧根会让成员集合计算不完整。
        gx = [r for r in universe if find(r) == rx]
        gy = [r for r in universe if find(r) == ry]
        merged = gx + gy
        sides = [side_of[r] for r in merged]
        if len(sides) != len(set(sides)):
            return False  # 同侧两个标签不得被等同
        for a, b in active_distinguish:
            if a in merged and b in merged:
                return False
        return True

    def dfs_edge(idx: int) -> None:
        if idx == len(edges):
            key = canonical()
            if key not in seen:
                seen.add(key)
                results.append(tuple(frozenset(b) for b in blocks_of()))
            return
        a, b = edges[idx]
        # 分支 1：不使用这条互认。
        dfs_edge(idx + 1)
        # 分支 2：等同（若合法）。
        if union_valid(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                # 始终把 b 的根挂到 a 的根下；两个方向都能得到同一等价类。
                parent[rb] = ra
                assert find(a) == find(b)
                dfs_edge(idx + 1)
                parent[rb] = rb
            else:
                # 已同根：识别闭包已包含该关系，继续处理后续边即可，
                # 不能提前返回，否则等价传递链会被截断。
                dfs_edge(idx + 1)

    dfs_edge(0)
    # 确定性顺序：块数少（识别更充分）的划分优先，块数相同按块结构排序。
    results.sort(
        key=lambda blocks: (
            len(blocks),
            tuple(sorted(tuple(sorted(b, key=_ref_str)) for b in blocks)),
        )
    )
    return results


# ---------------------------------------------------------------------------
# 主搜索
# ---------------------------------------------------------------------------


@dataclass
class _Solution:
    k: int
    extra: int
    element_refs: Tuple[Tuple[Ref, ...], ...]  # 每个元素包含的 Ref
    reach: Tuple[int, ...]
    baseline_pairs: FrozenSet[Tuple[int, int]]
    chosen_edges: Tuple[Tuple[int, int], ...]
    canonical_key: Tuple


class _Budget:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0

    def tick(self) -> None:
        self.used += 1
        if self.used > self.limit:
            raise SearchLimitErrorLocal(
                f"搜索节点预算耗尽 ({self.limit})，本次调用未能证毕"
            )


class SearchLimitErrorLocal(RuntimeError):
    pass


def M_ref(name: str) -> Ref:
    return (SIDE_M, name)


def _core_solve(
    spec: MergeSpec,
    disabled: Set[str],
    node_budget: int,
) -> Tuple[str, Optional[_Solution]]:
    """返回 ("sat", solution) 或 ("unsat", None)。"""
    spec.validate()
    left = spec.left.build()
    right = spec.right.build()
    cindex = build_constraint_index(spec, left, right)
    budget = _Budget(node_budget)

    universe: Tuple[Ref, ...] = tuple(
        [(SIDE_L, name) for name in left.labels]
        + [(SIDE_R, name) for name in right.labels]
    )
    partitions = _enumerate_partitions(spec, universe, disabled, cindex)

    all_mid = [M_ref(name) for name in spec.intermediates]
    size_enforced = cindex.size_id not in disabled
    lattice_enforced = cindex.lattice_id not in disabled
    allow_enforced = cindex.allow_id not in disabled

    best: Optional[_Solution] = None
    found_k: Optional[int] = None

    max_mid = len(all_mid)
    for k in range(0, max_mid + 1):
        if found_k is not None and k > found_k:
            break
        for mid_subset in itertools.combinations(all_mid, k):
            mid_set = set(mid_subset)
            for blocks in partitions:
                n_blocks = len(blocks)
                n_elem = n_blocks + k
                if size_enforced and n_elem > spec.max_levels:
                    continue
                sol = _solve_partition(
                    spec=spec,
                    left=left,
                    right=right,
                    cindex=cindex,
                    disabled=disabled,
                    blocks=blocks,
                    mid_subset=mid_subset,
                    mid_set=mid_set,
                    n_elem=n_elem,
                    budget=budget,
                    lattice_enforced=lattice_enforced,
                    allow_enforced=allow_enforced,
                )
                if sol is not None:
                    if (
                        best is None
                        or (sol.k, sol.extra) < (best.k, best.extra)
                        or (
                            (sol.k, sol.extra) == (best.k, best.extra)
                            and sol.canonical_key < best.canonical_key
                        )
                    ):
                        best = sol
                        found_k = k
        if found_k is not None:
            # k 已按升序枚举；同 k 的所有组合都已扫完，后续 k 严格更差。
            break
    if best is None:
        return "unsat", None
    return "sat", best


def _solve_partition(
    *,
    spec: MergeSpec,
    left: Poset,
    right: Poset,
    cindex: ConstraintIndex,
    disabled: Set[str],
    blocks: Tuple[FrozenSet[Ref], ...],
    mid_subset: Tuple[Ref, ...],
    mid_set: Set[Ref],
    n_elem: int,
    budget: _Budget,
    lattice_enforced: bool,
    allow_enforced: bool,
) -> Optional[_Solution]:
    # 元素 0..n_blocks-1 为识别块，其后为中间等级。
    element_refs: List[Tuple[Ref, ...]] = [
        tuple(sorted(b, key=_ref_str)) for b in blocks
    ]
    for m in mid_subset:
        element_refs.append((m,))
    ref_to_idx: Dict[Ref, int] = {}
    for idx, refs in enumerate(element_refs):
        for ref in refs:
            ref_to_idx[ref] = ref_to_idx.get(ref, idx)

    # ---- 骨架 R0：两侧原始闭包嵌入（受 ord 约束禁用影响）----
    reach0 = [1 << i for i in range(n_elem)]
    baseline_pairs: Set[Tuple[int, int]] = set()
    for side, poset in ((SIDE_L, left), (SIDE_R, right)):
        for (i, j), cid in cindex.order_ids[side].items():
            if cid in disabled:
                continue
            a = ref_to_idx[(side, poset.labels[i])]
            b = ref_to_idx[(side, poset.labels[j])]
            if a != b:
                reach0[a] |= 1 << b
                baseline_pairs.add((a, b))
    _close(n_elem, reach0)
    # 闭包推出的基线对同样记账。
    for i in range(n_elem):
        for j in range(n_elem):
            if i != j and (reach0[i] >> j) & 1:
                baseline_pairs.add((i, j))

    # ---- 同侧不可达对的禁止流向集合（双向）----
    forbidden: Set[Tuple[int, int]] = set()
    for cid, side, ra, rb in cindex.flow_sep:
        if cid in disabled:
            continue
        ia, ib = ref_to_idx[ra], ref_to_idx[rb]
        if ia == ib:
            continue  # 理论上不会发生（同侧不会被识别合并）
        forbidden.add((ia, ib))
        forbidden.add((ib, ia))

    # ---- 候选新增边 ----
    # 允许约束启用时：只能取 allowed_relations 的投影；
    # 允许约束被禁用（极小冲突核移除核验）时：任意不同元素间的对都可候选，
    # 仍受同侧禁止流向约束与骨架关系限制。
    candidate: Set[Tuple[int, int]] = set()
    if allow_enforced:
        edge_source = spec.allowed_relations
        for ra, rb in edge_source:
            if ra[0] == SIDE_M and ra not in mid_set:
                continue
            if rb[0] == SIDE_M and rb not in mid_set:
                continue
            a = ref_to_idx[ra]
            b = ref_to_idx[rb]
            if a == b or (reach0[a] >> b) & 1:
                continue
            candidate.add((a, b))
    else:
        for a in range(n_elem):
            for b in range(n_elem):
                if a != b and not ((reach0[a] >> b) & 1):
                    candidate.add((a, b))
    edges = sorted(candidate)

    # 允许产生的新增可达对：骨架 + 全部候选边的传递闭包。
    # 候选边之间可能互为反向（一次最多选一个方向），因此直接在骨架上
    # 叠加全部候选边后做 Floyd 闭包，得到“允许关系及其传递组合”的全集。
    allow_reach = list(reach0)
    for a, b in edges:
        allow_reach[a] |= 1 << b
    _close(n_elem, allow_reach)
    allowed_pair_set: Set[Tuple[int, int]] = set()
    for i in range(n_elem):
        for j in range(n_elem):
            if i != j and (allow_reach[i] >> j) & 1 and (i, j) not in baseline_pairs:
                allowed_pair_set.add((i, j))

    # ---- 叶节点核验：lub/glb 保持 ----
    preserve_checks: List[Tuple[int, int, Optional[int], Optional[int]]] = []
    for side, poset in ((SIDE_L, left), (SIDE_R, right)):
        for cid, i, j, u, d in cindex.joinmeet[side]:
            if cid in disabled:
                continue
            mi = ref_to_idx[(side, poset.labels[i])]
            mj = ref_to_idx[(side, poset.labels[j])]
            mu = ref_to_idx[(side, poset.labels[u])] if u is not None else None
            md = ref_to_idx[(side, poset.labels[d])] if d is not None else None
            preserve_checks.append((mi, mj, mu, md))

    best_local: Optional[_Solution] = None
    memo: Set[Tuple[int, Tuple[int, ...]]] = set()
    baseline_count = sum(row.bit_count() - 1 for row in reach0)

    def leaf_ok(reach: List[int]) -> bool:
        if lattice_enforced and not _is_lattice(reach, n_elem):
            return False
        for mi, mj, mu, md in preserve_checks:
            if mu is not None and _lub(reach, n_elem, mi, mj) != mu:
                return False
            if md is not None and _glb(reach, n_elem, mi, mj) != md:
                return False
        return True

    def consider(reach: List[int], chosen: Tuple[Tuple[int, int], ...]) -> None:
        nonlocal best_local
        if not leaf_ok(reach):
            return
        extra = sum(row.bit_count() - 1 for row in reach) - baseline_count
        key = _canonical_key(element_refs, reach)
        if (
            best_local is None
            or extra < best_local.extra
            or (extra == best_local.extra and key < best_local.canonical_key)
        ):
            best_local = _Solution(
                k=len(mid_subset),
                extra=extra,
                element_refs=tuple(element_refs),
                reach=tuple(reach),
                baseline_pairs=frozenset(baseline_pairs),
                chosen_edges=chosen,
                canonical_key=key,
            )

    def dfs(idx: int, reach: List[int], chosen: Tuple[Tuple[int, int], ...]) -> None:
        budget.tick()
        state = (idx, tuple(reach))
        if state in memo:
            return
        memo.add(state)
        if idx == len(edges):
            consider(reach, chosen)
            return
        a, b = edges[idx]
        # 不选这条边。
        dfs(idx + 1, reach, chosen)
        # 选这条边（若不成环且增量对全部合法）。
        nxt = _add_edge(reach, a, b)
        if nxt is None:
            return
        delta: List[Tuple[int, int]] = []
        for i in range(n_elem):
            added = nxt[i] & ~reach[i]
            for j in _bit_vertices(added):
                if i != j:
                    delta.append((i, j))
        if any(pair in forbidden for pair in delta):
            return
        if allow_enforced and any(pair not in allowed_pair_set for pair in delta):
            return
        dfs(idx + 1, nxt, chosen + ((a, b),))

    dfs(0, list(reach0), ())
    return best_local


def _canonical_key(
    element_refs: Sequence[Sequence[Ref]], reach: Sequence[int]
) -> Tuple:
    """规范键：按拓扑序给出闭包有序对与块结构，确定性打破平局。"""
    n = len(element_refs)
    ref_key = [tuple(sorted(_ref_str(r) for r in refs)) for refs in element_refs]
    # Kahn 拓扑序，平局按块的 Ref 元组打破，保证确定性。
    indeg = [0] * n
    for i in range(n):
        for j in range(n):
            if i != j and (reach[i] >> j) & 1:
                indeg[j] += 1
    available = sorted(
        (i for i in range(n) if indeg[i] == 0), key=lambda i: ref_key[i]
    )
    order: List[int] = []
    while available:
        pick = available.pop(0)
        order.append(pick)
        for j in range(n):
            if pick != j and (reach[pick] >> j) & 1:
                indeg[j] -= 1
                if indeg[j] == 0:
                    available.append(j)
        available.sort(key=lambda i: ref_key[i])
    pos = {old: new for new, old in enumerate(order)}
    closure_canon = tuple(
        sorted(
            (pos[i], pos[j])
            for i in range(n)
            for j in range(n)
            if i != j and (reach[i] >> j) & 1
        )
    )
    blocks_canon = tuple(ref_key[old] for old in order)
    return (closure_canon, blocks_canon)


# ---------------------------------------------------------------------------
# 结果装配
# ---------------------------------------------------------------------------


def _topological_ids(element_refs: Sequence[Sequence[Ref]], reach: Sequence[int]):
    n = len(reach)
    ref_key = [tuple(sorted(_ref_str(r) for r in refs)) for refs in element_refs]
    indeg = [0] * n
    for i in range(n):
        for j in range(n):
            if i != j and (reach[i] >> j) & 1:
                indeg[j] += 1
    available = sorted(
        (i for i in range(n) if indeg[i] == 0), key=lambda i: ref_key[i]
    )
    order: List[int] = []
    while available:
        pick = available.pop(0)
        order.append(pick)
        for j in range(n):
            if pick != j and (reach[pick] >> j) & 1:
                indeg[j] -= 1
                if indeg[j] == 0:
                    available.append(j)
        available.sort(key=lambda i: ref_key[i])
    old_to_new = {old: f"E{idx + 1}" for idx, old in enumerate(order)}
    return order, old_to_new


def _build_result(spec: MergeSpec, sol: _Solution) -> MergeResult:
    n = len(sol.reach)
    order, old_to_new = _topological_ids(sol.element_refs, sol.reach)
    elements = tuple(old_to_new[old] for old in order)
    element_refs = tuple(tuple(sol.element_refs[old]) for old in order)
    new_reach = [0] * n
    old_pos = {old: idx for idx, old in enumerate(order)}
    for old_i in range(n):
        for old_j in range(n):
            if (sol.reach[old_i] >> old_j) & 1:
                ni = old_pos[old_i]
                nj = old_pos[old_j]
                new_reach[ni] |= 1 << nj

    closure_pairs = tuple(
        (elements[i], elements[j])
        for i in range(n)
        for j in range(n)
        if i != j and (new_reach[i] >> j) & 1
    )
    baseline_renamed = {
        (old_to_new[a], old_to_new[b]) for a, b in sol.baseline_pairs
    }
    new_pairs = tuple(p for p in closure_pairs if p not in baseline_renamed)

    mapping_rows: List[Tuple[Ref, str]] = []
    for old, refs in enumerate(sol.element_refs):
        for ref in refs:
            if ref[0] in (SIDE_L, SIDE_R):
                mapping_rows.append((ref, old_to_new[old]))
    mapping_rows.sort(key=lambda row: _ref_str(row[0]))

    table: List[MergeTableRow] = []
    for i in range(n):
        for j in range(i, n):
            if i == j:
                relation = "a=b"
            elif (new_reach[i] >> j) & 1:
                relation = "a<b"
            elif (new_reach[j] >> i) & 1:
                relation = "b<a"
            else:
                relation = "incomparable"
            u = _lub(new_reach, n, i, j)
            d = _glb(new_reach, n, i, j)
            table.append(
                MergeTableRow(
                    a=elements[i],
                    b=elements[j],
                    relation=relation,
                    lub=elements[u] if u is not None else "NONE",
                    glb=elements[d] if d is not None else "NONE",
                )
            )

    total_closure = sum(row.bit_count() - 1 for row in new_reach)
    return MergeResult(
        feasible=True,
        spec=spec,
        elements=elements,
        element_refs=element_refs,
        closure_pairs=closure_pairs,
        new_closure_pairs=new_pairs,
        table=tuple(table),
        mapping=tuple(mapping_rows),
        new_level_count=sol.k,
        new_relation_count=len(new_pairs),
        total_closure_pairs=total_closure,
        cost=(sol.k, len(new_pairs)),
        conflict=None,
    )


# ---------------------------------------------------------------------------
# 极小不可满足核
# ---------------------------------------------------------------------------


def _extract_mus(
    spec: MergeSpec, cindex: ConstraintIndex, node_budget: int
) -> ConflictCore:
    """删除式极小不可满足核（MUS）。

    结构约束（格、允许边、规模）是题目硬性前提，不参与删除；业务约束
    （保持类 ord/joinmeet、禁止流向 flowsep、区分 distinguish）参与
    收缩。最终核满足：

    * 启用核内全部业务约束 + 全部结构约束时无解；
    * 移除核内任意一条业务约束后即有解（逐条留存复算证据）。
    """
    all_ids = list(cindex.all_ids)
    full = set(all_ids)
    structural = {
        cindex.allow_id,
        cindex.lattice_id,
        cindex.size_id,
    }
    removable = [cid for cid in all_ids if cid not in structural]

    def solve_enabled(enabled: Set[str]):
        # enabled 之外的全部约束（含未纳入的业务约束）被禁用。
        return _core_solve(
            spec, disabled=full - enabled, node_budget=node_budget
        )

    # 初始启用集合 = 结构约束 + 全部业务约束（即原问题，已知无解）。
    enabled = structural | set(removable)
    # 删除式收缩：逐条尝试移除业务约束，移除后有解则保留，否则删除。
    for cid in list(removable):
        if cid not in enabled:
            continue
        trial = enabled - {cid}
        verdict, _ = solve_enabled(trial)
        if verdict == "unsat":
            # 移除后仍无解 → 该约束不是核的必要成员，永久移除。
            enabled = trial

    core_business = enabled - structural

    # 复核 1：启用核 + 结构约束必须无解。
    verdict, _ = solve_enabled(enabled)
    if verdict != "unsat":
        raise RuntimeError("MUS 提取内部错误：冲突组整体并非无解")

    # 复核 2：移除核中任意一条业务约束即有解，并留存证据。
    witnesses: List[dict] = []
    for cid in sorted(core_business):
        trial = enabled - {cid}
        verdict, sol = solve_enabled(trial)
        if verdict != "sat" or sol is None:
            raise RuntimeError(f"MUS 提取内部错误：移除 {cid} 后仍无解")
        witnesses.append(
            {
                "removed": cid,
                "enforced": tuple(sorted(trial)),
                "feasible": True,
                "cost": (sol.k, sol.extra),
                "element_refs": [list(refs) for refs in sol.element_refs],
            }
        )

    core = set(core_business)

    # 纯结构性无解：业务约束全部移除后仍无解，说明结构前提本身冲突。
    # 逐个检查结构约束：仅禁用该结构约束（其余结构约束与全部业务约束
    # 保持启用），若变为有解则把它纳入冲突核。
    if not core_business:
        for cid in sorted(structural):
            disabled = {cid}
            verdict, sol = _core_solve(
                spec, disabled=disabled, node_budget=node_budget
            )
            if verdict == "sat":
                core.add(cid)
                witnesses.append(
                    {
                        "removed": cid,
                        "enforced": tuple(sorted(full - {cid})),
                        "feasible": True,
                        "cost": (sol.k, sol.extra),
                        "element_refs": [list(refs) for refs in sol.element_refs],
                    }
                )

    descriptions = tuple(
        sorted((cid, cindex.descriptions[cid]) for cid in core)
    )
    return ConflictCore(
        constraint_ids=tuple(sorted(core)),
        descriptions=descriptions,
        removal_witnesses=tuple(witnesses),
        full_set_ids=tuple(all_ids),
    )


# ---------------------------------------------------------------------------
# 公开入口
# ---------------------------------------------------------------------------


class SearchLimitError(RuntimeError):
    """搜索节点预算耗尽；不代表问题无解，只代表本次调用未能证毕。"""


def solve(spec: MergeSpec, *, node_budget: int = 2_000_000) -> MergeResult:
    """求解合并问题。

    Parameters
    ----------
    spec:
        合并输入，见 :class:`~policy_merge.model.MergeSpec`。
    node_budget:
        单次 DFS 搜索的节点上限，防止异常输入下无限搜索。
        耗尽时抛出 :class:`SearchLimitError`。
    """
    spec.validate()
    try:
        verdict, sol = _core_solve(
            spec, disabled=set(), node_budget=node_budget
        )
    except SearchLimitErrorLocal as exc:  # pragma: no cover - 兜底转换
        raise SearchLimitError(str(exc)) from exc

    if verdict == "sat" and sol is not None:
        return _build_result(spec, sol)

    left = spec.left.build()
    right = spec.right.build()
    cindex = build_constraint_index(spec, left, right)
    try:
        conflict = _extract_mus(spec, cindex, node_budget=node_budget)
    except SearchLimitErrorLocal as exc:  # pragma: no cover - 兜底转换
        raise SearchLimitError(str(exc)) from exc
    return MergeResult(
        feasible=False,
        spec=spec,
        conflict=conflict,
    )
