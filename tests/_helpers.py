"""测试辅助：独立复算合并表、校验不变量、暴力枚举最优费用。

这里不调用求解器的搜索逻辑，只基于结果产物从闭包有序对重新计算，
以便发现“自证自话”式的错误。
"""

from __future__ import annotations

import itertools
from typing import Dict, List, Sequence, Set, Tuple

from policy_merge.model import (
    MergeResult,
    MergeSpec,
    Ref,
    SIDE_L,
    SIDE_M,
    SIDE_R,
)
from policy_merge.poset import Poset


def build_reach(elements: Sequence[str], pairs: Sequence[Tuple[str, str]]) -> List[Set[int]]:
    idx = {name: i for i, name in enumerate(elements)}
    n = len(elements)
    reach = [{i} for i in range(n)]
    for a, b in pairs:
        reach[idx[a]].add(idx[b])
    for k in range(n):
        for i in range(n):
            if k in reach[i]:
                reach[i] |= reach[k]
    return reach


def lub_of(reach: Sequence[Set[int]], i: int, j: int):
    ups = reach[i] & reach[j]
    if not ups:
        return None
    for t in ups:
        # t 是最小上界 ⇔ 每个共同上界 u 都满足 t <= u。
        if all(u in reach[t] for u in ups):
            return t
    return None


def glb_of(reach: Sequence[Set[int]], i: int, j: int):
    n = len(reach)
    lows = {k for k in range(n) if i in reach[k] and j in reach[k]}
    if not lows:
        return None
    for t in lows:
        # t 是最大下界 ⇔ 每个共同下界 u 都满足 u <= t。
        if all(t in reach[u] for u in lows):
            return t
    return None


def verify_result(spec: MergeSpec, result: MergeResult) -> None:
    """对有解结果执行全部题目不变量核验。"""
    assert result.feasible
    elements = result.elements
    n = len(elements)
    assert n <= spec.max_levels
    idx = {name: i for i, name in enumerate(elements)}
    reach = build_reach(elements, result.closure_pairs)

    # 反对称。
    for i in range(n):
        for j in range(i + 1, n):
            assert j not in reach[i] or i not in reach[j]

    # 合并表逐行可复算。
    assert len(result.table) == n * (n + 1) // 2
    for row in result.table:
        i, j = idx[row.a], idx[row.b]
        if i == j:
            assert row.relation == "a=b"
        elif j in reach[i]:
            assert row.relation == "a<b"
        elif i in reach[j]:
            assert row.relation == "b<a"
        else:
            assert row.relation == "incomparable"
        u = lub_of(reach, i, j)
        d = glb_of(reach, i, j)
        assert row.lub == (elements[u] if u is not None else "NONE")
        assert row.glb == (elements[d] if d is not None else "NONE")

    # 格：每对都有 lub 与 glb。
    for i in range(n):
        for j in range(n):
            assert lub_of(reach, i, j) is not None
            assert glb_of(reach, i, j) is not None

    # 映射覆盖所有原有标签且唯一落位。
    mapped: Dict[Ref, str] = dict(result.mapping)
    left = spec.left.build()
    right = spec.right.build()
    for name in left.labels:
        assert (SIDE_L, name) in mapped
    for name in right.labels:
        assert (SIDE_R, name) in mapped

    # 两侧原有可流向关系保持。
    for poset, side in ((left, SIDE_L), (right, SIDE_R)):
        for a, b in poset.closure_pairs():
            ia = idx[mapped[(side, a)]]
            ib = idx[mapped[(side, b)]]
            assert ib in reach[ia], f"原有流向 {a}<={b} 未保持"

    # 同侧原先互不可达的标签对仍不可比（双向）。
    for poset, side in ((left, SIDE_L), (right, SIDE_R)):
        for i in range(poset.n):
            for j in range(i + 1, poset.n):
                if not poset.le_index(i, j) and not poset.le_index(j, i):
                    ia = idx[mapped[(side, poset.labels[i])]]
                    ib = idx[mapped[(side, poset.labels[j])]]
                    assert ib not in reach[ia] and ia not in reach[ib]

    # 原有 lub/glb 保持。
    for poset, side in ((left, SIDE_L), (right, SIDE_R)):
        for i in range(poset.n):
            for j in range(i + 1, poset.n):
                u = poset.lub(i, j)
                d = poset.glb(i, j)
                mi = idx[mapped[(side, poset.labels[i])]]
                mj = idx[mapped[(side, poset.labels[j])]]
                if u is not None:
                    assert lub_of(reach, mi, mj) == idx[
                        mapped[(side, poset.labels[u])]
                    ]
                if d is not None:
                    assert glb_of(reach, mi, mj) == idx[
                        mapped[(side, poset.labels[d])]
                    ]

    # distinguish 对必须落在不同元素。
    for a, b in spec.distinguish:
        assert mapped[a] != mapped[b]

    # 识别只允许通过 recognize 边的等价闭包发生。
    import collections

    parent = {}
    for ref in list(mapped):
        parent[ref] = ref

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in spec.recognize:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    # 结果中同元素的任意两个原有标签必须在 recognize 闭包内同源。
    elem_refs: Dict[str, List[Ref]] = {}
    for ref, e in mapped.items():
        elem_refs.setdefault(e, []).append(ref)
    for refs in elem_refs.values():
        for x, y in itertools.combinations(refs, 2):
            assert find(x) == find(y), f"未经 recognize 的等同: {x}~{y}"
        sides = [r[0] for r in refs]
        assert len(sides) == len(set(sides)), "同侧标签被等同"

    # 新增闭包对必须能由 allowed_relations 的传递组合产生。
    used_mids = {
        ref[1]
        for refs in result.element_refs
        for ref in refs
        if ref[0] == SIDE_M
    }
    base_edges: Set[Tuple[str, str]] = set()
    for poset, side in ((left, SIDE_L), (right, SIDE_R)):
        for a, b in poset.closure_pairs():
            base_edges.add((mapped[(side, a)], mapped[(side, b)]))
    allow_edges: Set[Tuple[str, str]] = set()
    ref_elem: Dict[Ref, str] = {}
    for e, refs in zip(elements, result.element_refs):
        for ref in refs:
            ref_elem[ref] = e
    for a, b in spec.allowed_relations:
        if a[0] == SIDE_M and a[1] not in used_mids:
            continue
        if b[0] == SIDE_M and b[1] not in used_mids:
            continue
        if a in ref_elem and b in ref_elem:
            allow_edges.add((ref_elem[a], ref_elem[b]))
    allowed_reach = build_reach(elements, list(base_edges | allow_edges))
    baseline_reach = build_reach(elements, list(base_edges))
    for a_name, b_name in result.closure_pairs:
        ia, ib = idx[a_name], idx[b_name]
        if ib not in baseline_reach[ia]:
            assert ib in allowed_reach[ia], f"新增对 {a_name}<{b_name} 不受 allowed 支持"

    # 费用字段自洽。
    assert result.new_relation_count == len(result.new_closure_pairs)
    assert result.total_closure_pairs == len(result.closure_pairs)
    assert result.cost == (result.new_level_count, result.new_relation_count)
    assert result.new_level_count == len(used_mids)


# ---------------------------------------------------------------------------
# 独立暴力求解：枚举识别子集 × 中间等级子集 × 允许边子集
# ---------------------------------------------------------------------------


def _all_partitions(spec: MergeSpec) -> List[Tuple[frozenset, ...]]:
    left = spec.left.build()
    right = spec.right.build()
    universe = [(SIDE_L, x) for x in left.labels] + [(SIDE_R, x) for x in right.labels]
    parent = {r: r for r in universe}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    edges = list({tuple(sorted((a, b))) for a, b in spec.recognize})
    out: Set[Tuple[frozenset, ...]] = set()

    def snapshot_blocks():
        groups: Dict[Ref, List[Ref]] = {}
        for r in universe:
            groups.setdefault(find(r), []).append(r)
        return tuple(sorted(frozenset(g) for g in groups.values()))

    def dfs(i):
        if i == len(edges):
            out.add(snapshot_blocks())
            return
        dfs(i + 1)
        a, b = edges[i]
        ra, rb = find(a), find(b)
        if ra == rb:
            dfs(i + 1)
            return
        ga = [r for r in universe if find(r) == ra]
        gb = [r for r in universe if find(r) == rb]
        merged = ga + gb
        if len({r[0] for r in merged}) != len(merged):
            return
        if any(x in merged and y in merged for x, y in spec.distinguish):
            return
        parent[rb] = ra
        dfs(i + 1)
        parent[rb] = rb

    dfs(0)
    return list(out)


def brute_force_optimum(spec: MergeSpec):
    """返回暴力枚举得到的最优 (k, extra) 及全部最优结构数。"""
    left = spec.left.build()
    right = spec.right.build()
    mids = [(SIDE_M, x) for x in spec.intermediates]
    best = None
    best_structs = 0

    for blocks in _all_partitions(spec):
        for k in range(len(mids) + 1):
            for mid_sub in itertools.combinations(mids, k):
                elem_refs = [tuple(sorted(b)) for b in blocks] + [
                    (m,) for m in mid_sub
                ]
                n = len(elem_refs)
                if n > spec.max_levels:
                    continue
                ref_idx: Dict[Ref, int] = {}
                for i, refs in enumerate(elem_refs):
                    for r in refs:
                        ref_idx[r] = i

                base: Set[Tuple[int, int]] = set()
                for poset, side in ((left, SIDE_L), (right, SIDE_R)):
                    for a, b in poset.closure_pairs():
                        x, y = ref_idx[(side, a)], ref_idx[(side, b)]
                        if x != y:
                            base.add((x, y))

                forbidden: Set[Tuple[int, int]] = set()
                for poset, side in ((left, SIDE_L), (right, SIDE_R)):
                    for i in range(poset.n):
                        for j in range(i + 1, poset.n):
                            if not poset.le_index(i, j) and not poset.le_index(j, i):
                                x = ref_idx[(side, poset.labels[i])]
                                y = ref_idx[(side, poset.labels[j])]
                                forbidden |= {(x, y), (y, x)}

                cand = set()
                for a, b in spec.allowed_relations:
                    if a[0] == SIDE_M and a not in ref_idx:
                        continue
                    if b[0] == SIDE_M and b not in ref_idx:
                        continue
                    x, y = ref_idx[a], ref_idx[b]
                    if x != y and (x, y) not in base:
                        cand.add((x, y))
                cand = sorted(cand)

                # 允许闭包（基线 + 全部候选边）。
                allow_reach = [{i} for i in range(n)]
                for x, y in base | set(cand):
                    allow_reach[x].add(y)
                for kk in range(n):
                    for i in range(n):
                        if kk in allow_reach[i]:
                            allow_reach[i] |= allow_reach[kk]

                preserve = []
                for poset, side in ((left, SIDE_L), (right, SIDE_R)):
                    for i in range(poset.n):
                        for j in range(i + 1, poset.n):
                            u, d = poset.lub(i, j), poset.glb(i, j)
                            if u is None and d is None:
                                continue
                            preserve.append(
                                (
                                    ref_idx[(side, poset.labels[i])],
                                    ref_idx[(side, poset.labels[j])],
                                    ref_idx[(side, poset.labels[u])] if u is not None else None,
                                    ref_idx[(side, poset.labels[d])] if d is not None else None,
                                )
                            )

                for chosen_bits in range(1 << len(cand)):
                    chosen = {
                        cand[t] for t in range(len(cand)) if (chosen_bits >> t) & 1
                    }
                    reach = [{i} for i in range(n)]
                    for x, y in base | chosen:
                        reach[x].add(y)
                    for kk in range(n):
                        for i in range(n):
                            if kk in reach[i]:
                                reach[i] |= reach[kk]
                    if any(j in reach[i] and i in reach[j] for i in range(n) for j in range(i + 1, n)):
                        continue
                    if any(y in reach[x] for x, y in forbidden):
                        continue
                    ok = True
                    for i in range(n):
                        for j in range(n):
                            if j in reach[i] and (i, j) not in base and (i, j) not in {(x, y) for x in range(n) for y in allow_reach[x]}:
                                ok = False
                    if not ok:
                        continue
                    if any(lub_of(reach, i, j) is None or glb_of(reach, i, j) is None for i in range(n) for j in range(n)):
                        continue
                    bad = False
                    for mi, mj, mu, md in preserve:
                        if mu is not None and lub_of(reach, mi, mj) != mu:
                            bad = True
                        if md is not None and glb_of(reach, mi, mj) != md:
                            bad = True
                    if bad:
                        continue
                    extra = sum(len(reach[i]) - 1 for i in range(n)) - sum(
                        1 for x, y in base
                    )
                    key = (k, extra)
                    if best is None or key < best:
                        best = key
                        best_structs = 1
                    elif key == best:
                        best_structs += 1
    if best is None:
        return None, 0
    return best, best_structs
