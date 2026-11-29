"""Tests for the independent verifier and the result serialisation."""

from __future__ import annotations

import dataclasses
import unittest

from proof_trimmer import TrimResult, Witness, trim, verify_result
from proof_trimmer.model import TrimmingError

from support import build_graph, make_package, make_version


def _graph():
    return build_graph(
        [
            make_package("base", 5, institution="hq"),
            make_package("a", 1, institution="a", covers=["c"], prereqs=["base"]),
            make_package("b", 1, institution="b", covers=["c"], prereqs=["base"]),
        ],
        [make_version("v", ["c"], {"c": 2})],
    )


class VerifierTests(unittest.TestCase):
    def test_valid_result_passes(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        verify_result(graph, "v", result)  # must not raise

    def test_detects_missing_prerequisite(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        broken = dataclasses.replace(
            result,
            selection=tuple(p for p in result.selection if p != "base"),
        )
        with self.assertRaisesRegex(TrimmingError, "missing prerequisite"):
            verify_result(graph, "v", broken)

    def test_detects_wrong_total_size(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        broken = dataclasses.replace(result, total_size=result.total_size + 1)
        with self.assertRaisesRegex(TrimmingError, "total size"):
            verify_result(graph, "v", broken)

    def test_detects_insufficient_independence(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        broken = dataclasses.replace(
            result,
            selection=("a", "base"),
            total_size=graph.packages["a"].size + graph.packages["base"].size,
            witnesses={"c": (result.witnesses["c"][0],)},
        )
        with self.assertRaisesRegex(TrimmingError, "independent group"):
            verify_result(graph, "v", broken)

    def test_detects_duplicate_witness_group(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        # Replace the two witnesses with two entries pointing at the same package.
        first = result.witnesses["c"][0]
        broken = dataclasses.replace(
            result,
            witnesses={"c": (first, first)},
        )
        with self.assertRaisesRegex(TrimmingError, "two witnesses from group"):
            verify_result(graph, "v", broken)

    def test_detects_unknown_version(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        with self.assertRaisesRegex(TrimmingError, "does not describe"):
            verify_result(graph, "other", result)

    def test_detects_unselected_witness(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        ghost = Witness(package="ghost", institution="a", group="solo:a")
        broken = dataclasses.replace(
            result, witnesses={"c": (result.witnesses["c"][0], ghost)}
        )
        with self.assertRaisesRegex(TrimmingError, "not selected"):
            verify_result(graph, "v", broken)


class SerialisationTests(unittest.TestCase):
    def test_feasible_payload_shape(self):
        graph = _graph()
        payload = trim(graph, "v", "public").as_dict()
        self.assertTrue(payload["feasible"])
        self.assertEqual(payload["version"], "v")
        self.assertEqual(payload["ceiling"], "public")
        self.assertIn("selection", payload)
        self.assertIn("witnesses", payload)
        self.assertEqual(payload["gaps"], [])
        self.assertEqual(
            payload["total_size"],
            sum(graph.packages[p].size for p in payload["selection"]),
        )

    def test_payload_is_stable_across_runs(self):
        graph = _graph()
        a = trim(graph, "v", "public").as_dict()
        b = trim(graph, "v", "public").as_dict()
        self.assertEqual(a, b)

    def test_selection_is_sorted(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        self.assertEqual(list(result.selection), sorted(result.selection))

    def test_manifest_and_components_cover_selection(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        self.assertEqual(set(result.manifest), set(result.selection))
        expected_components = sorted(
            {
                component
                for pid in result.selection
                for component in graph.packages[pid].components
            }
        )
        self.assertEqual(list(result.attested_components), expected_components)
        payload = result.as_dict()
        self.assertEqual(payload["attested_components"], expected_components)
        self.assertEqual(set(payload["manifest"]), set(result.selection))

    def test_manifest_records_prereq_links(self):
        graph = _graph()
        result = trim(graph, "v", "public")
        self.assertEqual(list(result.manifest["a"]["prereqs"]), ["base"])
        self.assertEqual(result.manifest["base"]["prereqs"], [])

    def test_deterministic_selection_for_tie_heavy_graph(self):
        # Many equal-size alternatives: the deterministic search must always
        # return the same minimum-size selection.
        graph = build_graph(
            [
                make_package(f"p{i}", 10, institution=f"i{i}", covers=["c"])
                for i in range(12)
            ],
            [make_version("v", ["c"])],
        )
        first = trim(graph, "v", "public")
        for _ in range(5):
            again = trim(graph, "v", "public")
            self.assertEqual(again.selection, first.selection)
            self.assertEqual(again.total_size, 10)


if __name__ == "__main__":
    unittest.main()
