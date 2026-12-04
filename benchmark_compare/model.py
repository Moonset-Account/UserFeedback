"""带误差区间与共享偏移的双版本基准比较模型。

数学模型（所有量均为整数）
--------------------------

* ``b_m``：机器 *m* 的基线耗时，``b_m in [baseline_min, baseline_max]``；
  同一台机器的所有测量共享该值。
* ``o_r``：轮次 *r* 的偏移（温漂），``o_r in [offset_min, offset_max]``；
  同一轮次的所有测量共享该值。
* ``d``：实验版本相对基线版本的版本差，
  ``d in [diff_min, diff_max]``。
* 一次观测（机器 m、轮次 r、版本 v）的真实耗时为::

      t = b_m - o_r + (d if v == treatment else 0)

  观测值 y 带明确误差区间::

      y - err_low  <=  t  <= y + err_high

观测约束可整理为关于变量 b_m、o_r（以及参数 d）的**差分约束**
``x_v - x_u <= c``，对应有向边 u -> v、权 c。差分约束可行当且仅当对应图
没有负环。约束矩阵为差分约束矩阵（全幺模），故整数输入下 Bellman-Ford
求出的界都是整数，整数解存在性与松弛问题一致。

版本差 d 的可行集合是一个连续整数区间（由负环上 d 的系数夹出），
:meth:`BenchmarkModel.analyze` 返回该区间以及两端各自的一整套可行配置。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

__all__ = [
    "Observation",
    "Candidate",
    "Witness",
    "AnalysisResult",
    "PlanningEvaluation",
    "PlanningResult",
    "BenchmarkModel",
    "InfeasibleObservationsError",
    "analyze",
    "plan_next",
]


# ---------------------------------------------------------------------------
# 输入/输出数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Observation:
    """一次带误差区间的观测。

    ``err_low``/``err_high`` 均为非负整数；两者相等时就是对称误差，
    均为 0 时是无误差的精确观测。
    """

    machine_id: str
    round_id: str
    value: int
    err_low: int = 0
    err_high: int = 0
    treatment: bool = True

    def __post_init__(self) -> None:
        _require_int(self.value, "value")
        _require_int(self.err_low, "err_low")
        _require_int(self.err_high, "err_high")
        if self.err_low < 0 or self.err_high < 0:
            raise ValueError("误差区间端点必须非负")
        if not isinstance(self.treatment, bool):
            raise ValueError("treatment 必须为 bool")

    @property
    def low(self) -> int:
        """真实耗时允许的下界。"""
        return self.value - self.err_low

    @property
    def high(self) -> int:
        """真实耗时允许的上界。"""
        return self.value + self.err_high


@dataclass(frozen=True)
class Candidate:
    """一次允许补测的测量。

    补测发生在已声明的机器/轮次上；补测本身可声明自己的误差区间。
    """

    machine_id: str
    round_id: str
    treatment: bool = True
    err_low: int = 0
    err_high: int = 0

    def __post_init__(self) -> None:
        _require_int(self.err_low, "err_low")
        _require_int(self.err_high, "err_high")
        if self.err_low < 0 or self.err_high < 0:
            raise ValueError("误差区间端点必须非负")
        if not isinstance(self.treatment, bool):
            raise ValueError("treatment 必须为 bool")


@dataclass(frozen=True)
class Witness:
    """达到版本差某个端点的一整套整数配置。"""

    diff: int
    baselines: dict
    offsets: dict

    def timing(self, machine_id: str, round_id: str, treatment: bool) -> int:
        """该配置下指定测量的真实耗时。"""
        return (
            self.baselines[machine_id]
            - self.offsets[round_id]
            + (self.diff if treatment else 0)
        )


@dataclass(frozen=True)
class AnalysisResult:
    """与全部观测相容的版本差范围及端点配置。"""

    diff_min: int
    diff_max: int
    low_witness: Witness
    high_witness: Witness
    identifiable: bool

    @property
    def width(self) -> int:
        """剩余区间包含的整数个数。"""
        return self.diff_max - self.diff_min + 1

    @property
    def span(self) -> int:
        """剩余区间的跨度（上界减下界）。"""
        return self.diff_max - self.diff_min


@dataclass(frozen=True)
class PlanningEvaluation:
    """对一次补测的评估：每个合法观测结果及补测后的剩余区间。"""

    candidate: Candidate
    legal_values: tuple
    worst_remaining_width: int
    best_remaining_width: int
    results: tuple  # (观测值, 新区间下界, 新区间上界) 列表的不可变形式


@dataclass(frozen=True)
class PlanningResult:
    """补测规划结果。"""

    chosen: Optional[Candidate]
    evaluations: tuple
    worst_remaining_width: Optional[int]
    current_width: int


class InfeasibleObservationsError(ValueError):
    """现有观测在给定范围内不存在任何相容的整数配置。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _require_int(value, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须为整数")


def _ceil_div_pos(a: int, b: int) -> int:
    """b > 0 时的上取整除法，纯整数运算避免浮点精度问题。"""
    return -((-a) // b)


def _floor_div(a: int, b: int) -> int:
    """数学下取整除法；Python ``//`` 对任意符号分母都是下取整。"""
    return a // b


# ---------------------------------------------------------------------------
# 主模型
# ---------------------------------------------------------------------------


class BenchmarkModel:
    """根据机器/轮次/版本差范围与观测做相容推断与补测规划。

    参数
    ----
    machine_ids, round_ids:
        参与测量的机器与轮次标识。机器列表不可为空。
    baseline_min, baseline_max:
        每台机器共享基线 b_m 的整数范围。
    offset_min, offset_max:
        每轮共享偏移 o_r 的整数范围。
    diff_min, diff_max:
        版本差 d 的整数范围。
    treatment_label, baseline_label:
        两个版本的名字，仅用于展示。
    """

    def __init__(
        self,
        machine_ids: Iterable[str],
        round_ids: Iterable[str],
        baseline_min: int,
        baseline_max: int,
        offset_min: int,
        offset_max: int,
        diff_min: int,
        diff_max: int,
        treatment_label: str = "B",
        baseline_label: str = "A",
    ) -> None:
        self.machine_ids = tuple(machine_ids)
        self.round_ids = tuple(round_ids)
        if not self.machine_ids:
            raise ValueError("至少需要一台机器")
        if len(set(self.machine_ids)) != len(self.machine_ids):
            raise ValueError("机器标识重复")
        if len(set(self.round_ids)) != len(self.round_ids):
            raise ValueError("轮次标识重复")
        for name, value in [
            ("baseline_min", baseline_min),
            ("baseline_max", baseline_max),
            ("offset_min", offset_min),
            ("offset_max", offset_max),
            ("diff_min", diff_min),
            ("diff_max", diff_max),
        ]:
            _require_int(value, name)
        if baseline_min > baseline_max:
            raise ValueError("基线范围下界超过上界")
        if offset_min > offset_max:
            raise ValueError("偏移范围下界超过上界")
        if diff_min > diff_max:
            raise ValueError("版本差范围下界超过上界")

        self.baseline_min = baseline_min
        self.baseline_max = baseline_max
        self.offset_min = offset_min
        self.offset_max = offset_max
        self.diff_min = diff_min
        self.diff_max = diff_max
        self.treatment_label = treatment_label
        self.baseline_label = baseline_label

        # 节点编号：0..M-1 为机器基线 b_m，M..M+R-1 为轮次偏移 o_r，
        # 末尾追加一个超级源 S。
        self._b_index = {m: i for i, m in enumerate(self.machine_ids)}
        self._o_index = {r: len(self.machine_ids) + i for i, r in enumerate(self.round_ids)}
        self._n_nodes = len(self.machine_ids) + len(self.round_ids)

        # 参数边缓存：analyze/plan_next 会替换为含观测边的完整集合。
        self._base_edges_cache: list = self._all_edges(())

    # -- 图构建 -----------------------------------------------------------

    def _all_edges(self, observations: Iterable[Observation]) -> list:
        """返回含超级源的参数边列表。

        参数边 (u, v, c0, k) 表示约束 ``x_v - x_u <= c0 + k*d``。
        S -> x 权 hi 表示 ``x <= hi``；x -> S 权 -lo 表示 ``x >= lo``。
        """
        edges = []
        for m in self.machine_ids:
            b = self._b_index[m]
            # b <= Bmax：S -> b 权 Bmax；b >= Bmin：b -> S 权 -Bmin
            edges.append((self._n_nodes, b, self.baseline_max, 0))
            edges.append((b, self._n_nodes, -self.baseline_min, 0))
        for r in self.round_ids:
            o = self._o_index[r]
            # o <= Omax：S -> o 权 Omax；o >= Omin：o -> S 权 -Omin
            edges.append((self._n_nodes, o, self.offset_max, 0))
            edges.append((o, self._n_nodes, -self.offset_min, 0))
        for obs in observations:
            edges.extend(self._observation_edges(obs))
        return edges

    def _observation_edges(self, obs: Observation) -> list:
        if obs.machine_id not in self._b_index:
            raise ValueError(f"未知机器: {obs.machine_id!r}")
        if obs.round_id not in self._o_index:
            raise ValueError(f"未知轮次: {obs.round_id!r}")
        b = self._b_index[obs.machine_id]
        o = self._o_index[obs.round_id]
        k = 1 if obs.treatment else 0
        # 真实耗时 t = b_m - o_r + k*d，约束 low <= t <= high：
        #   b - o + kd <= high  <=>  b - o <= high - kd
        #       边 o -> b，参数 (high, -k)
        #   b - o + kd >= low   <=>  o - b <= -low + kd
        #       边 b -> o，参数 (-low, +k)
        return [
            (o, b, obs.high, -k),
            (b, o, -obs.low, k),
        ]

    def _candidate_edges(self, cand: Candidate, value: int) -> list:
        obs = Observation(
            machine_id=cand.machine_id,
            round_id=cand.round_id,
            value=value,
            err_low=cand.err_low,
            err_high=cand.err_high,
            treatment=cand.treatment,
        )
        return self._observation_edges(obs)

    # -- Bellman-Ford -----------------------------------------------------

    def _bellman_ford(self, edges: list, diff: int):
        """全 0 初始化（等价超级源到各点权 0）跑 BF。

        返回 ``(dist, pred_edge)``；检测到负环时返回 ``(None, cycle)``，
        其中 cycle 是负的简单环上的参数边列表（按环顺序排列）。
        """
        n = self._n_nodes + 1
        dist = [0] * n
        pred = [-1] * n
        pred_edge = [None] * n
        for _ in range(n):
            updated = False
            for ei, (u, v, c0, k) in enumerate(edges):
                w = c0 + k * diff
                nd = dist[u] + w
                if nd < dist[v]:
                    dist[v] = nd
                    pred[v] = u
                    pred_edge[v] = ei
                    updated = True
            if not updated:
                return dist, pred_edge
        # 第 n+1 轮：任一可松弛节点必然能到达一个负环。
        for ei, (u, v, c0, k) in enumerate(edges):
            w = c0 + k * diff
            if dist[u] + w < dist[v]:
                pred[v] = u
                pred_edge[v] = ei
                relaxed = v
                break
        else:
            return dist, pred_edge
        # 标准提取：沿前驱先走 n 步到达环上，再回溯出简单环。
        x = relaxed
        for _ in range(n):
            x = pred[x]
        cycle_edges = []
        cur = x
        while True:
            cycle_edges.append(edges[pred_edge[cur]])
            cur = pred[cur]
            if cur == x:
                break
        # BF 保证该闭合环为负环；保留断言式校验便于发现回归。
        weight = sum(c0 + kk * diff for (_, _, c0, kk) in cycle_edges)
        if weight >= 0:
            raise RuntimeError("内部错误：提取出的环不是负环")
        return None, cycle_edges

    def _shortest_path(self, edges: list, diff: int, source: int):
        """单源最短路（源点距离 0，其余无穷大），返回距离数组。

        调用方需保证图无负环（可行性已先经 :meth:`_bellman_ford` 验证）。
        """
        n = self._n_nodes + 1
        inf = 10**30
        dist = [inf] * n
        dist[source] = 0
        for _ in range(n - 1):
            updated = False
            for u, v, c0, k in edges:
                w = c0 + k * diff
                if dist[u] != inf and dist[u] + w < dist[v]:
                    dist[v] = dist[u] + w
                    updated = True
            if not updated:
                break
        return dist

    # -- 可行性与参数搜索 -------------------------------------------------

    def _feasible(self, diff: int, extra_edges: Optional[list] = None) -> bool:
        if diff < self.diff_min or diff > self.diff_max:
            return False
        edges = self._base_edges_cache
        if extra_edges:
            edges = edges + extra_edges
        dist, _ = self._bellman_ford(edges, diff)
        return dist is not None

    def _negative_cycle(self, diff: int, extra_edges: Optional[list] = None):
        edges = self._base_edges_cache
        if extra_edges:
            edges = edges + extra_edges
        dist, cycle = self._bellman_ford(edges, diff)
        if dist is not None:
            return None
        return cycle

    def _find_any_feasible(self, extra_edges: Optional[list] = None):
        """在 [diff_min, diff_max] 内找任一可行 d；不存在返回 None。

        利用负环上 d 的系数定向收紧边界：可行 d 的集合是整数区间。
        """
        lo, hi = self.diff_min, self.diff_max
        guard = 0
        while lo <= hi:
            guard += 1
            if guard > self.diff_max - self.diff_min + 3:
                # 理论上不会发生，保护异常输入。
                raise RuntimeError("参数搜索未收敛")
            mid = (lo + hi) // 2
            cycle = self._negative_cycle(mid, extra_edges)
            if cycle is None:
                return mid
            k_sum = sum(e[3] for e in cycle)
            c_sum = sum(e[2] for e in cycle)
            # 环权 c_sum + k_sum * d < 0；可行性要求其 >= 0。
            if k_sum == 0:
                return None
            if k_sum > 0:
                # d >= ceil(-c_sum / k_sum)，分母为正
                lo = max(lo, _ceil_div_pos(-c_sum, k_sum))
            else:
                # k_sum < 0：d <= floor(-c_sum / k_sum)，分母为负
                hi = min(hi, _floor_div(-c_sum, k_sum))
        return None

    def _find_bound(self, find_min: bool, extra_edges: Optional[list] = None):
        """求可行 d 的最小/最大值；无可行解返回 None。"""
        pivot = self._find_any_feasible(extra_edges)
        if pivot is None:
            return None
        lo, hi = self.diff_min, self.diff_max
        if find_min:
            hi = pivot
            answer = pivot
            while lo <= hi:
                mid = (lo + hi) // 2
                if self._feasible(mid, extra_edges):
                    answer = mid
                    hi = mid - 1
                else:
                    lo = mid + 1
        else:
            lo = pivot
            answer = pivot
            while lo <= hi:
                mid = (lo + hi) // 2
                if self._feasible(mid, extra_edges):
                    answer = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
        return answer

    def _witness(self, diff: int, extra_edges: Optional[list] = None) -> Witness:
        """构造 d 固定时的一整套可行整数配置。"""
        edges = self._base_edges_cache
        if extra_edges:
            edges = edges + extra_edges
        dist, _ = self._bellman_ford(edges, diff)
        if dist is None:
            raise InfeasibleObservationsError("该版本差不可行，无法构造配置")
        source = self._n_nodes
        # BF 给出 x_v - S <= dist[v]；超级源约束使 dist 即变量的一个上界解，
        # 且全幺模保证为整数。取 dist 作为变量值，并夹回声明范围。
        baselines = {}
        for m in self.machine_ids:
            b = self._b_index[m]
            value = dist[b] - dist[source]
            value = min(max(value, self.baseline_min), self.baseline_max)
            baselines[m] = int(value)
        offsets = {}
        for r in self.round_ids:
            o = self._o_index[r]
            value = dist[o] - dist[source]
            value = min(max(value, self.offset_min), self.offset_max)
            offsets[r] = int(value)
        witness = Witness(diff=diff, baselines=baselines, offsets=offsets)
        if not self._witness_satisfies(witness, edges, diff):
            raise RuntimeError("内部错误：构造的配置未满足约束")
        return witness

    def _witness_satisfies(self, witness: Witness, edges: list, diff: int) -> bool:
        values = [0] * (self._n_nodes + 1)
        for m in self.machine_ids:
            values[self._b_index[m]] = witness.baselines[m]
        for r in self.round_ids:
            values[self._o_index[r]] = witness.offsets[r]
        for u, v, c0, k in edges:
            if values[v] - values[u] > c0 + k * diff:
                return False
        return True

    # -- 表达式极值 -------------------------------------------------------

    def _expression_extrema(
        self,
        machine_id: str,
        round_id: str,
        treatment: bool,
        extra_edges: Optional[list] = None,
    ):
        """在当前可行集合上求 t = b_m - o_r + kd 的 (最小值, 最大值)。

        固定 d 时用两次单源最短路：从 o 出发给出 ``b - o`` 上界，
        从 b 出发给出 ``o - b`` 上界（取负即 ``b - o`` 下界）。
        再对所有可行整数 d 取整体极值（面向合成数据，区间有限）。
        """
        if machine_id not in self._b_index:
            raise ValueError(f"未知机器: {machine_id!r}")
        if round_id not in self._o_index:
            raise ValueError(f"未知轮次: {round_id!r}")
        b = self._b_index[machine_id]
        o = self._o_index[round_id]
        k = 1 if treatment else 0
        edges = self._base_edges_cache
        if extra_edges:
            edges = edges + extra_edges
        lo_d = self._find_bound(True, extra_edges)
        hi_d = self._find_bound(False, extra_edges)
        if lo_d is None:
            raise InfeasibleObservationsError("当前观测无可行配置")
        t_min = None
        t_max = None
        for d in range(lo_d, hi_d + 1):
            if not self._feasible(d, extra_edges):
                continue
            # 原图边 u->v 权 w 表示 x_v - x_u <= w。
            # max(b-o)：从 o 到 b 的最短路；
            # max(o-b)：从 b 到 o 的最短路，取负即 min(b-o)。
            dist_from_o = self._shortest_path(edges, d, o)
            diff_bo_max = dist_from_o[b]
            dist_from_b = self._shortest_path(edges, d, b)
            diff_bo_min = -dist_from_b[o]
            t_lo = diff_bo_min + k * d
            t_hi = diff_bo_max + k * d
            t_min = t_lo if t_min is None else min(t_min, t_lo)
            t_max = t_hi if t_max is None else max(t_max, t_hi)
        return int(t_min), int(t_max)

    # -- 公开接口 ---------------------------------------------------------

    def analyze(self, observations: Iterable[Observation]) -> AnalysisResult:
        """求与所有观测相容的版本差整数区间及两端配置。"""
        observations = tuple(observations)
        for obs in observations:
            if not isinstance(obs, Observation):
                raise ValueError("observations 必须全部为 Observation")
        self._base_edges_cache = self._all_edges(observations)
        d_min = self._find_bound(True)
        if d_min is None:
            raise InfeasibleObservationsError("没有任何配置与观测相容")
        d_max = self._find_bound(False)
        low_witness = self._witness(d_min)
        high_witness = self._witness(d_max)
        return AnalysisResult(
            diff_min=d_min,
            diff_max=d_max,
            low_witness=low_witness,
            high_witness=high_witness,
            identifiable=(d_min == d_max),
        )

    def plan_next(
        self,
        observations: Iterable[Observation],
        candidates: Iterable[Candidate],
    ) -> PlanningResult:
        """从允许的补测中选一次，使任何合法结果后的最坏剩余区间最短。

        合法结果 = 与当前某套相容配置一致、且落在补测误差区间内的整数
        观测值。对每个候选枚举其全部合法结果，计算补测后的版本差区间，
        取最坏（最宽）区间；选择最坏区间最窄者，平手时按候选给定顺序
        取第一个。
        """
        observations = tuple(observations)
        candidates = tuple(candidates)
        current = self.analyze(observations)
        if not candidates:
            return PlanningResult(
                chosen=None,
                evaluations=(),
                worst_remaining_width=None,
                current_width=current.width,
            )
        for cand in candidates:
            if not isinstance(cand, Candidate):
                raise ValueError("candidates 必须全部为 Candidate")
            if cand.machine_id not in self._b_index:
                raise ValueError(f"未知机器: {cand.machine_id!r}")
            if cand.round_id not in self._o_index:
                raise ValueError(f"未知轮次: {cand.round_id!r}")

        evaluations = []
        best = None
        for cand in candidates:
            t_min, t_max = self._expression_extrema(
                cand.machine_id, cand.round_id, cand.treatment
            )
            # 观测值 y 合法 <=> 存在真实 t，y-err_low <= t <= y+err_high
            # 即 y in [t_min - err_high, t_max + err_low]
            y_lo = t_min - cand.err_high
            y_hi = t_max + cand.err_low
            legal = list(range(y_lo, y_hi + 1))
            per_results = []
            worst = -1
            best_width = None
            for y in legal:
                extra = self._candidate_edges(cand, y)
                nd_min = self._find_bound(True, extra)
                if nd_min is None:
                    # 由合法值构造方式不应发生；跳过保护。
                    continue
                nd_max = self._find_bound(False, extra)
                width = nd_max - nd_min + 1
                per_results.append((y, nd_min, nd_max))
                worst = max(worst, width)
                best_width = width if best_width is None else min(best_width, width)
            if not per_results:
                continue
            evaluation = PlanningEvaluation(
                candidate=cand,
                legal_values=tuple(legal),
                worst_remaining_width=worst,
                best_remaining_width=best_width,
                results=tuple(per_results),
            )
            evaluations.append(evaluation)
            if best is None or worst < best.worst_remaining_width:
                best = evaluation
        if best is None:
            return PlanningResult(
                chosen=None,
                evaluations=tuple(evaluations),
                worst_remaining_width=None,
                current_width=current.width,
            )
        return PlanningResult(
            chosen=best.candidate,
            evaluations=tuple(evaluations),
            worst_remaining_width=best.worst_remaining_width,
            current_width=current.width,
        )

    # -- 暴力参考实现由测试包 tests/_helpers.py 提供 ----------------------


# ---------------------------------------------------------------------------
# 顶层便捷函数
# ---------------------------------------------------------------------------


def analyze(
    model: BenchmarkModel, observations: Iterable[Observation]
) -> AnalysisResult:
    """``model.analyze`` 的函数式入口。"""
    return model.analyze(observations)


def plan_next(
    model: BenchmarkModel,
    observations: Iterable[Observation],
    candidates: Iterable[Candidate],
) -> PlanningResult:
    """``model.plan_next`` 的函数式入口。"""
    return model.plan_next(observations, candidates)
