"""Scale/shape checks at the statement limits (n <= 10, small integer domains)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_verify import IntervalMarker, TemplateProblem, analyze  # noqa: E402


class ScaleTests(unittest.TestCase):
    def test_ten_dimensions_wide_domain_enumerates_all_sensitive_values(self):
        # One tautological-ish weighted bin over [0, 200) with domains 0..50
        # makes x9 completely free: all 51 values must get witnesses.
        n = 10
        p = TemplateProblem(
            n=n,
            bounds=tuple((0, 50) for _ in range(n)),
            markers=(
                IntervalMarker(
                    tuple(1 if i in (0, 1) else 0 for i in range(n)), 0, 200, label="loose"
                ),
            ),
            sensitive=9,
        )
        report = analyze(p)
        self.assertEqual(report.status, "ambiguous")
        self.assertEqual([v.value for v in report.sensitive_values], list(range(51)))
        for item in report.sensitive_values:
            self.assertEqual(len(item.witness), 10)
            self.assertEqual(item.witness[9], item.value)

    def test_twelve_markers_contradiction_with_exhaustive_subset_search(self):
        # Six duplicated low bins and six duplicated high bins all constrain
        # x0; the full set is contradictory and no subset can expose x0
        # uniquely (every singleton bin leaves two values; cross groups clash).
        markers = [IntervalMarker((1, 0, 0), 0, 2, label=f"low-{i}") for i in range(6)]
        markers += [IntervalMarker((1, 0, 0), 5, 7, label=f"high-{i}") for i in range(6)]
        p = TemplateProblem(
            n=3,
            bounds=((0, 9), (0, 9), (0, 9)),
            markers=tuple(markers),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "contradictory")
        self.assertEqual(report.exposing_subsets, [])
        self.assertIsNotNone(report.conflict)
        # The MUS must consist of one low and one high marker.
        self.assertEqual(len(report.conflict.indices), 2)
        self.assertLess(report.conflict.indices[0], 6)
        self.assertGreaterEqual(report.conflict.indices[1], 6)

    def test_twenty_markers_minimum_search_finds_core_pair(self):
        markers = [
            IntervalMarker((1, 1, 0, 0, 0), 4, 6, label="sum"),
            IntervalMarker((1, -1, 0, 0, 0), 1, 3, label="diff"),
        ]
        for i in range(18):
            dim = 2 + (i % 3)
            weights = [0] * 5
            weights[dim] = 1
            markers.append(IntervalMarker(tuple(weights), 0, 100, label=f"weak-{i}"))
        p = TemplateProblem(
            n=5,
            bounds=tuple((0, 9) for _ in range(5)),
            markers=tuple(markers),
            sensitive=0,
        )
        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual(report.sensitive_value_unique, 3)
        self.assertEqual(report.minimum_subset_cardinality, 2)
        self.assertEqual(report.minimum_exposing_subset.indices, (0, 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
