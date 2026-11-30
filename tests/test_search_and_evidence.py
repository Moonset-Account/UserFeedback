"""搜索上限、证据溯源与结果序列化测试。"""

import json
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

from mtu_attribution import (
    AttributionInput,
    Edge,
    InvalidInput,
    Observation,
    Path,
    ProbeRecord,
    SearchLimitExceeded,
    analyze,
)


class SearchLimitTest(unittest.TestCase):
    def test_node_cap_raises_when_exceeded(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        paths = [
            Path("p1", ["a"], [0]),
            Path("p2", ["b"], [0]),
            Path("p3", ["a", "b"], [0, 0]),
        ]
        records = [
            ProbeRecord(f"r{i}", Observation.DELIVERED, 1500, ["p1", "p2", "p3"])
            for i in range(8)
        ]
        with self.assertRaises(SearchLimitExceeded):
            analyze(AttributionInput(edges, paths, records), node_cap=1)

    def test_generous_cap_completes(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        paths = [Path("p1", ["a"], [0]), Path("p2", ["b"], [0])]
        records = [
            ProbeRecord(f"r{i}", Observation.DELIVERED, 1500, ["p1", "p2"])
            for i in range(4)
        ]
        result = analyze(AttributionInput(edges, paths, records), node_cap=10_000)
        self.assertTrue(result.consistent)
        self.assertEqual(result.feasible_scenarios, 16)
        self.assertGreater(result.search_nodes, 0)

    def test_invalid_node_cap(self) -> None:
        edges = [Edge("a", 1000, 2000)]
        path = Path("p1", ["a"], [0])
        inp = AttributionInput(
            edges, [path], [ProbeRecord("r", Observation.TIMEOUT, 100, ["p1"])]
        )
        with self.assertRaises(InvalidInput):
            analyze(inp, node_cap=0)
        with self.assertRaises(InvalidInput):
            analyze(inp, node_cap=True)  # type: ignore[arg-type]

    def test_analyze_rejects_wrong_type(self) -> None:
        with self.assertRaises(InvalidInput):
            analyze("not-an-input")  # type: ignore[arg-type]


class EvidenceProvenanceTest(unittest.TestCase):
    def test_lower_sources_point_back_to_records_and_sizes(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        path = Path("p", ["a", "b"], [10, -5])
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1500, ["p"]),
            ProbeRecord("d2", Observation.DELIVERED, 1600, ["p"]),
        ]
        result = analyze(AttributionInput(edges, [path], records))
        self.assertTrue(result.consistent)
        bound_a = next(b for b in result.edge_bounds if b.edge_id == "a")
        self.assertEqual(bound_a.mtu_min, 1610)
        source_ids = {s.record_id for s in bound_a.lower_sources}
        self.assertEqual(source_ids, {"d1", "d2"})
        # 最大下界来源的有效尺寸可直接核对。
        strongest = max(bound_a.lower_sources, key=lambda s: s.effective_size)
        self.assertEqual(strongest.effective_size, 1610)
        self.assertEqual(strongest.kind, "delivery")
        self.assertEqual(strongest.path_id, "p")

    def test_upper_sources_recorded_for_unique_fault(self) -> None:
        # b 的候选域下界被钉到 1828，使完整路径上的拒绝字面量在 b 段死亡，
        # 故障唯一落在 a；a 的上界随之被拒绝证据压到 1807。
        edges = [Edge("a", 1000, 2000), Edge("b", 1828, 2000)]
        p_low = Path("q-low", ["a"], [0])
        p_full = Path("q-full", ["a", "b"], [0, 20])
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1800, ["q-low"]),
            ProbeRecord("d2", Observation.DELIVERED, 1800, ["q-full"]),
            ProbeRecord("d3", Observation.DELIVERED, 1805, ["q-full"]),
            ProbeRecord("x1", Observation.REJECTED, 1808, ["q-full"]),
        ]
        result = analyze(AttributionInput(edges, [p_low, p_full], records))
        self.assertTrue(result.consistent)
        bound_a = next(b for b in result.edge_bounds if b.edge_id == "a")
        self.assertEqual(bound_a.mtu_max, 1807)
        upper = bound_a.upper_sources
        self.assertTrue(
            any(
                s.record_id == "x1"
                and s.kind == "rejection"
                and s.effective_size == 1808
                for s in upper
            )
        )


class SerializationTest(unittest.TestCase):
    def test_result_round_trips_through_json(self) -> None:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        path = Path("p", ["a", "b"], [0, 0])
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1500, ["p"]),
            ProbeRecord("x1", Observation.REJECTED, 1700, ["p"]),
            ProbeRecord("t1", Observation.TIMEOUT, 3000, ["p"]),
        ]
        result = analyze(AttributionInput(edges, [path], records))
        payload = json.loads(json.dumps(result.to_dict(), ensure_ascii=False))
        self.assertTrue(payload["consistent"])
        self.assertEqual(len(payload["edge_bounds"]), 2)
        self.assertEqual(payload["faults"][0]["record_id"], "x1")
        self.assertEqual(payload["contradictions"], [])
        self.assertIsInstance(payload["feasible_scenarios"], int)
        self.assertIsInstance(payload["search_nodes"], int)

    def test_fault_dict_shape(self) -> None:
        edges = [Edge("a", 1000, 2000)]
        path = Path("p", ["a"], [0])
        records = [ProbeRecord("x1", Observation.REJECTED, 1500, ["p"])]
        result = analyze(AttributionInput(edges, [path], records))
        fault = result.faults[0].to_dict()
        self.assertEqual(
            fault,
            {
                "record_id": "x1",
                "candidate_path_ids": ["p"],
                "possible_fault_edges": ["a"],
                "unique_edge_id": "a",
            },
        )


if __name__ == "__main__":
    unittest.main()
