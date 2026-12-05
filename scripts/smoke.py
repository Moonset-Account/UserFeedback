"""题面风格端到端冒烟脚本（本地合成数据，离线运行）。"""

import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capacity import (  # noqa: E402
    Flow,
    NetworkProblem,
    certify,
    solve,
    weak_duality_ceiling,
)


def main() -> None:
    problem = NetworkProblem.build(
        links={"l1": "6", "l2": "4", "l3": "8"},
        flows=[
            Flow.build("video", "3/2", ["l1", "l2"]),
            Flow.build("voice", "2", ["l2", "l3"]),
        ],
        groups=[("l1", "l2"), ("l2", "l3"), ("l1", "l3")],
    )
    sol = solve(problem)
    print("alpha*      =", sol.alpha)
    print("durations   =", sol.durations, "sum =", sum(sol.durations))
    print("q           =", sol.time_price)
    print("lambdas     =", sol.flow_weights)
    print("link prices =", dict(sol.link_prices))
    print("group sums  =", [sol.group_price_sum(g) for g in range(3)])
    print("flow slack  =", sol.flow_slack())
    print("weighted d  =", sol.flow_weighted_demand())

    cert = certify(sol)
    print("cert ok     =", cert.ok, cert.violations)
    assert cert.ok

    overshoot = weak_duality_ceiling(
        sol, sol.durations, sol.alpha + Fraction(1, 1000)
    )
    print(
        "overshoot bounded:",
        overshoot["bounded_by_optimum"],
        "inequality holds:",
        overshoot["dual_inequality_holds"],
    )
    assert overshoot["bounded_by_optimum"] is False
    assert overshoot["dual_inequality_holds"] is False

    half = weak_duality_ceiling(sol, sol.durations, sol.alpha / 2)
    assert half["dual_inequality_holds"] and half["bounded_by_optimum"]
    print("half-scale audit ok:", half["dual_inequality_holds"])

    # 最优时长下，弱对偶上界恰好等于 alpha*；任意次优时长的上界不超过它。
    optimal_audit = weak_duality_ceiling(sol, sol.durations, Fraction(0))
    print("alpha upper bound at optimal durations:",
          optimal_audit["alpha_upper_bound"])
    assert optimal_audit["alpha_upper_bound"] == sol.alpha
    short = [Fraction(1, len(sol.durations))] + [Fraction(0)] * (
        len(sol.durations) - 1
    )
    short_audit = weak_duality_ceiling(sol, short, Fraction(0))
    print("alpha upper bound at a half-frame schedule:",
          short_audit["alpha_upper_bound"])
    assert short_audit["alpha_upper_bound"] <= sol.alpha


if __name__ == "__main__":
    main()
