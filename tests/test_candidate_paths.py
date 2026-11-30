"""候选路径（路径不确定）与共享链路参数的测试。"""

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
)


def bounds_map(result) -> dict[str, tuple[int, int]]:
    return {b.edge_id: (b.mtu_min, b.mtu_max) for b in result.edge_bounds}


class CandidatePathTest(unittest.TestCase):
    def setUp(self) -> None:
        # 两条候选路径共享边 a，各自再有专属边 b / c。
        self.edges = [
            Edge("a", 1000, 2000),
            Edge("b", 1000, 2000),
            Edge("c", 1000, 2000),
        ]
        self.paths = [
            Path("p-ab", ["a", "b"], [0, 0]),
            Path("p-ac", ["a", "c"], [0, 0]),
        ]

    def test_delivery_with_ambiguous_path_constrains_only_shared_edge(self) -> None:
        record = ProbeRecord("d1", Observation.DELIVERED, 1500, ["p-ab", "p-ac"])
        result = analyze(AttributionInput(self.edges, self.paths, [record]))
        self.assertTrue(result.consistent)
        # 无论走哪条，a 都必须 >= 1500；b、c 各自只在一个分支中被要求，
        # 在另一分支中可保持候选域，因此整体上下界不被收窄。
        self.assertEqual(bounds_map(result)["a"], (1500, 2000))
        self.assertEqual(bounds_map(result)["b"], (1000, 2000))
        self.assertEqual(bounds_map(result)["c"], (1000, 2000))
        self.assertEqual(result.feasible_scenarios, 2)

    def test_shared_link_couples_two_ambiguous_records(self) -> None:
        # 两条送达记录各自路径未知，但共享的 a 必须同时满足两者。
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1500, ["p-ab", "p-ac"]),
            ProbeRecord("d2", Observation.DELIVERED, 1700, ["p-ab", "p-ac"]),
        ]
        result = analyze(AttributionInput(self.edges, self.paths, records))
        self.assertTrue(result.consistent)
        self.assertEqual(bounds_map(result)["a"], (1700, 2000))
        # b、c 的下界只在「两条记录都选含该边的路径」这种场景里达到 1700，
        # 但存在选另一条路径的场景，所以跨场景最小值仍是候选下界。
        self.assertEqual(bounds_map(result)["b"], (1000, 2000))
        self.assertEqual(bounds_map(result)["c"], (1000, 2000))
        self.assertEqual(result.feasible_scenarios, 4)

    def test_one_candidate_path_blocked_forces_the_other(self) -> None:
        # 把 b 的候选上界压到 1400，使 1500 送达无法走 p-ab，只能走 p-ac。
        edges = [
            Edge("a", 1000, 2000),
            Edge("b", 1000, 1400),
            Edge("c", 1000, 2000),
        ]
        record = ProbeRecord("d1", Observation.DELIVERED, 1500, ["p-ab", "p-ac"])
        result = analyze(AttributionInput(edges, self.paths, [record]))
        self.assertTrue(result.consistent)
        self.assertEqual(result.feasible_scenarios, 1)
        # 唯一可行路径是 p-ac，因此 c 被收窄，b 完全不参与。
        self.assertEqual(bounds_map(result)["c"], (1500, 2000))
        self.assertEqual(bounds_map(result)["b"], (1000, 1400))

    def test_all_candidate_paths_blocked_is_contradiction(self) -> None:
        # b、c 都无法承载 1500，两条候选路径全部失败。
        edges = [
            Edge("a", 1000, 2000),
            Edge("b", 1000, 1400),
            Edge("c", 1000, 1450),
        ]
        record = ProbeRecord("d1", Observation.DELIVERED, 1500, ["p-ab", "p-ac"])
        result = analyze(AttributionInput(edges, self.paths, [record]))
        self.assertFalse(result.consistent)
        self.assertEqual(result.feasible_scenarios, 0)
        codes = {c.code for c in result.contradictions}
        self.assertEqual(codes, {"bound_conflict"})
        failing_edges = {c.edge_id for c in result.contradictions}
        self.assertEqual(failing_edges, {"b", "c"})

    def test_rejection_with_candidate_paths_unions_possible_faults(self) -> None:
        record = ProbeRecord("x1", Observation.REJECTED, 1500, ["p-ab", "p-ac"])
        result = analyze(AttributionInput(self.edges, self.paths, [record]))
        self.assertTrue(result.consistent)
        fault = result.faults[0]
        self.assertEqual(set(fault.possible_fault_edges), {"a", "b", "c"})
        self.assertIsNone(fault.unique_edge_id)
        # 每条路径两个违约字面量，共 4 个可行场景。
        self.assertEqual(result.feasible_scenarios, 4)

    def test_shared_assignment_must_satisfy_all_records_jointly(self) -> None:
        # 第一条送达迫使 a >= 1800；第二条拒绝 1900 在两条候选路径上
        # 都只能由专属边 b 或 c 承担（a 已 >= 1800 但仍可 < 1900）。
        # 这里验证 a 同时出现在两条记录的约束里，区间被联合收窄。
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1800, ["p-ab", "p-ac"]),
            ProbeRecord("x1", Observation.REJECTED, 1850, ["p-ab", "p-ac"]),
        ]
        result = analyze(AttributionInput(self.edges, self.paths, records))
        self.assertTrue(result.consistent)
        lo, hi = bounds_map(result)["a"]
        self.assertEqual(lo, 1800)
        # a 可以在某个场景里承担拒绝（<=1849），也可以在别的场景保持大 MTU。
        self.assertEqual(hi, 2000)
        possible = set()
        for fault in result.faults:
            possible.update(fault.possible_fault_edges)
        self.assertEqual(possible, {"a", "b", "c"})


class SingleKnownPathTest(unittest.TestCase):
    def test_known_edges_still_share_one_assignment(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        path = Path("p", ["a", "b"], [0, 0])
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1600, ["p"]),
            ProbeRecord("d2", Observation.DELIVERED, 1700, ["p"]),
        ]
        result = analyze(AttributionInput(edges, [path], records))
        self.assertTrue(result.consistent)
        self.assertEqual(
            bounds_map(result), {"a": (1700, 2000), "b": (1700, 2000)}
        )


if __name__ == "__main__":
    unittest.main()
