"""独立的暴力枚举预言机（仅测试用）。

不调用 broadcast_planner.planner 的搜索逻辑，只复用公开的
``VersionSpec.fitted_tier`` 成本公式，然后枚举全部受限增长序列
（即全部集合划分），按与题面相同的键选优。
"""

from __future__ import annotations

from typing import Any, Sequence

INF = 10**18


def build_oracle_block_cost(
    ids: Sequence[int],
    versions: Any,
    supported: Sequence[Sequence[str]],
    conflict_pairs: Sequence[tuple[int, int]],
) -> list[int]:
    n = len(ids)
    index = {tid: i for i, tid in enumerate(ids)}
    vids = tuple(sorted(versions))
    vindex = {v: i for i, v in enumerate(vids)}

    sup_mask = [0] * n
    for pos, sups in enumerate(supported):
        mask = 0
        for vid in sups:
            mask |= 1 << vindex[vid]
        sup_mask[pos] = mask

    conflict_mask = [0] * n
    for a, b in conflict_pairs:
        pa, pb = index[a], index[b]
        conflict_mask[pa] |= 1 << pb
        conflict_mask[pb] |= 1 << pa

    size = 1 << n
    cost = [INF] * size
    for mask in range(1, size):
        m = mask
        conflict_free = True
        common = (1 << len(vids)) - 1
        while m:
            low = m & -m
            p = low.bit_length() - 1
            if conflict_mask[p] & (mask ^ low):
                conflict_free = False
            common &= sup_mask[p]
            m ^= low
        if not conflict_free or common == 0:
            continue
        k = mask.bit_count()
        best = INF
        bits = common
        while bits:
            bit = bits & -bits
            vi = bit.bit_length() - 1
            bits ^= bit
            spec = versions[vids[vi]]
            wire = spec.fitted_tier(k)
            if wire is not None and wire < best:
                best = wire
        cost[mask] = best
    return cost


def brute_force_optimum(
    ids: Sequence[int],
    versions: Any,
    supported: Sequence[Sequence[str]],
    conflict_pairs: Sequence[tuple[int, int]],
    max_packets: int | None,
    tie_break: str = "assignment",
):
    """枚举全部划分，返回 ``(best_key, blocks_position_tuples)`` 或 None。

    best_key 与库的选择键一致：``(total_bytes, packet_count, tertiary)``。
    若存在单台不可收或上限内无划分，返回 None。
    """
    n = len(ids)
    cost = build_oracle_block_cost(ids, versions, supported, conflict_pairs)
    if any(cost[1 << p] >= INF for p in range(n)):
        return None
    cap = n if max_packets is None else min(max_packets, n)

    best: tuple[Any, ...] | None = None
    best_blocks: tuple[tuple[int, ...], ...] | None = None

    assign: list[int] = []
    block_masks: list[int] = []

    def consider_leaf() -> None:
        nonlocal best, best_blocks
        k = len(block_masks)
        if k > cap:
            return
        total = 0
        for bm in block_masks:
            if cost[bm] >= INF:
                return
            total += cost[bm]
        if tie_break == "assignment":
            tertiary = tuple(assign)
        else:
            tertiary = tuple(
                tuple(p for p in range(n) if bm & (1 << p))
                for bm in block_masks
            )
        key = (total, k, tertiary)
        if best is None or key < best:
            best = key
            best_blocks = tuple(
                tuple(p for p in range(n) if bm & (1 << p)) for bm in block_masks
            )

    def dfs(pos: int) -> None:
        if pos == n:
            consider_leaf()
            return
        bit = 1 << pos
        # 加入已有规范块（标签即创建顺序）
        for label in range(len(block_masks)):
            new_mask = block_masks[label] | bit
            if cost[new_mask] < INF:
                old = block_masks[label]
                block_masks[label] = new_mask
                assign.append(label)
                dfs(pos + 1)
                assign.pop()
                block_masks[label] = old
        # 新建块
        if len(block_masks) < cap and cost[bit] < INF:
            label = len(block_masks)
            block_masks.append(bit)
            assign.append(label)
            dfs(pos + 1)
            assign.pop()
            block_masks.pop()

    dfs(0)
    if best is None:
        return None
    return best, best_blocks


def min_packet_count(
    ids: Sequence[int],
    versions: Any,
    supported: Sequence[Sequence[str]],
    conflict_pairs: Sequence[tuple[int, int]],
) -> int | None:
    """不考虑成本，求最少包数（用于诊断对照）；有单台不可收返回 None。"""
    n = len(ids)
    cost = build_oracle_block_cost(ids, versions, supported, conflict_pairs)
    if any(cost[1 << p] >= INF for p in range(n)):
        return None

    memo: dict[int, int] = {0: 0}

    def mp(mask: int) -> int:
        if mask in memo:
            return memo[mask]
        anchor = mask & -mask
        rest = mask ^ anchor
        best = n + 1
        sub = rest
        while True:
            block = sub | anchor
            if cost[block] < INF:
                best = min(best, 1 + mp(mask ^ block))
            if sub == 0:
                break
            sub = (sub - 1) & rest
        memo[mask] = best
        return best

    return mp((1 << n) - 1)
