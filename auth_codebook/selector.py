"""最大安全子集选择。

在冲突图上求满足各节奏类最低配额的*最大独立集*；候选至多 18 条，
采用带上界剪枝的穷举 DFS（2^18 = 262144，完全可行）。

同大小的独立集之间，按候选编号做字典序决胜：优先保留编号更小的候选
（编号集合按升序排列后逐位比较）。可行解始终优于不可行解。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence, Set, Tuple


@dataclass(frozen=True)
class SelectionResult:
    chosen: Tuple[int, ...]              # 内部下标，升序
    feasible: bool                       # 配额是否可满足
    quota_shortfall: Dict[int, int]      # 不可行时各类的缺口（类下标 -> 缺口）


def maximum_safe_subset(
    adjacency: Mapping[int, Set[int]],
    rhythm_class: Sequence[int],
    quotas: Mapping[int, int],
) -> SelectionResult:
    """求最大配额独立集。

    adjacency      冲突图邻居表，键覆盖全部内部下标 0..n-1；
    rhythm_class   每个候选所属节奏类的内部类下标；
    quotas         节奏类下标 -> 至少保留数目。
    """

    n = len(rhythm_class)
    if n == 0:
        return SelectionResult(chosen=(), feasible=True, quota_shortfall={})

    # 位掩码邻居表
    neigh_mask = [0] * n
    for i in range(n):
        m = 0
        for j in adjacency.get(i, ()):  # type: ignore[arg-type]
            m |= 1 << j
        neigh_mask[i] = m

    distinct_classes = sorted(set(rhythm_class))
    quota_arr = {c: int(quotas.get(c, 0)) for c in distinct_classes}
    for c, q in quota_arr.items():
        if q < 0:
            raise ValueError(f"节奏类 {c} 的配额为负数")

    best: Optional[Tuple[int, ...]] = None
    best_feasible = False
    best_shortfall: Dict[int, int] = {}

    def dfs(
        i: int,
        chosen_mask: int,
        blocked_mask: int,
        counts: Dict[int, int],
    ) -> None:
        nonlocal best, best_feasible, best_shortfall

        # 安全的上界剪枝：只有在已经持有*可行*最优解时，才能按大小剪枝。
        # 若当前最优仍不可行，必须继续枚举以寻找可行解（可行性在叶子判定）。
        if (
            best is not None
            and best_feasible
            and chosen_mask.bit_count() + (n - i) < len(best)
        ):
            return

        if i == n:
            feasible, shortfall = _check_quota(counts, quota_arr)
            chosen_tuple = _mask_to_tuple(chosen_mask)
            if best is None:
                best, best_feasible, best_shortfall = (
                    chosen_tuple,
                    feasible,
                    shortfall,
                )
                return
            cur_key = (feasible, len(chosen_tuple))
            best_key = (best_feasible, len(best))
            if cur_key > best_key or (
                cur_key == best_key and chosen_tuple < best
            ):
                best, best_feasible, best_shortfall = (
                    chosen_tuple,
                    feasible,
                    shortfall,
                )
            return

        # 优先「选 i」：与字典序决胜的遍历顺序一致。
        if not (blocked_mask & (1 << i)):
            counts[rhythm_class[i]] += 1
            dfs(
                i + 1,
                chosen_mask | (1 << i),
                blocked_mask | neigh_mask[i],
                counts,
            )
            counts[rhythm_class[i]] -= 1

        # 再「不选 i」
        dfs(i + 1, chosen_mask, blocked_mask, counts)

    initial_counts = {c: 0 for c in distinct_classes}
    dfs(0, 0, 0, initial_counts)

    assert best is not None
    return SelectionResult(
        chosen=best,
        feasible=best_feasible,
        quota_shortfall=dict(best_shortfall),
    )


def _check_quota(
    counts: Mapping[int, int],
    quotas: Mapping[int, int],
) -> Tuple[bool, Dict[int, int]]:
    shortfall: Dict[int, int] = {}
    for c, need in quotas.items():
        have = counts.get(c, 0)
        if have < need:
            shortfall[c] = need - have
    return (not shortfall), shortfall


def _mask_to_tuple(mask: int) -> Tuple[int, ...]:
    out = []
    i = 0
    while mask:
        if mask & 1:
            out.append(i)
        mask >>= 1
        i += 1
    return tuple(out)
