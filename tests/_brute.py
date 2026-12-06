"""暴力枚举参考实现，仅用于小规模合成数据的交叉验证。

枚举所有格子的合法舍入组合（每个非固定格子 0/1 两种选择），检查行/列/
总计边际是否恰好等于公开单元格之和且边际本身也是合法的五倍数舍入，
再按加权绝对误差取最优、行优先字典序决胜。只用于测试，不追求性能。
"""

from __future__ import annotations

from itertools import product
from typing import List, Optional, Sequence, Tuple


def brute_force_optimal(
    table: Sequence[Sequence[int]],
    forbidden: Sequence[Tuple[int, int]] = (),
    weights: Optional[Sequence[Sequence[float]]] = None,
) -> Tuple[Optional[List[List[int]]], Optional[float]]:
    """返回 ``(最优发布表, 最优目标值)``；无可行解时返回 ``(None, None)``。"""
    r = len(table)
    c = len(table[0])
    forbidden_set = set(forbidden)
    if weights is None:
        wmat = [[1.0] * c for _ in range(r)]
    else:
        wmat = [[float(w) for w in row] for row in weights]

    # cell_options[i][j]：该格子允许发布的五倍数取值列表。
    cell_options: List[List[List[int]]] = []
    for i in range(r):
        row_opts: List[List[int]] = []
        for j in range(c):
            x = table[i][j]
            base = 5 * (x // 5)
            rem = x % 5
            if (i, j) in forbidden_set:
                if base > 0:
                    return None, None  # 禁止格无法发布 0
                row_opts.append([0])
            elif rem == 0:
                row_opts.append([base])
            else:
                row_opts.append([base, base + 5])
        cell_options.append(row_opts)

    row_sum = [sum(table[i]) for i in range(r)]
    col_sum = [sum(table[i][j] for i in range(r)) for j in range(c)]
    grand = sum(row_sum)

    def marginal_options(original: int) -> Tuple[int, ...]:
        base = 5 * (original // 5)
        if original % 5 == 0:
            return (base,)
        return (base, base + 5)

    row_marg_opts = [set(marginal_options(s)) for s in row_sum]
    col_marg_opts = [set(marginal_options(s)) for s in col_sum]
    total_opts = set(marginal_options(grand))

    best_table: Optional[List[List[int]]] = None
    best_obj: Optional[float] = None

    # 按行优先顺序为每个格子生成取值列表，再做笛卡尔积。
    ordered_options = [
        cell_options[i][j] for i in range(r) for j in range(c)
    ]
    for picks in product(*ordered_options):
        published = [
            [picks[i * c + j] for j in range(c)] for i in range(r)
        ]
        actual_rows = [sum(published[i]) for i in range(r)]
        actual_cols = [
            sum(published[i][j] for i in range(r)) for j in range(c)
        ]
        actual_total = sum(actual_rows)
        if any(actual_rows[i] not in row_marg_opts[i] for i in range(r)):
            continue
        if any(actual_cols[j] not in col_marg_opts[j] for j in range(c)):
            continue
        if actual_total not in total_opts:
            continue
        obj = 0.0
        for i in range(r):
            for j in range(c):
                obj += wmat[i][j] * abs(published[i][j] - table[i][j])
        if (
            best_obj is None
            or obj < best_obj - 1e-12
            or (abs(obj - best_obj) <= 1e-12 and published < best_table)
        ):
            best_obj = obj
            best_table = [row[:] for row in published]

    return best_table, best_obj
