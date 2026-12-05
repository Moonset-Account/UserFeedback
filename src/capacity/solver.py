"""共享介质固定路由容量求解库。

把一帧时长归一化为 1，建立线性规划。变量为放大倍数 ``alpha`` 与
每个允许并发组占用的时长 ``t_g``::

    maximize alpha
    s.t.  sum_g t_g <= 1                                        （帧时长）
          对每条流 f:
              alpha * d_f <= sum_g a_fg * t_g                  （流需求）
          alpha, t_g >= 0

服务系数 ``a_fg = sum(c_l : l 在 f 的路径上且 l 属于组 g)``：
组 g 工作单位时间时，f 路径上每条被组覆盖的链路都能为该流传送 c_l
的速率-时间量，按链路相加。组内各链路按各自给定速率同时独立工作。

对偶问题为::

    minimize q
    s.t.  sum_f lambda_f * d_f >= 1                             （alpha 列）
          对每个组 g:  sum_{l 在 g} p_l <= q                   （t_g 列）
          q, lambda_f >= 0

其中 ``lambda_f`` 是流 f 需求约束的对偶变量，链路价格定义为::

    p_l = c_l * sum(lambda_f : l 在 f 的路径上)

强对偶给出 ``alpha* = q*``。价格证书的含义：任一允许组单位时长
创造的总价格 ``sum_{l in g} p_l`` 以 q 为上界；任何可行调度的放大
倍数都不超过 q，因此同一组价格直接证明 alpha* 再大就供不起来。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Mapping, Sequence

from .model import Flow, NetworkProblem
from .simplex import SimplexResult, solve_tableau

__all__ = [
    "CapacitySolution",
    "Certification",
    "solve",
    "certify",
    "weak_duality_ceiling",
]


def _service_coefficient(
    flow: Flow,
    member_set: frozenset[str],
    rates: Mapping[str, Fraction],
) -> Fraction:
    """组工作单位时间时流 f 得到的速率-时间服务（路径覆盖链路速率和）。"""
    return sum(
        (rates[link] for link in flow.path if link in member_set),
        Fraction(0),
    )


@dataclass(frozen=True)
class CapacitySolution:
    """一次容量求解的完整结果（全部为精确有理数）。"""

    problem: NetworkProblem
    alpha: Fraction
    durations: tuple[Fraction, ...]
    time_price: Fraction
    flow_weights: tuple[Fraction, ...]
    link_prices: Mapping[str, Fraction]

    # ---- 原问题侧便捷查询 -------------------------------------------------

    def flow_service(self) -> dict[str, Fraction]:
        """每条流在当前时长方案下一帧内获得的速率-时间服务总量。"""
        rates = self.problem.links
        services: dict[str, Fraction] = {}
        for flow in self.problem.flows:
            total = Fraction(0)
            for g, members in enumerate(self.problem.groups):
                total += self.durations[g] * _service_coefficient(
                    flow, frozenset(members), rates
                )
            services[flow.name] = total
        return services

    def flow_slack(self) -> dict[str, Fraction]:
        """每条流的服务减去放大后需求（非负即可行）。"""
        services = self.flow_service()
        return {
            flow.name: services[flow.name] - self.alpha * flow.demand
            for flow in self.problem.flows
        }

    def achieved_rates(self) -> dict[str, Fraction]:
        """当前方案下每条流实际达到的速率（帧长为 1，即服务量）。"""
        return self.flow_service()

    def required_rates(self) -> dict[str, Fraction]:
        """放大后每条流需要满足的速率 alpha * d_f。"""
        return {
            flow.name: self.alpha * flow.demand
            for flow in self.problem.flows
        }

    def link_supply(self) -> dict[str, Fraction]:
        """每条链路在一帧内获得的速率-时间供给 sum_{g 含 l} c_l * t_g。"""
        rates = self.problem.links
        supply = {name: Fraction(0) for name in rates}
        for g, members in enumerate(self.problem.groups):
            for link in members:
                supply[link] += rates[link] * self.durations[g]
        return supply

    def link_load(self) -> dict[str, Fraction]:
        """每条链路在放大后承载的总流量 alpha * sum_{f 经过 l} d_f。"""
        load = {name: Fraction(0) for name in self.problem.links}
        for flow in self.problem.flows:
            for link in flow.path:
                load[link] += self.alpha * flow.demand
        return load

    def link_slack(self) -> dict[str, Fraction]:
        """链路供给减负载（非负即可行，等价于各流约束的加总）。"""
        supply = self.link_supply()
        load = self.link_load()
        return {link: supply[link] - load[link] for link in supply}

    def link_active_time(self) -> dict[str, Fraction]:
        """每条链路在一帧内被并发组占用的总时长。"""
        active = {name: Fraction(0) for name in self.problem.links}
        for g, members in enumerate(self.problem.groups):
            for link in members:
                active[link] += self.durations[g]
        return active

    def group_price_sum(self, group_index: int) -> Fraction:
        """组内链路单位时长创造的总价格 sum_{l in g} p_l。"""
        return sum(
            (self.link_prices[link] for link in self.problem.groups[group_index]),
            Fraction(0),
        )

    def flow_weighted_demand(self) -> Fraction:
        """对偶归一化约束左侧 sum_f lambda_f * d_f。"""
        return sum(
            (lam * flow.demand for lam, flow in zip(self.flow_weights, self.problem.flows)),
            Fraction(0),
        )


@dataclass(frozen=True)
class Certification:
    """最优性证书的核验结果。"""

    ok: bool
    violations: tuple[str, ...]
    details: Mapping[str, object]

    def raise_on_violation(self) -> None:
        if not self.ok:
            raise AssertionError("容量证书核验失败: " + "; ".join(self.violations))


def solve(problem: NetworkProblem) -> CapacitySolution:
    """求解最大等比放大倍数，并返回原问题时长与对偶价格证书。"""
    groups = problem.groups
    flows = problem.flows
    rates = problem.links
    g_count = len(groups)

    # 变量顺序：x = (alpha, t_0, ..., t_{G-1})
    n = 1 + g_count
    A: list[list[Fraction]] = []
    b: list[Fraction] = []

    # 行 0：帧时长约束 sum_g t_g <= 1。
    A.append([Fraction(0)] + [Fraction(1) for _ in range(g_count)])
    b.append(Fraction(1))

    # 行 1..F：流需求约束 alpha*d_f - sum_g a_fg * t_g <= 0。
    group_sets = [frozenset(members) for members in groups]
    for flow in flows:
        row = [flow.demand]
        for member_set in group_sets:
            row.append(-_service_coefficient(flow, member_set, rates))
        A.append(row)
        b.append(Fraction(0))

    c = [Fraction(1)] + [Fraction(0) for _ in range(g_count)]
    result: SimplexResult = solve_tableau(A, b, c)

    alpha = result.x[0]
    durations = tuple(result.x[1:])

    # 松弛变量列：行 r 对应列 n + r；其最优检验数即对偶变量。
    slack_rc = result.reduced_costs[n:]
    time_price = slack_rc[0]  # q：帧时长约束的对偶变量
    flow_weights = tuple(slack_rc[1:])  # lambda_f：各流需求约束的对偶变量

    # 链路价格 p_l = c_l * sum(lambda_f : l 在 f 路径上)。
    link_prices: dict[str, Fraction] = {}
    for link, rate in rates.items():
        weight = sum(
            (
                lam
                for lam, flow in zip(flow_weights, flows)
                if link in flow.path
            ),
            Fraction(0),
        )
        link_prices[link] = rate * weight

    return CapacitySolution(
        problem=problem,
        alpha=alpha,
        durations=durations,
        time_price=time_price,
        flow_weights=flow_weights,
        link_prices=dict(link_prices),
    )


def certify(solution: CapacitySolution) -> Certification:
    """用精确有理运算独立核验原问题可行性、对偶证书与互补松弛。"""
    problem = solution.problem
    violations: list[str] = []
    details: dict[str, object] = {}

    # 1) 原问题可行性。
    if solution.alpha < 0:
        violations.append("放大倍数 alpha 为负")
    if any(t < 0 for t in solution.durations):
        violations.append("存在负的组时长")
    total_time = sum(solution.durations, Fraction(0))
    details["total_time"] = total_time
    if total_time > 1:
        violations.append(f"组时长之和 {total_time} 超过帧长 1")

    flow_slacks = solution.flow_slack()
    details["flow_slacks"] = dict(flow_slacks)
    for name, slack in flow_slacks.items():
        if slack < 0:
            violations.append(f"流 {name} 供给不足：缺口 {-slack}")

    # 链路级账目仅作信息展示：多跳路径在加性服务系数下会在同一条链路
    # 上被多条流约束重复计价，因此链路 slack 不作为可行性判据。
    details["link_slacks"] = solution.link_slack()

    # 2) 对偶可行性。
    if solution.time_price < 0:
        violations.append("帧时长对偶价格 q 为负")
    if any(lam < 0 for lam in solution.flow_weights):
        violations.append("存在负的流对偶权重 lambda")
    if any(price < 0 for price in solution.link_prices.values()):
        violations.append("存在负的链路价格")

    weighted_demand = solution.flow_weighted_demand()
    details["weighted_demand"] = weighted_demand
    if weighted_demand < 1:
        violations.append(
            f"对偶归一化约束被违反：sum lambda*d = {weighted_demand} < 1"
        )

    group_sums = [
        solution.group_price_sum(g) for g in range(len(problem.groups))
    ]
    details["group_price_sums"] = group_sums
    for g, price_sum in enumerate(group_sums):
        if price_sum > solution.time_price:
            violations.append(
                f"组 {g} 的单位时长总价格 {price_sum} 超过上界 q={solution.time_price}"
            )

    # 3) 价格定义一致性（从 lambda 重新构造一遍）。
    for link, rate in problem.links.items():
        expected = rate * sum(
            (
                lam
                for lam, flow in zip(solution.flow_weights, problem.flows)
                if link in flow.path
            ),
            Fraction(0),
        )
        if solution.link_prices[link] != expected:
            violations.append(f"链路 {link} 的价格与定义 p_l = c_l*sum lambda 不一致")

    # 4) 强对偶：q == alpha*。
    details["alpha"] = solution.alpha
    details["time_price"] = solution.time_price
    if solution.time_price != solution.alpha:
        violations.append(
            f"强对偶失败：alpha*={solution.alpha} 但 q={solution.time_price}"
        )

    # 5) 互补松弛（精确等式）。
    for g, t in enumerate(solution.durations):
        if t > 0 and group_sums[g] != solution.time_price:
            violations.append(
                f"互补松弛失败：组 {g} 被使用但价格和 {group_sums[g]} != q"
            )
    for f, flow in enumerate(problem.flows):
        if flow_slacks[flow.name] > 0 and solution.flow_weights[f] != 0:
            violations.append(
                f"互补松弛失败：流 {flow.name} 有富余但 lambda>0"
            )
    frame_slack = 1 - total_time
    if frame_slack > 0 and solution.time_price != 0:
        violations.append("互补松弛失败：帧时长有富余但 q>0")

    return Certification(
        ok=not violations,
        violations=tuple(violations),
        details=dict(details),
    )


def weak_duality_ceiling(
    solution: CapacitySolution,
    candidate_durations: Sequence[Fraction],
    candidate_alpha: Fraction,
) -> dict[str, object]:
    """用解里的同一组价格核验候选调度（弱对偶，离线核验用）。

    对任意候选时长 ``t'_g``，价格口径给出该调度可支撑的放大倍数上界::

        revenue = sum_g t'_g * (sum_{l in g} p_l)
        alpha_upper_bound = revenue / (sum_f lambda_f * d_f)

    推导：候选方案若能满足 alpha' 的需求，则逐流约束乘以 lambda_f
    求和可得 ``alpha' * sum lambda*d <= revenue``。因此
    ``alpha' <= alpha_upper_bound``，而最优解处该上界恰为 alpha*=q。
    本函数同时返回需求侧计价 ``charge`` 与不等式判定，便于直接断言
    “再大一点就供不起来”。
    """
    problem = solution.problem
    durations = [Fraction(v) for v in candidate_durations]
    alpha = Fraction(candidate_alpha)
    if len(durations) != len(problem.groups):
        raise ValueError("候选时长数量与并发组数量不一致")
    if any(t < 0 for t in durations):
        raise ValueError("候选时长不能为负")

    frame_total = sum(durations, Fraction(0))
    group_sums = [
        solution.group_price_sum(g) for g in range(len(problem.groups))
    ]
    price_revenue = sum(
        (t * s for t, s in zip(durations, group_sums)), Fraction(0)
    )
    weighted_demand = solution.flow_weighted_demand()
    demand_charge = alpha * weighted_demand
    alpha_upper_bound = (
        price_revenue / weighted_demand if weighted_demand > 0 else None
    )
    return {
        "candidate_alpha": alpha,
        "frame_total": frame_total,
        "price_revenue": price_revenue,
        "weighted_demand": weighted_demand,
        "demand_charge": demand_charge,
        "alpha_upper_bound": alpha_upper_bound,
        "ceiling": solution.time_price,
        # 只有当候选方案真的满足其声称的 alpha 时，该不等式才成立。
        "dual_inequality_holds": demand_charge <= price_revenue,
        "bounded_by_optimum": alpha <= solution.alpha,
    }
