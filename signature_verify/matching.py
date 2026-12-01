"""笔划对应搜索：尊重"必须先写"约束的双射择优。

模板笔划与采样笔划各有 ``n`` 笔时，一个对应就是一个排列
``a``：模板第 ``i`` 笔对应采样第 ``a[i]`` 笔（下标按各自书写顺序）。
对每个必须先写的笔划对 ``(i, j)``（模板 ``i`` 必须先于模板 ``j``），
对应后也必须保持书写先后，即 ``a[i] < a[j]``。

代价矩阵 ``cost[i][j]`` 是 ``(瓶颈平方距离, 平方距离和)`` 二元组，
整体按以下字典序择优：

1. 所有笔中的最大瓶颈（先让最差的一笔尽量好）；
2. 各笔平方距离和之和；
3. 模板笔序：在排列元组上取字典序最小，即越接近恒等对应
   （``a[i] == i``）、越早的笔越优先保持原位。

没有任何先写约束时，这就是允许任意交换独立笔划的指派搜索；
笔数不等时不存在双射，返回 ``None``。
"""

from __future__ import annotations

from typing import Sequence

CostTuple = tuple[float, float]


def find_best_correspondence(
    n_template: int,
    n_sample: int,
    cost: Sequence[Sequence[CostTuple]],
    precedence_pairs: Sequence[tuple[int, int]] = (),
) -> tuple[int, ...] | None:
    """求最优笔划对应。

    参数:
        n_template: 模板笔划数。
        n_sample: 采样笔划数；与模板不等时直接返回 ``None``。
        cost: ``cost[i][j] = (瓶颈, 距离和)``，模板笔 i 对采样笔 j 的
            单笔对齐代价。
        precedence_pairs: 必须先写的模板笔划下标对 ``(i, j)``。

    返回:
        排列元组 ``a``（``a[i]`` 为模板笔 i 对应的采样笔下标）；
        无可行双射（笔数不等或约束无法满足）时返回 ``None``。
    """
    if n_template != n_sample or n_template <= 0:
        return None

    n = n_template
    for earlier, later in precedence_pairs:
        if not (0 <= earlier < n and 0 <= later < n):
            raise ValueError(
                f"先写笔划对 ({earlier}, {later}) 越界，合法下标为 0..{n - 1}"
            )
        if earlier == later:
            raise ValueError(f"先写笔划对 ({earlier}, {later}) 不能引用同一笔")

    best_perm: list[int] | None = None
    best_key: tuple[float, float, tuple[int, ...]] | None = None
    assignment: list[int] = []
    used = [False] * n

    def feasible_so_far(assigned_up_to: int) -> bool:
        # 已指派的模板笔恰为 0..assigned_up_to；只校验两端都已指派的对，
        # 其余对等后续指派后再校验，因此对 (e, l) 的下标方向无要求。
        for earlier, later in precedence_pairs:
            if earlier <= assigned_up_to and later <= assigned_up_to:
                if assignment[earlier] >= assignment[later]:
                    return False
        return True

    def backtrack() -> None:
        nonlocal best_perm, best_key
        i = len(assignment)
        if i == n:
            max_bottle = max(cost[k][assignment[k]][0] for k in range(n))
            total_sum = sum(cost[k][assignment[k]][1] for k in range(n))
            key = (max_bottle, total_sum, tuple(assignment))
            if best_key is None or key < best_key:
                best_key = key
                best_perm = list(assignment)
            return
        # 按下标递增尝试，配合第三字典序键即可稳定复现。
        for j in range(n):
            if used[j]:
                continue
            assignment.append(j)
            used[j] = True
            if feasible_so_far(i):
                backtrack()
            used[j] = False
            assignment.pop()

    backtrack()
    return tuple(best_perm) if best_perm is not None else None
