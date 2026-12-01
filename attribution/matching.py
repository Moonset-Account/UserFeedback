"""观测痕迹与预测痕迹的最优二分匹配。

每页的观测点（带各自误差半径）与预测点（由假设参数精确算出）在一维纵向
坐标上配对。匹配规则：

* 仅当 ``|y_obs - y_pred| <= Mark.error + MATCH_EPS`` 时该边可行
  （误差边界按闭区间）；
* 先最大化可行匹配数（每多一对匹配，作业合计的漏记与多记各少 1），
  再在最大基数匹配中最小化残差总和；
* 使用补齐方阵的 Hungarian 算法，不可行边与虚拟行/列赋予远大于任何真实
  残差的代价 ``BIG``，从而上述字典序目标由最小化总代价自然实现。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import MATCH_EPS, Mark
from .geometry import PredictedMark

#: 不可行/未匹配边的代价基数；任何真实残差都远小于它。
BIG_COST = 1.0e12


@dataclass(frozen=True)
class Pair:
    """一对匹配结果。"""

    obs_index: int
    pred_index: int
    distance: float
    tolerance: float

    @property
    def feasible(self) -> bool:
        return self.distance <= self.tolerance + MATCH_EPS


def hungarian_min_assignment(cost: list[list[float]]) -> list[int]:
    """方阵 Hungarian 最小权分配。

    Args:
        cost: ``n x n`` 代价矩阵。

    Returns:
        ``assignment[row] = col``，每行恰好分配一列。
    """
    n = len(cost)
    if n == 0:
        return []
    for row in cost:
        if len(row) != n:
            raise ValueError("Hungarian 需要方阵代价矩阵")

    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)  # p[j]：分配到列 j 的行（1 基）
    way = [0] * (n + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            row_cost = cost[i0 - 1]
            for j in range(1, n + 1):
                if not used[j]:
                    cur = row_cost[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    assignment = [-1] * n
    for j in range(1, n + 1):
        if p[j] != 0:
            assignment[p[j] - 1] = j - 1
    return assignment


def match_observations(
    observed: tuple[Mark, ...] | list[Mark],
    predicted: tuple[PredictedMark, ...] | list[PredictedMark],
) -> list[Pair]:
    """返回所有可行匹配对（按观测下标、预测下标排序）。"""
    obs = list(observed)
    preds = list(predicted)
    o_count = len(obs)
    p_count = len(preds)
    if o_count == 0 or p_count == 0:
        return []

    n = max(o_count, p_count)
    cost = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i < o_count and j < p_count:
                dist = abs(obs[i].position - preds[j].position)
                if dist <= obs[i].error + MATCH_EPS:
                    # 可行边：代价即残差（在最大基数前提下最小化残差和）。
                    cost[i][j] = dist
                else:
                    # 不可行真实边：与“未匹配”同价的大代价，且不再叠加
                    # 距离，避免其原始距离干扰可行配对的最小残差选择。
                    cost[i][j] = BIG_COST
            elif i < o_count:
                # 真实观测 → 虚拟预测（记为多记）。
                cost[i][j] = BIG_COST
            elif j < p_count:
                # 虚拟观测 → 真实预测（记为漏记）。
                cost[i][j] = BIG_COST
            else:
                cost[i][j] = 0.0

    assignment = hungarian_min_assignment(cost)
    pairs: list[Pair] = []
    for i, j in enumerate(assignment):
        if i < o_count and 0 <= j < p_count:
            dist = abs(obs[i].position - preds[j].position)
            if dist <= obs[i].error + MATCH_EPS:
                pairs.append(Pair(i, j, dist, obs[i].error))
    pairs.sort(key=lambda pr: (pr.obs_index, pr.pred_index))
    return pairs
