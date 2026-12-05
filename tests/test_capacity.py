"""容量求解库端到端测试：全部使用本地合成网络，无外部系统。

约定：帧长归一化为 1，服务系数 a_fg 为流 f 路径上被组 g 覆盖的
链路速率之和；链路价格 p_l = c_l * sum(lambda_f : l 在 f 路径上)。
"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capacity import (  # noqa: E402
    Certification,
    Flow,
    NetworkProblem,
    certify,
    solve,
    weak_duality_ceiling,
)


def F(value) -> Fraction:
    return Fraction(value)


class SingleLinkTests(unittest.TestCase):
    def setUp(self):
        # 一条链路 c=10，一个流需求 4，唯一并发组就是该链路。
        self.problem = NetworkProblem.build(
            links={"l1": 10},
            flows=[Flow.build("f1", 4, ["l1"])],
            groups=[("l1",)],
        )
        self.solution = solve(self.problem)

    def test_optimal_scale_and_duration(self):
        # 10 t >= 4a, t<=1 -> a* = 10/4 = 5/2。
        self.assertEqual(self.solution.alpha, F("5/2"))
        self.assertEqual(self.solution.durations, (F(1),))
        self.assertEqual(self.solution.required_rates()["f1"], F(10))
        self.assertEqual(self.solution.achieved_rates()["f1"], F(10))

    def test_prices_prove_ceiling(self):
        cert = certify(self.solution)
        self.assertIsInstance(cert, Certification)
        cert.raise_on_violation()
        # lambda = 1/d = 1/4；p_l = c*lambda = 10/4 = 5/2 = q = alpha*。
        self.assertEqual(self.solution.time_price, F("5/2"))
        self.assertEqual(self.solution.flow_weights, (F("1/4"),))
        self.assertEqual(self.solution.link_prices["l1"], F("5/2"))
        self.assertEqual(self.solution.group_price_sum(0), F("5/2"))

    def test_link_active_time(self):
        self.assertEqual(self.solution.link_active_time(), {"l1": F(1)})


class TimeSharingTests(unittest.TestCase):
    def setUp(self):
        # 两条互不并发的链路：组 (l1,) 与 (l2,)，按时间片分享一帧。
        self.problem = NetworkProblem.build(
            links={"l1": 6, "l2": 4},
            flows=[
                Flow.build("f1", 3, ["l1"]),
                Flow.build("f2", 2, ["l2"])],
            groups=[("l1",), ("l2",)],
        )
        self.solution = solve(self.problem)

    def test_optimal_scale(self):
        # 6 t1 >= 3a -> t1>=a/2；4 t2 >= 2a -> t2>=a/2；t1+t2<=1 -> a<=1。
        self.assertEqual(self.solution.alpha, F(1))
        t1, t2 = self.solution.durations
        self.assertEqual(t1, F("1/2"))
        self.assertEqual(t2, F("1/2"))
        self.assertEqual(self.solution.achieved_rates()["f1"], F(3))
        self.assertEqual(self.solution.achieved_rates()["f2"], F(2))

    def test_dual_prices(self):
        cert = certify(self.solution)
        cert.raise_on_violation()
        # lambda1=1/6, lambda2=1/4；p1=6/6=1, p2=4/4=1，q=1=alpha*。
        self.assertEqual(self.solution.time_price, F(1))
        self.assertEqual(self.solution.flow_weights, (F("1/6"), F("1/4")))
        self.assertEqual(self.solution.flow_weighted_demand(), F(1))
        # 两个组都被使用 -> 互补松弛要求两个价格和都等于 q。
        self.assertEqual(self.solution.group_price_sum(0), F(1))
        self.assertEqual(self.solution.group_price_sum(1), F(1))
        self.assertEqual(self.solution.link_prices["l1"], F(1))
        self.assertEqual(self.solution.link_prices["l2"], F(1))


class ConcurrentGroupTests(unittest.TestCase):
    def setUp(self):
        # 两条链路允许同帧并发，组 (l1, l2) 内各按自身速率工作。
        self.problem = NetworkProblem.build(
            links={"l1": 6, "l2": 4},
            flows=[
                Flow.build("f1", 3, ["l1"]),
                Flow.build("f2", 2, ["l2"])],
            groups=[("l1", "l2")],
        )
        self.solution = solve(self.problem)

    def test_concurrency_doubles_capacity(self):
        # 单组 t=1：f1 服务 6 >= 3a -> a<=2；f2 服务 4 >= 2a -> a<=2。
        self.assertEqual(self.solution.alpha, F(2))
        self.assertEqual(self.solution.durations, (F(1),))
        self.assertEqual(self.solution.achieved_rates()["f1"], F(6))
        self.assertEqual(self.solution.achieved_rates()["f2"], F(4))

    def test_certification(self):
        certify(self.solution).raise_on_violation()
        # lambda1=1/3, lambda2=1/2；p1=2, p2=2；组价格和 4 = q = alpha*=2？
        # 由强对偶 q 必为 2，具体 lambda 由单纯形在退化基中给出，
        # 这里只核验证书恒等式与非负性，数值由 certify 精确校验。
        self.assertEqual(self.solution.time_price, F(2))
        self.assertEqual(
            self.solution.flow_weighted_demand(), F(1)
        )
        self.assertEqual(
            self.solution.group_price_sum(0), self.solution.time_price
        )


class TandemPathTests(unittest.TestCase):
    def setUp(self):
        # 一条流穿过两条串联链路；服务系数对覆盖链路按速率求和。
        self.problem = NetworkProblem.build(
            links={"l1": 5, "l2": 7},
            flows=[Flow.build("f1", 2, ["l1", "l2"])],
            groups=[("l1",), ("l2",), ("l1", "l2")],
        )
        self.solution = solve(self.problem)

    def test_optimal_scale_and_durations(self):
        # g0 服务 5，g1 服务 7，g2 服务 12；t2=1 时 2a<=12 -> a*=6。
        self.assertEqual(self.solution.alpha, F(6))
        self.assertEqual(self.solution.durations[2], F(1))
        self.assertEqual(self.solution.durations[0], F(0))
        self.assertEqual(self.solution.durations[1], F(0))
        self.assertEqual(self.solution.achieved_rates()["f1"], F(12))
        # 流级服务约束取等，无富余。
        self.assertEqual(self.solution.flow_slack()["f1"], F(0))

    def test_certification_and_complementary_slackness(self):
        cert = certify(self.solution)
        cert.raise_on_violation()
        # lambda = 1/d = 1/2；p1=5/2, p2=7/2。
        self.assertEqual(self.solution.flow_weights, (F("1/2"),))
        self.assertEqual(self.solution.link_prices["l1"], F("5/2"))
        self.assertEqual(self.solution.link_prices["l2"], F("7/2"))
        # 组价格和：g0=5/2, g1=7/2, g2=6=q=alpha*；只有 g2 被使用。
        self.assertEqual(self.solution.group_price_sum(0), F("5/2"))
        self.assertEqual(self.solution.group_price_sum(1), F("7/2"))
        self.assertEqual(self.solution.group_price_sum(2), F(6))
        self.assertEqual(self.solution.time_price, F(6))
        self.assertLess(self.solution.group_price_sum(0), self.solution.time_price)
        self.assertLess(self.solution.group_price_sum(1), self.solution.time_price)


class InterleavingGroupsTests(unittest.TestCase):
    def setUp(self):
        # 三条链路、三个交错并发组，多次转轴的主要场景。
        # 组: g0=(l1,l2), g1=(l2,l3), g2=(l1,l3)，速率均为 3。
        # 流 f1: l1->l2 需求 3；f2: l2->l3 需求 3。
        self.problem = NetworkProblem.build(
            links={"l1": 3, "l2": 3, "l3": 3},
            flows=[
                Flow.build("f1", 3, ["l1", "l2"]),
                Flow.build("f2", 3, ["l2", "l3"])],
            groups=[("l1", "l2"), ("l2", "l3"), ("l1", "l3")],
        )
        self.solution = solve(self.problem)

    def test_optimal_scale_rational(self):
        # 服务系数：f1 在 g0 得 6、g2 得 3；f2 在 g1 得 6、g2 得 3。
        # 3a <= 6t0 + 3t2；3a <= 6t1 + 3t2；t0+t1+t2<=1。
        # 只用 g2（t2=1）：两条流都得到 3，3a<=3 -> a*=3/2。
        self.assertEqual(self.solution.alpha, F("3/2"))
        self.assertEqual(sum(self.solution.durations), F(1))
        required = self.solution.required_rates()
        achieved = self.solution.achieved_rates()
        for name in ("f1", "f2"):
            self.assertEqual(achieved[name], required[name])
            self.assertEqual(achieved[name], F("9/2"))
        for name, slack in self.solution.flow_slack().items():
            self.assertEqual(slack, F(0), name)

    def test_full_certification(self):
        cert = certify(self.solution)
        cert.raise_on_violation()
        for g in range(3):
            self.assertLessEqual(
                self.solution.group_price_sum(g), self.solution.time_price
            )
        self.assertEqual(self.solution.time_price, F("3/2"))
        self.assertEqual(self.solution.flow_weighted_demand(), F(1))
        # 退化问题存在多个最优时长组合（如 t2=1 或 t0=t1=1/2），
        # 只断言被使用组的价格和等于 q、未使用组不超过 q。
        for g, t in enumerate(self.solution.durations):
            if t > 0:
                self.assertEqual(
                    self.solution.group_price_sum(g), self.solution.time_price
                )


class UnservableFlowTests(unittest.TestCase):
    def test_no_group_covers_any_path_link_gives_zero_scale(self):
        # 流需要 l1 与 l2，但给定组只含与路径无关的链路 l3。
        problem = NetworkProblem.build(
            links={"l1": 5, "l2": 5, "l3": 5},
            flows=[Flow.build("f1", 2, ["l1", "l2"])],
            groups=[("l3",)],
        )
        solution = solve(problem)
        self.assertEqual(solution.alpha, F(0))
        cert = certify(solution)
        cert.raise_on_violation()
        # alpha=0 时对偶目标 q=0；所有允许组的单位时长价格上界都是 0。
        self.assertEqual(solution.time_price, F(0))
        self.assertEqual(solution.group_price_sum(0), F(0))
        # 组内链路 l3 不承载任何流，其价格为 0。
        self.assertEqual(solution.link_prices["l3"], F(0))
        # 对偶归一化约束 sum lambda*d >= 1 仍然取等（alpha 列检验数为 0）。
        self.assertEqual(solution.flow_weighted_demand(), F(1))
        # 路径链路可以带正的影子价格，但它们不出现在任何允许组中，
        # 因此不会违反“组价格和 <= q=0”的约束。
        self.assertGreater(solution.link_prices["l1"], F(0))
        self.assertGreater(solution.link_prices["l2"], F(0))

    def test_partial_coverage_still_services_path_links(self):
        # 组只覆盖路径中的一条链路时，服务系数为该链路速率（非零）。
        problem = NetworkProblem.build(
            links={"l1": 5, "l2": 5},
            flows=[Flow.build("f1", 2, ["l1", "l2"])],
            groups=[("l1",), ("l2",)],
        )
        solution = solve(problem)
        # 5t1 + 5t2 >= 2a, t1+t2<=1 -> a* = 5/2。
        self.assertEqual(solution.alpha, F("5/2"))
        certify(solution).raise_on_violation()


class IdleFrameTests(unittest.TestCase):
    def test_optimum_uses_full_frame_when_price_positive(self):
        # 需求很小，但最大化 alpha 会把帧用满；q>0 时互补松弛要求取等。
        problem = NetworkProblem.build(
            links={"l1": 100},
            flows=[Flow.build("f1", 1, ["l1"])],
            groups=[("l1",)],
        )
        solution = solve(problem)
        self.assertEqual(solution.alpha, F(100))
        self.assertEqual(sum(solution.durations), F(1))
        certify(solution).raise_on_violation()


class RationalInputTests(unittest.TestCase):
    def test_string_fractions_and_aggregated_flows(self):
        # 两条流共享同一链路，需求 1/3 与 1/6，速率 1/2。
        # 单组 t=1：a/3 <= 1/2 -> a<=3/2；a/6 <= 1/2 -> a<=3。
        # 紧约束是第一条流，a*=3/2，第二条流的 lambda 退化为 0。
        problem = NetworkProblem.build(
            links={"l1": "1/2"},
            flows=[
                Flow.build("f1", "1/3", ["l1"]),
                Flow.build("f2", "1/6", ["l1"])],
            groups=[("l1",)],
        )
        solution = solve(problem)
        self.assertEqual(solution.alpha, F("3/2"))
        self.assertEqual(solution.durations, (F(1),))
        certify(solution).raise_on_violation()
        self.assertIsInstance(solution.link_prices["l1"], Fraction)
        self.assertEqual(solution.group_price_sum(0), F("3/2"))
        # 非紧约束流对偶权重为 0（退化）。
        self.assertEqual(solution.flow_weights[1], F(0))
        self.assertEqual(solution.flow_weights[0], F(3))

    def test_float_inputs_rejected(self):
        with self.assertRaises(TypeError):
            NetworkProblem.build(
                links={"l1": 1.0},
                flows=[Flow.build("f1", 1, ["l1"])],
                groups=[("l1",)],
            )
        with self.assertRaises(TypeError):
            Flow.build("f1", 1.5, ["l1"])

    def test_all_outputs_are_fractions(self):
        problem = NetworkProblem.build(
            links={"l1": 3, "l2": 7},
            flows=[Flow.build("f1", 2, ["l1", "l2"])],
            groups=[("l1", "l2")],
        )
        solution = solve(problem)
        self.assertIsInstance(solution.alpha, Fraction)
        for t in solution.durations:
            self.assertIsInstance(t, Fraction)
        for p in solution.link_prices.values():
            self.assertIsInstance(p, Fraction)
        self.assertIsInstance(solution.time_price, Fraction)
        for lam in solution.flow_weights:
            self.assertIsInstance(lam, Fraction)


class WeakDualityTests(unittest.TestCase):
    def test_any_feasible_schedule_bounded_by_prices(self):
        problem = NetworkProblem.build(
            links={"l1": 6, "l2": 4},
            flows=[
                Flow.build("f1", 3, ["l1"]),
                Flow.build("f2", 2, ["l2"])],
            groups=[("l1",), ("l2",)],
        )
        solution = solve(problem)

        # 候选调度只用一半帧长，按比例只能达到 alpha=1/2 的需求。
        audit = weak_duality_ceiling(
            solution,
            candidate_durations=[F("1/4"), F("1/4")],
            candidate_alpha=F("1/2"),
        )
        self.assertTrue(audit["dual_inequality_holds"])
        self.assertTrue(audit["bounded_by_optimum"])
        self.assertEqual(audit["ceiling"], F(1))
        # charge = alpha * sum lambda*d = 1/2 * 1 = 1/2。
        self.assertEqual(audit["demand_charge"], F("1/2"))

        # 超过最优倍数的候选 alpha 必然越界（弱对偶不等式被破坏）。
        bad = weak_duality_ceiling(
            solution,
            candidate_durations=[F("1/2"), F("1/2")],
            candidate_alpha=F("3/2"),
        )
        self.assertFalse(bad["dual_inequality_holds"])
        self.assertFalse(bad["bounded_by_optimum"])

    def test_repeated_solve_is_deterministic(self):
        problem = NetworkProblem.build(
            links={"l1": 3, "l2": 3, "l3": 3},
            flows=[
                Flow.build("f1", 3, ["l1", "l2"]),
                Flow.build("f2", 3, ["l2", "l3"])],
            groups=[("l1", "l2"), ("l2", "l3"), ("l1", "l3")],
        )
        first = solve(problem)
        second = solve(problem)
        self.assertEqual(first.alpha, second.alpha)
        self.assertEqual(first.durations, second.durations)
        self.assertEqual(first.link_prices, second.link_prices)
        self.assertEqual(first.flow_weights, second.flow_weights)


class InputValidationTests(unittest.TestCase):
    def _base_kwargs(self):
        return dict(
            links={"l1": 5},
            flows=[Flow.build("f1", 2, ["l1"])],
            groups=[("l1",)],
        )

    def test_empty_links(self):
        kwargs = self._base_kwargs()
        kwargs["links"] = {}
        with self.assertRaises(ValueError):
            NetworkProblem.build(**kwargs)

    def test_nonpositive_rate_or_demand(self):
        with self.assertRaises(ValueError):
            NetworkProblem.build(
                links={"l1": 0},
                flows=[Flow.build("f1", 2, ["l1"])],
                groups=[("l1",)],
            )
        with self.assertRaises(ValueError):
            Flow.build("f1", 0, ["l1"])
        with self.assertRaises(ValueError):
            Flow.build("f1", -2, ["l1"])

    def test_unknown_link_references(self):
        with self.assertRaises(ValueError):
            NetworkProblem.build(
                links={"l1": 5},
                flows=[Flow.build("f1", 2, ["l9"])],
                groups=[("l1",)],
            )
        with self.assertRaises(ValueError):
            NetworkProblem.build(
                links={"l1": 5},
                flows=[Flow.build("f1", 2, ["l1"])],
                groups=[("l9",)],
            )

    def test_empty_path_or_group(self):
        with self.assertRaises(ValueError):
            Flow.build("f1", 2, [])
        with self.assertRaises(ValueError):
            NetworkProblem.build(
                links={"l1": 5},
                flows=[Flow.build("f1", 2, ["l1"])],
                groups=[()],
            )

    def test_duplicates_rejected(self):
        with self.assertRaises(ValueError):
            Flow.build("f1", 2, ["l1", "l1"])
        with self.assertRaises(ValueError):
            NetworkProblem.build(
                links={"l1": 5},
                flows=[Flow.build("f1", 2, ["l1"])],
                groups=[("l1", "l1")],
            )

    def test_duplicate_flow_names(self):
        with self.assertRaises(ValueError):
            NetworkProblem.build(
                links={"l1": 5},
                flows=[
                    Flow.build("f1", 2, ["l1"]),
                    Flow.build("f1", 1, ["l1"]),
                ],
                groups=[("l1",)],
            )


if __name__ == "__main__":
    unittest.main()
