"""随机合成小网络的性质测试（固定种子、纯本地、无外部依赖）。

对每个随机网络独立重算原问题账目，并枚举所有组的价格上界与
弱对偶关系，不依赖求解器内部实现。
"""

import random
import sys
import unittest
from fractions import Fraction
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capacity import (  # noqa: E402
    Flow,
    NetworkProblem,
    certify,
    solve,
    weak_duality_ceiling,
)


def _service(flow, group_set, rates):
    return sum(
        (rates[link] for link in flow.path if link in group_set),
        Fraction(0),
    )


class RandomNetworkPropertyTests(unittest.TestCase):
    def test_random_instances_feasible_and_dual_certified(self):
        rng = random.Random(20261206)
        for trial in range(40):
            link_count = rng.randint(2, 5)
            links = {
                f"l{i}": Fraction(rng.randint(1, 12)) for i in range(link_count)
            }
            names = list(links)

            flows = []
            for f in range(rng.randint(1, 3)):
                path_len = rng.randint(1, min(3, link_count))
                path = rng.sample(names, path_len)
                flows.append(
                    Flow.build(
                        f"f{f}",
                        Fraction(rng.randint(1, 6), rng.randint(1, 4)),
                        path,
                    )
                )

            # 随机生成 1..4 个大小 1..link_count 的并发组。
            groups = []
            for _ in range(rng.randint(1, 4)):
                size = rng.randint(1, link_count)
                groups.append(tuple(rng.sample(names, size)))
            # 去重，保持顺序。
            groups = list(dict.fromkeys(groups))

            problem = NetworkProblem.build(links=links, flows=flows, groups=groups)
            solution = solve(problem)
            cert = certify(solution)
            self.assertTrue(cert.ok, f"trial {trial}: {cert.violations}")

            # 独立重算每条流的服务账。
            group_sets = [frozenset(g) for g in groups]
            for flow in flows:
                service = sum(
                    (
                        solution.durations[g]
                        * _service(flow, group_sets[g], links)
                        for g in range(len(groups))
                    ),
                    Fraction(0),
                )
                self.assertGreaterEqual(
                    service,
                    solution.alpha * flow.demand,
                    f"trial {trial} flow {flow.name}",
                )

            # 每个允许组的单位时长总价格严格以 q 为上界。
            for g, members in enumerate(groups):
                price_sum = sum(
                    (solution.link_prices[link] for link in members),
                    Fraction(0),
                )
                self.assertLessEqual(price_sum, solution.time_price)

            # 弱对偶：任意候选时长给出的放大倍数上界都不超过 alpha*，
            # 且把 alpha 取为该上界的 99% 时价格不等式必然成立。
            raw = [Fraction(rng.randint(0, 5), rng.randint(1, 5)) for _ in groups]
            scale = sum(raw, Fraction(0))
            if scale > 1:
                raw = [v / scale for v in raw]
            audit = weak_duality_ceiling(solution, raw, Fraction(0))
            if audit["alpha_upper_bound"] is not None:
                self.assertLessEqual(
                    audit["alpha_upper_bound"], solution.alpha
                )
                feasible_alpha = (
                    audit["alpha_upper_bound"] * Fraction(99, 100)
                )
                ok_audit = weak_duality_ceiling(
                    solution, raw, feasible_alpha
                )
                self.assertTrue(ok_audit["dual_inequality_holds"])
                self.assertTrue(ok_audit["bounded_by_optimum"])

    def test_all_subset_groups_certified_on_fixed_network(self):
        # 把 3 条链路的所有非空子集都作为允许组，枚举价格上界。
        links = {"l1": 2, "l2": 3, "l3": 5}
        names = list(links)
        groups = [
            combo
            for size in range(1, 4)
            for combo in combinations(names, size)
        ]
        problem = NetworkProblem.build(
            links=links,
            flows=[
                Flow.build("f1", 1, ["l1", "l2"]),
                Flow.build("f2", 2, ["l2", "l3"]),
            ],
            groups=groups,
        )
        solution = solve(problem)
        certify(solution).raise_on_violation()
        for g, members in enumerate(groups):
            self.assertLessEqual(
                solution.group_price_sum(g), solution.time_price
            )
        # 7 个组、2 条流，变量与约束规模合理。
        self.assertEqual(len(solution.durations), 7)
        self.assertEqual(len(solution.flow_weights), 2)


if __name__ == "__main__":
    unittest.main()
