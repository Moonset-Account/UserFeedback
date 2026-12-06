"""可靠性库的离线精确单测。

所有期望值均为手工逐项复算得到的有理数；运行：

    python -m unittest -v tests.test_reliability
"""

from __future__ import annotations

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reliability import (  # noqa: E402
    ComponentSpec,
    StandbySpec,
    SubServiceSpec,
    Topology,
    evaluate,
)


def F(value: object) -> Fraction:
    return Fraction(value)  # type: ignore[arg-type]


class SingleComponentTests(unittest.TestCase):
    """无备件、每拍失效概率恒为 1/2：几何分布，可直接复算。"""

    def setUp(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "disk", initial_age=0)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"disk": {0: F("1/2"), 1: F("1/2"), 2: F("1/2")}},
        )
        self.result = evaluate(topo, horizon=3)

    def test_availability_is_geometric(self) -> None:
        self.assertEqual(
            self.result.availability,
            [F(1), F("1/2"), F("1/4"), F("1/8")],
        )

    def test_first_unavailable_distribution(self) -> None:
        self.assertEqual(
            self.result.first_unavailable_dist,
            {1: F("1/2"), 2: F("1/4"), 3: F("1/8")},
        )
        self.assertEqual(self.result.no_unavailable_probability, F("1/8"))
        self.assertEqual(
            sum(self.result.first_unavailable_dist.values(), F(0))
            + self.result.no_unavailable_probability,
            F(1),
        )

    def test_no_recovery_without_standby(self) -> None:
        # 失效不可逆：没有短暂停顿后恢复，首次停顿即永久停顿
        self.assertEqual(self.result.brief_interruption_count_dist, {0: F(1)})
        self.assertEqual(self.result.brief_interruption_probability, F(0))
        self.assertEqual(
            self.result.terminal_failure_time_dist,
            {1: F("1/2"), 2: F("1/4"), 3: F("1/8")},
        )
        self.assertEqual(self.result.no_terminal_failure_probability, F("1/8"))
        self.assertEqual(
            self.result.first_outage_recovered_dist,
            {},
        )
        self.assertEqual(
            self.result.first_outage_unrecovered_dist,
            {1: F("1/2"), 2: F("1/4"), 3: F("1/8")},
        )


class ColdStandbySwitchFailureTests(unittest.TestCase):
    """冷备 + 切换失败概率 1/2，三拍全枚举（README 同款手算例）。

    A 为主用件，B 为冷备，两者各拍失效概率均为 1/2，切换失败概率 1/2。
    """

    def setUp(self) -> None:
        half = F("1/2")
        topo = Topology(
            components=[
                ComponentSpec("A", "disk", 0),
                ComponentSpec("B", "disk", 0),
            ],
            sub_services=[
                SubServiceSpec(
                    "svc",
                    "A",
                    standbys=[StandbySpec("B", cold=True)],
                    switch_failure_probability=half,
                )
            ],
            failure_tables={"disk": {0: half, 1: half, 2: half}},
        )
        self.result = evaluate(topo, horizon=3)

    def test_per_tick_availability(self) -> None:
        self.assertEqual(
            self.result.availability,
            [F(1), F("1/2"), F("1/2"), F("3/8")],
        )

    def test_first_unavailable_split_recovered_vs_unrecovered(self) -> None:
        self.assertEqual(
            self.result.first_unavailable_dist,
            {1: F("1/2"), 2: F("1/4"), 3: F("1/8")},
        )
        self.assertEqual(self.result.no_unavailable_probability, F("1/8"))
        # 首次停顿在第 1 拍：切换成功（1/4）后恢复，切换失败（1/4）永久 down
        # 首次停顿在第 2 拍：第 3 拍切换成功 1/8 / 失败 1/8
        # 首次停顿在第 3 拍：窗口内来不及恢复 1/8
        self.assertEqual(
            self.result.first_outage_recovered_dist,
            {1: F("1/4"), 2: F("1/8")},
        )
        self.assertEqual(
            self.result.first_outage_unrecovered_dist,
            {1: F("1/4"), 2: F("1/8"), 3: F("1/8")},
        )

    def test_brief_interruptions_counted_separately(self) -> None:
        # t1->t2 恢复 1/4；t2->t3 恢复 1/8；不存在同一轨迹恢复两次
        self.assertEqual(
            self.result.brief_interruption_count_dist,
            {0: F("5/8"), 1: F("3/8")},
        )
        self.assertEqual(
            self.result.brief_interruption_probability, F("3/8")
        )

    def test_terminal_distribution(self) -> None:
        self.assertEqual(
            self.result.terminal_failure_time_dist,
            {2: F("1/4"), 3: F("1/8")},
        )
        self.assertEqual(self.result.no_terminal_failure_probability, F("5/8"))


class ColdStandbyDoesNotAgeTests(unittest.TestCase):
    """冷备启用前不老化：若错误老化会在缺失年龄键上抛 KeyError。"""

    def test_cold_age_frozen_until_activation(self) -> None:
        # 表中故意不存在年龄 1：冷备 B 在切换拍内若被老化即会触发 KeyError
        topo = Topology(
            components=[
                ComponentSpec("A", "wear", initial_age=5),
                ComponentSpec("B", "fresh", initial_age=0),
            ],
            sub_services=[
                SubServiceSpec(
                    "svc",
                    "A",
                    standbys=[StandbySpec("B", cold=True)],
                    switch_failure_probability=F(0),
                )
            ],
            failure_tables={
                "wear": {5: F("1/2"), 6: F(1), 7: F(1)},
                "fresh": {0: F("1/3")},
            },
        )
        result = evaluate(topo, horizon=3)
        # 第 1 拍 A 以 1/2 失效；第 2 拍存活分支的 A（年龄 6）必然失效
        self.assertEqual(result.availability, [F(1), F("1/2"), F("1/4"), F("1/4")])
        # 第 2 拍切换成功后 B 才启用；第 3 拍 B 以年龄 0 的 1/3 失效
        self.assertEqual(result.first_unavailable_dist.get(3), F("1/12"))
        self.assertEqual(result.no_unavailable_probability, F("1/6"))


class HotVsColdTests(unittest.TestCase):
    """相同部件、相同表：热备持续老化，冷备冻结，终态不同。"""

    TABLE = {0: F(0), 1: F(1)}  # 年龄 0 必存活，年龄 1 必失效

    def _topology(self, cold: bool) -> Topology:
        return Topology(
            components=[
                ComponentSpec("A", "t", 0),
                ComponentSpec("B", "t", 0),
            ],
            sub_services=[
                SubServiceSpec(
                    "svc",
                    "A",
                    standbys=[StandbySpec("B", cold=cold)],
                    switch_failure_probability=F(0),
                )
            ],
            failure_tables={"t": self.TABLE},
        )

    def test_cold_standby_survives_for_switch(self) -> None:
        result = evaluate(self._topology(cold=True), horizon=2)
        # 第 2 拍 A 必失效进入切换，冷备 B 仍为年龄 0、完好
        self.assertEqual(result.availability, [F(1), F(1), F(0)])
        self.assertEqual(result.terminal_failure_time_dist, {})
        self.assertEqual(result.no_terminal_failure_probability, F(1))
        self.assertEqual(result.first_unavailable_dist, {2: F(1)})

    def test_hot_standby_ages_and_fails_first(self) -> None:
        result = evaluate(self._topology(cold=False), horizon=2)
        # B 在第 1 拍老化到年龄 1 并必失效；第 2 拍 A 失效后无可用备件 -> down
        self.assertEqual(result.availability, [F(1), F(1), F(0)])
        self.assertEqual(result.terminal_failure_time_dist, {2: F(1)})
        self.assertEqual(result.no_terminal_failure_probability, F(0))


class SharedComponentTests(unittest.TestCase):
    """同一物理部件被两个子服务引用时只抽样一次：失效完全相关。"""

    def test_single_physical_sample_drives_both_subservices(self) -> None:
        topo = Topology(
            components=[ComponentSpec("X", "shared", 0)],
            sub_services=[
                SubServiceSpec("a", "X"),
                SubServiceSpec("b", "X"),
            ],
            failure_tables={"shared": {0: F("1/2"), 1: F("1/2")}},
        )
        result = evaluate(topo, horizon=1)
        # 若独立抽两次，联合可用率只会是 1/4；单次抽样下为 1/2
        self.assertEqual(result.availability, [F(1), F("1/2")])
        self.assertEqual(result.sub_service_availability["a"], [F(1), F("1/2")])
        self.assertEqual(result.sub_service_availability["b"], [F(1), F("1/2")])
        self.assertEqual(result.first_unavailable_dist, {1: F("1/2")})
        self.assertEqual(result.no_unavailable_probability, F("1/2"))
        # 两个子服务同生共死，任一可用率与总服务完全一致
        self.assertEqual(
            result.sub_service_availability["a"], result.availability
        )


class MultipleStandbyTests(unittest.TestCase):
    """多备件：切换按列表顺序，已失效热备被跳过，冷备随后接管。"""

    def test_failed_hot_standby_skipped_cold_takes_over(self) -> None:
        topo = Topology(
            components=[
                ComponentSpec("A", "t", 0),
                ComponentSpec("H", "t", 0),  # 热备
                ComponentSpec("C", "t", 0),  # 冷备
            ],
            sub_services=[
                SubServiceSpec(
                    "svc",
                    "A",
                    standbys=[
                        StandbySpec("H", cold=False),
                        StandbySpec("C", cold=True),
                    ],
                    switch_failure_probability=F(0),
                )
            ],
            failure_tables={"t": {0: F(0), 1: F(1)}},
        )
        result = evaluate(topo, horizon=3)
        # t1：A 存活；H 老化到 1 必失效，C 冻结
        # t2：A 老化到 1 必失效，H 已坏被跳过，切换 C（该拍不可用）
        # t3：切换成功，C 以年龄 0 运行，必存活 -> 恢复
        self.assertEqual(result.availability, [F(1), F(1), F(0), F(1)])
        self.assertEqual(result.first_unavailable_dist, {2: F(1)})
        self.assertEqual(result.first_outage_recovered_dist, {2: F(1)})
        self.assertEqual(
            result.brief_interruption_count_dist, {1: F(1)}
        )
        self.assertEqual(result.terminal_failure_time_dist, {})


class CertainSwitchFailureTests(unittest.TestCase):
    """切换失败概率为 1：一拍切换后备件启用失败，子服务永久 down。"""

    def test_certain_failure_leads_to_terminal_down(self) -> None:
        # 主用件第 1 拍必然失效：第 1 拍进入切换，第 2 拍切换必败 -> 永久 down
        topo = Topology(
            components=[
                ComponentSpec("A", "d", 0),
                ComponentSpec("B", "d", 0),
            ],
            sub_services=[
                SubServiceSpec(
                    "svc",
                    "A",
                    standbys=[StandbySpec("B", cold=True)],
                    switch_failure_probability=F(1),
                )
            ],
            failure_tables={"d": {0: F(1), 1: F(1)}},
        )
        result = evaluate(topo, horizon=2)
        self.assertEqual(result.availability, [F(1), F(0), F(0)])
        self.assertEqual(result.first_unavailable_dist, {1: F(1)})
        self.assertEqual(result.terminal_failure_time_dist, {2: F(1)})
        self.assertEqual(result.no_unavailable_probability, F(0))
        self.assertEqual(result.no_terminal_failure_probability, F(0))
        self.assertEqual(result.brief_interruption_probability, F(0))


class ConservationAndExactTypeTests(unittest.TestCase):
    """非平凡有理输入下的质量守恒与全链路 Fraction 类型检查。"""

    def setUp(self) -> None:
        topo = Topology(
            components=[
                ComponentSpec("A", "p", 0),
                ComponentSpec("B", "q", 0),
            ],
            sub_services=[
                SubServiceSpec(
                    "svc",
                    "A",
                    standbys=[StandbySpec("B", cold=True)],
                    switch_failure_probability=F("1/4"),
                )
            ],
            failure_tables={
                "p": {0: F("1/3"), 1: F("1/2"), 2: F("1/2"), 3: F(1)},
                "q": {0: F("2/5"), 1: F("1/2"), 2: F("1/2")},
            },
        )
        self.result = evaluate(topo, horizon=3)

    def test_probability_mass_conserved(self) -> None:
        self.assertEqual(
            sum(self.result.first_unavailable_dist.values(), F(0))
            + self.result.no_unavailable_probability,
            F(1),
        )
        self.assertEqual(
            sum(self.result.brief_interruption_count_dist.values(), F(0)),
            F(1),
        )
        self.assertEqual(
            sum(self.result.terminal_failure_time_dist.values(), F(0))
            + self.result.no_terminal_failure_probability,
            F(1),
        )
        recovered = sum(
            self.result.first_outage_recovered_dist.values(), F(0)
        )
        unrecovered = sum(
            self.result.first_outage_unrecovered_dist.values(), F(0)
        )
        self.assertEqual(
            recovered + unrecovered + self.result.no_unavailable_probability,
            F(1),
        )

    def test_all_values_are_exact_fractions(self) -> None:
        for value in self.result.availability:
            self.assertIsInstance(value, Fraction)
        for series in self.result.sub_service_availability.values():
            self.assertTrue(all(isinstance(v, Fraction) for v in series))
        for table in (
            self.result.first_unavailable_dist,
            self.result.first_outage_recovered_dist,
            self.result.first_outage_unrecovered_dist,
            self.result.brief_interruption_count_dist,
            self.result.terminal_failure_time_dist,
        ):
            self.assertTrue(all(isinstance(v, Fraction) for v in table.values()))

    def test_availability_bounds_and_length(self) -> None:
        self.assertEqual(len(self.result.availability), 4)
        self.assertEqual(self.result.availability[0], F(1))
        for value in self.result.availability:
            self.assertGreaterEqual(value, 0)
            self.assertLessEqual(value, 1)

    def test_string_rational_inputs_accepted(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[
                SubServiceSpec("svc", "A", switch_failure_probability="1/3")
            ],
            failure_tables={"d": {0: "1/2", 1: "1/2"}},
        )
        result = evaluate(topo, horizon=1)
        self.assertEqual(result.availability, [F(1), F("1/2")])
        self.assertIsInstance(result.availability[1], Fraction)


class EdgeAndValidationTests(unittest.TestCase):
    def test_horizon_zero(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: F("1/2")}},
        )
        result = evaluate(topo, horizon=0)
        self.assertEqual(result.availability, [F(1)])
        self.assertEqual(result.first_unavailable_dist, {})
        self.assertEqual(result.brief_interruption_count_dist, {0: F(1)})
        self.assertEqual(result.no_unavailable_probability, F(1))
        self.assertEqual(result.no_terminal_failure_probability, F(1))

    def test_float_rejected(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: 0.5}},
        )
        with self.assertRaises(TypeError):
            evaluate(topo, horizon=1)

    def test_out_of_range_probability_rejected(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: F(2)}},
        )
        with self.assertRaises(ValueError):
            evaluate(topo, horizon=1)

    def test_unknown_component_reference_rejected(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[SubServiceSpec("svc", "A", [StandbySpec("Z", True)])],
            failure_tables={"d": {0: F("1/2")}},
        )
        with self.assertRaises(ValueError):
            evaluate(topo, horizon=1)

    def test_duplicate_component_id_rejected(self) -> None:
        topo = Topology(
            components=[
                ComponentSpec("A", "d", 0),
                ComponentSpec("A", "d", 0),
            ],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: F("1/2")}},
        )
        with self.assertRaises(ValueError):
            evaluate(topo, horizon=1)

    def test_primary_cannot_be_its_own_standby(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[
                SubServiceSpec("svc", "A", [StandbySpec("A", True)])
            ],
            failure_tables={"d": {0: F("1/2")}},
        )
        with self.assertRaises(ValueError):
            evaluate(topo, horizon=1)

    def test_missing_failure_table_rejected(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "unknown", 0)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: F("1/2")}},
        )
        with self.assertRaises(ValueError):
            evaluate(topo, horizon=1)

    def test_missing_age_key_raises_at_runtime(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: F("1/2")}},
        )
        with self.assertRaises(KeyError):
            evaluate(topo, horizon=2)

    def test_bad_horizon_rejected(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", 0)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: F("1/2")}},
        )
        with self.assertRaises(ValueError):
            evaluate(topo, horizon=-1)

    def test_negative_initial_age_rejected(self) -> None:
        topo = Topology(
            components=[ComponentSpec("A", "d", -1)],
            sub_services=[SubServiceSpec("svc", "A")],
            failure_tables={"d": {0: F("1/2")}},
        )
        with self.assertRaises(ValueError):
            evaluate(topo, horizon=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
