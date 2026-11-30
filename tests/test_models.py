"""输入模型与领域校验测试。"""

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
)


class EdgeModelTest(unittest.TestCase):
    def test_valid_edge(self) -> None:
        edge = Edge("a", 1000, 1500)
        self.assertEqual(edge.edge_id, "a")
        self.assertEqual((edge.mtu_min, edge.mtu_max), (1000, 1500))

    def test_rejects_empty_id(self) -> None:
        with self.assertRaises(InvalidInput):
            Edge("", 1000, 1500)

    def test_rejects_non_positive_mtu(self) -> None:
        with self.assertRaises(InvalidInput):
            Edge("a", 0, 1500)
        with self.assertRaises(InvalidInput):
            Edge("a", 1000, -1)

    def test_rejects_inverted_interval(self) -> None:
        with self.assertRaises(InvalidInput):
            Edge("a", 2000, 1000)

    def test_rejects_bool_as_int(self) -> None:
        with self.assertRaises(InvalidInput):
            Edge("a", True, 1500)  # type: ignore[arg-type]

    def test_frozen(self) -> None:
        edge = Edge("a", 1000, 1500)
        with self.assertRaises(Exception):
            edge.mtu_min = 1200  # type: ignore[misc]


class PathModelTest(unittest.TestCase):
    def test_effective_sizes_accumulate(self) -> None:
        path = Path("p", ["a", "b", "c"], [20, -8, 20])
        self.assertEqual(path.effective_sizes(1500), (1520, 1512, 1532))

    def test_rejects_empty_path(self) -> None:
        with self.assertRaises(InvalidInput):
            Path("p", [], [])

    def test_rejects_length_mismatch(self) -> None:
        with self.assertRaises(InvalidInput):
            Path("p", ["a", "b"], [10])

    def test_rejects_blank_edge(self) -> None:
        with self.assertRaises(InvalidInput):
            Path("p", ["a", ""], [10, 20])


class RecordModelTest(unittest.TestCase):
    def test_accepts_string_observation(self) -> None:
        record = ProbeRecord("r", "delivered", 1500, ["p"])
        self.assertIs(record.observation, Observation.DELIVERED)

    def test_rejects_unknown_observation(self) -> None:
        with self.assertRaises(InvalidInput):
            ProbeRecord("r", "lost", 1500, ["p"])

    def test_rejects_non_positive_size(self) -> None:
        with self.assertRaises(InvalidInput):
            ProbeRecord("r", Observation.TIMEOUT, 0, ["p"])

    def test_rejects_empty_candidates(self) -> None:
        with self.assertRaises(InvalidInput):
            ProbeRecord("r", Observation.TIMEOUT, 1500, [])

    def test_rejects_duplicate_candidates(self) -> None:
        with self.assertRaises(InvalidInput):
            ProbeRecord("r", Observation.TIMEOUT, 1500, ["p", "p"])


class InputModelTest(unittest.TestCase):
    def _base(self) -> tuple[list[Edge], list[Path], list[ProbeRecord]]:
        edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        paths = [Path("p", ["a", "b"], [10, 10])]
        records = [ProbeRecord("r", Observation.TIMEOUT, 1200, ["p"])]
        return edges, paths, records

    def test_valid_input(self) -> None:
        edges, paths, records = self._base()
        inp = AttributionInput(edges, paths, records)
        self.assertEqual(set(inp.edge_map.keys()), {"a", "b"})
        self.assertIn("p", inp.path_map)

    def test_duplicate_edge_id(self) -> None:
        edges, paths, records = self._base()
        edges.append(Edge("a", 100, 200))
        with self.assertRaises(InvalidInput):
            AttributionInput(edges, paths, records)

    def test_path_references_unknown_edge(self) -> None:
        edges, _, records = self._base()
        bad_path = Path("q", ["a", "x"], [1, 1])
        with self.assertRaises(InvalidInput):
            AttributionInput(edges, [bad_path], records)

    def test_record_references_unknown_path(self) -> None:
        edges, paths, _ = self._base()
        record = ProbeRecord("r2", Observation.TIMEOUT, 1200, ["nope"])
        with self.assertRaises(InvalidInput):
            AttributionInput(edges, paths, [record])

    def test_duplicate_record_id(self) -> None:
        edges, paths, records = self._base()
        records.append(ProbeRecord("r", Observation.TIMEOUT, 1200, ["p"]))
        with self.assertRaises(InvalidInput):
            AttributionInput(edges, paths, records)

    def test_empty_collections_rejected(self) -> None:
        edges, paths, records = self._base()
        with self.assertRaises(InvalidInput):
            AttributionInput([], paths, records)
        with self.assertRaises(InvalidInput):
            AttributionInput(edges, [], records)
        with self.assertRaises(InvalidInput):
            AttributionInput(edges, paths, [])


if __name__ == "__main__":
    unittest.main()
