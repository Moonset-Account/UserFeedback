"""正常场景：送达/拒绝/超时的基本归约与逐段封装语义。"""

import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

from mtu_attribution import (
    AttributionInput,
    Edge,
    Observation,
    Path,
    ProbeRecord,
    analyze,
    effective_wire_sizes,
)


def bounds_map(result) -> dict[str, tuple[int, int]]:
    return {b.edge_id: (b.mtu_min, b.mtu_max) for b in result.edge_bounds}


class DeliveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.edges = [
            Edge("a", 1000, 2000),
            Edge("b", 1000, 2000),
            Edge("c", 1000, 2000),
        ]
        self.path = Path("p", ["a", "b", "c"], [20, 20, 20])

    def test_delivery_sets_per_hop_lower_bounds(self) -> None:
        record = ProbeRecord("r1", Observation.DELIVERED, 1500, ["p"])
        result = analyze(AttributionInput(self.edges, [self.path], [record]))
        self.assertTrue(result.consistent)
        self.assertEqual(
            bounds_map(result),
            {"a": (1520, 2000), "b": (1540, 2000), "c": (1560, 2000)},
        )
        constrained = {b.edge_id: b.constrained for b in result.edge_bounds}
        self.assertTrue(all(constrained.values()))

    def test_multiple_deliveries_meet_at_max_lower_bound(self) -> None:
        records = [
            ProbeRecord("r1", Observation.DELIVERED, 1500, ["p"]),
            ProbeRecord("r2", Observation.DELIVERED, 1400, ["p"]),
            ProbeRecord("r3", Observation.DELIVERED, 1600, ["p"]),
        ]
        result = analyze(AttributionInput(self.edges, [self.path], records))
        self.assertTrue(result.consistent)
        # 有效尺寸分别 +20/+40/+60，取最大需求。
        self.assertEqual(
            bounds_map(result),
            {"a": (1620, 2000), "b": (1640, 2000), "c": (1660, 2000)},
        )

    def test_delivery_at_exact_domain_upper_bound_is_feasible(self) -> None:
        # 逐段 +20：原始 1440 -> 1460 -> 1480 -> 1500，
        # 最后一段有效尺寸恰好等于 c 的候选上界 1500。
        edges = [
            Edge("a", 1000, 2000),
            Edge("b", 1000, 2000),
            Edge("c", 1000, 1500),
        ]
        record = ProbeRecord("r1", Observation.DELIVERED, 1440, ["p"])
        result = analyze(AttributionInput(edges, [self.path], [record]))
        self.assertTrue(result.consistent)
        self.assertEqual(bounds_map(result)["c"], (1500, 1500))


class TimeoutTest(unittest.TestCase):
    def test_timeout_leaves_everything_unknown(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        path = Path("p", ["a", "b"], [20, 20])
        records = [
            ProbeRecord("t1", Observation.TIMEOUT, 9000, ["p"]),
            ProbeRecord("t2", Observation.TIMEOUT, 10, ["p"]),
        ]
        result = analyze(AttributionInput(edges, [path], records))
        self.assertTrue(result.consistent)
        self.assertEqual(
            bounds_map(result), {"a": (1000, 2000), "b": (1000, 2000)}
        )
        self.assertEqual(result.faults, ())
        # 超时不产生分支，只有一个可行场景。
        self.assertEqual(result.feasible_scenarios, 1)

    def test_timeout_interleaved_between_constraints(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        path = Path("p", ["a", "b"], [0, 0])
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1400, ["p"]),
            ProbeRecord("t1", Observation.TIMEOUT, 5000, ["p"]),
            ProbeRecord("x1", Observation.REJECTED, 1800, ["p"]),
            ProbeRecord("t2", Observation.TIMEOUT, 5000, ["p"]),
        ]
        result = analyze(AttributionInput(edges, [path], records))
        self.assertTrue(result.consistent)
        self.assertEqual(bounds_map(result)["a"], (1400, 2000))
        fault = result.faults[0]
        self.assertEqual(set(fault.possible_fault_edges), {"a", "b"})
        self.assertIsNone(fault.unique_edge_id)


class NegativeOverheadTest(unittest.TestCase):
    def test_decapsulation_shrinks_wire_size(self) -> None:
        path = Path("p", ["a", "b"], [100, -120])
        self.assertEqual(effective_wire_sizes(path, 1000), (1100, 980))
        # a 必须容纳封装后的 1100；b 经解封装只剩 980。
        edges = [Edge("a", 900, 1200), Edge("b", 900, 1000)]
        record = ProbeRecord("r1", Observation.DELIVERED, 1000, ["p"])
        result = analyze(AttributionInput(edges, [path], [record]))
        self.assertTrue(result.consistent)
        self.assertEqual(
            bounds_map(result), {"a": (1100, 1200), "b": (980, 1000)}
        )

    def test_rejection_after_decapsulation_uses_smaller_size(self) -> None:
        # a 段有效尺寸 1100、b 段经解封装回到 980。把 b 的候选域下界抬到 980，
        # 使其不可能违约（拒绝需要 MTU <= 979），故障只能由 a 承担。
        path = Path("p", ["a", "b"], [100, -120])
        edges = [Edge("a", 900, 1200), Edge("b", 980, 1000)]
        record = ProbeRecord("r1", Observation.REJECTED, 1000, ["p"])
        result = analyze(AttributionInput(edges, [path], [record]))
        self.assertTrue(result.consistent)
        fault = result.faults[0]
        self.assertEqual(fault.possible_fault_edges, ("a",))
        self.assertEqual(fault.unique_edge_id, "a")
        # 唯一故障段被钉死：a 的 MTU <= 1099；b 完全不受约束。
        self.assertEqual(bounds_map(result), {"a": (900, 1099), "b": (980, 1000)})

    def test_zero_net_overhead_still_constraints_each_hop(self) -> None:
        path = Path("p", ["a", "b"], [50, -50])
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        record = ProbeRecord("r1", Observation.DELIVERED, 1500, ["p"])
        result = analyze(AttributionInput(edges, [path], [record]))
        self.assertTrue(result.consistent)
        self.assertEqual(
            bounds_map(result), {"a": (1550, 2000), "b": (1500, 2000)}
        )


class RejectionSemanticsTest(unittest.TestCase):
    def test_rejection_is_disjunctive_and_does_not_pin_others(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        path = Path("p", ["a", "b"], [0, 0])
        record = ProbeRecord("r1", Observation.REJECTED, 1600, ["p"])
        result = analyze(AttributionInput(edges, [path], [record]))
        self.assertTrue(result.consistent)
        # 两条边都可能是故障段，任何一条都可保持大 MTU。
        self.assertEqual(
            bounds_map(result), {"a": (1000, 2000), "b": (1000, 2000)}
        )
        fault = result.faults[0]
        self.assertEqual(set(fault.possible_fault_edges), {"a", "b"})
        self.assertIsNone(fault.unique_edge_id)
        self.assertEqual(result.feasible_scenarios, 2)

    def test_unique_attribution_when_other_hop_forced_large(self) -> None:
        # 非对称构造：完整路径 a->b 在 b 段有 +20 封装开销；另有只含 a 的
        # 路径用于独立约束 a。b 的候选域下界被其他证据钉到 1828，使其无法
        # 对有效尺寸 1828 的探测违约，故障段唯一落到 a。
        edges = [Edge("a", 1000, 2000), Edge("b", 1828, 2000)]
        p_low = Path("q-low", ["a"], [0])
        p_full = Path("q-full", ["a", "b"], [0, 20])
        records = [
            # 送达 1800（两条路径各一次）：a >= 1800，完整路径还要求 b >= 1820。
            ProbeRecord("d1", Observation.DELIVERED, 1800, ["q-low"]),
            ProbeRecord("d2", Observation.DELIVERED, 1800, ["q-full"]),
            # 送达 1805：a >= 1805，b >= 1825。
            ProbeRecord("d3", Observation.DELIVERED, 1805, ["q-full"]),
            # 拒绝 1808（只能走完整路径）：
            #   a 段有效 1808，字面量 MTU <= 1807，与 a 下界 1805 相容；
            #   b 段有效 1828，字面量 MTU <= 1827，但 b 候选下界为 1828，死亡。
            ProbeRecord("x1", Observation.REJECTED, 1808, ["q-full"]),
        ]
        result = analyze(AttributionInput(edges, [p_low, p_full], records))
        self.assertTrue(result.consistent)
        fault = result.faults[0]
        self.assertEqual(fault.possible_fault_edges, ("a",))
        self.assertEqual(fault.unique_edge_id, "a")
        # a 被夹在 [1805, 1807]；b 保持其被钉死的候选下界 1828。
        self.assertEqual(bounds_map(result)["a"], (1805, 1807))
        self.assertEqual(bounds_map(result)["b"], (1828, 2000))

    def test_boundary_equality_is_delivery_not_rejection(self) -> None:
        # MTU == 有效尺寸 属于可承载；拒绝要求严格小于。
        edges = [Edge("a", 1500, 1500)]
        path = Path("p", ["a"], [0])
        ok = analyze(
            AttributionInput(
                edges, [path], [ProbeRecord("d", Observation.DELIVERED, 1500, ["p"])]
            )
        )
        self.assertTrue(ok.consistent)
        rejected = analyze(
            AttributionInput(
                edges,
                [path],
                [ProbeRecord("x", Observation.REJECTED, 1500, ["p"])],
            )
        )
        # 唯一候选字面量 MTU <= 1499 与候选域 [1500,1500] 冲突：
        # 既有逐边数值矛盾 bound_conflict，也有析取式全灭摘要。
        self.assertFalse(rejected.consistent)
        codes = {c.code for c in rejected.contradictions}
        self.assertIn("bound_conflict", codes)
        bound = next(c for c in rejected.contradictions if c.code == "bound_conflict")
        self.assertEqual(bound.edge_id, "a")
        self.assertEqual(bound.lower_bound, 1500)
        self.assertEqual(bound.upper_bound, 1499)


if __name__ == "__main__":
    unittest.main()
