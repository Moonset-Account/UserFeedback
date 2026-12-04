"""Interleaved / boundary coverage: the 16-vertex bound sample and invariant
sweeps over budgets and synthetic ring families."""

import unittest

from vector_boundary import NoLegalPublicationError, publish_boundary
from vector_boundary.connectivity import point_public
from vector_boundary.geometry import (
    is_simple_ring,
    polygon_contains_polygon,
)
from vector_boundary.samples import (
    headline_two_notch_sample,
    sixteen_vertex_sample,
    symmetric_tie_sample,
)


class TestSixteenVertexSample(unittest.TestCase):
    def test_16_vertex_exhaustive_run_golden(self):
        sample = sixteen_vertex_sample()
        self.assertEqual(len(sample.outer), 16)
        self.assertTrue(is_simple_ring(sample.outer))
        result = publish_boundary(
            sample.outer,
            holes=sample.holes,
            passages=sample.passages,
            observations=sample.observations,
            max_vertices=sample.max_vertices,
        )
        # Golden optimum captured from the exact exhaustive search.
        self.assertEqual(
            result.outer_indices,
            (0, 1, 2, 3, 7, 8, 10, 11, 12, 13, 14, 15),
        )
        self.assertEqual(result.extra_area2, 12)
        self.assertEqual(result.candidates_evaluated, 64702)
        self.assertLessEqual(len(result.outer), sample.max_vertices)

        # All hard properties hold for the published answer.
        self.assertTrue(
            polygon_contains_polygon(result.outer, result.original_outer)
        )
        for h in result.holes:
            self.assertTrue(polygon_contains_polygon(result.outer, h))
        for o in result.observations:
            self.assertTrue(point_public(o, result.outer, result.holes))
        self.assertTrue(all(r.ok and r.connected for r in result.passage_reports))
        self.assertTrue(is_simple_ring(result.outer))

        # The reported legal list is ordered by the exact objective key and
        # its first entry is the chosen version.
        self.assertEqual(result.legal_candidates[0].indices, result.outer_indices)
        keys = [(c.extra_area2, c.indices) for c in result.legal_candidates]
        self.assertEqual(keys, sorted(keys))


class TestInvariantSweep(unittest.TestCase):
    def _assert_result_invariants(self, sample, budget):
        result = publish_boundary(
            sample.outer,
            holes=sample.holes,
            passages=sample.passages,
            observations=sample.observations,
            max_vertices=budget,
        )
        idx = result.outer_indices
        self.assertLessEqual(len(idx), budget)
        self.assertEqual(result.outer, tuple(sample.outer[i] for i in idx))
        self.assertEqual(list(idx), sorted(idx))
        self.assertTrue(is_simple_ring(result.outer))
        self.assertTrue(polygon_contains_polygon(result.outer, result.original_outer))
        for h in result.holes:
            self.assertTrue(polygon_contains_polygon(result.outer, h))
        for o in result.observations:
            self.assertTrue(point_public(o, result.outer, result.holes))
        for r in result.passage_reports:
            self.assertTrue(r.ok and r.connected, r.reason)
        best = min((c.extra_area2, c.indices) for c in result.legal_candidates)
        self.assertEqual((result.extra_area2, result.outer_indices), best)
        return result

    def test_headline_across_feasible_budgets(self):
        sample = headline_two_notch_sample()
        for budget in (11, 12):
            self._assert_result_invariants(sample, budget)
        # Budget 10 is the tight unique-legal case.
        r10 = self._assert_result_invariants(sample, 10)
        self.assertEqual(len(r10.legal_candidates), 1)
        # Budget 9 is infeasible under the passage constraint.
        with self.assertRaises(NoLegalPublicationError):
            publish_boundary(
                sample.outer,
                holes=sample.holes,
                passages=sample.passages,
                observations=sample.observations,
                max_vertices=9,
            )

    def test_symmetric_sample_across_budgets(self):
        sample = symmetric_tie_sample()
        for budget in (8, 9, 10, 12):
            self._assert_result_invariants(sample, budget)

    def test_plain_rectangle_budget_sweep(self):
        # 8-vertex ring: rectangle with two collinear midpoints per side.
        ring = [
            (0, 0), (5, 0), (10, 0), (10, 5), (10, 10),
            (5, 10), (0, 10), (0, 5),
        ]
        for budget in (3, 4, 5, 8):
            if budget == 3:
                # No triangle can contain the full rectangle.
                with self.assertRaises(NoLegalPublicationError):
                    publish_boundary(ring, max_vertices=budget)
                continue
            r = self._assert_result_invariants(
                type("S", (), {
                    "outer": ring, "holes": (), "passages": (),
                    "observations": (), "max_vertices": budget,
                })(),
                budget,
            )
            # With enough budget the zero-area collinear simplification wins.
            if budget >= 5:
                self.assertEqual(r.extra_area2, 0)


if __name__ == "__main__":
    unittest.main()
