"""Core solver contract: subsequence output, budget, enumeration, errors."""

import itertools
import unittest

from vector_boundary import (
    NoLegalPublicationError,
    enumerate_candidates,
    publish_boundary,
)
from vector_boundary.geometry import abs_area2, is_simple_ring


class TestOutputContract(unittest.TestCase):
    ring = [
        (0, 0), (4, 0), (8, 0), (8, 6), (4, 6), (0, 6),
    ]  # rectangle with a collinear midpoint on the bottom edge

    def test_output_is_ordered_subsequence_within_budget(self):
        result = publish_boundary(self.ring, max_vertices=5)
        self.assertLessEqual(len(result.outer), 5)
        self.assertEqual(len(result.outer), len(result.outer_indices))
        # Indices are strictly increasing (canonical cyclic subsequence).
        idx = result.outer_indices
        self.assertEqual(list(idx), sorted(idx))
        self.assertEqual(len(set(idx)), len(idx))
        # Every output point is exactly the original vertex at that index,
        # in the original cyclic order.
        self.assertEqual(result.outer, tuple(self.ring[i] for i in idx))
        self.assertTrue(is_simple_ring(result.outer))

    def test_collinear_vertex_removed_at_zero_extra_area(self):
        # Budget 5 allows a 5-vertex ring.  The two collinear edge midpoints
        # are index 1 (bottom, (4,0)) and index 4 (top, (4,6)); dropping
        # either costs zero extra area, and the index tie-break chooses the
        # lexicographically smallest retained tuple, which drops index 4.
        result = publish_boundary(self.ring, max_vertices=5)
        self.assertEqual(result.outer_indices, (0, 1, 2, 3, 5))
        self.assertEqual(result.extra_area2, 0)
        self.assertEqual(abs_area2(result.outer), abs_area2(self.ring))

    def test_budget_at_least_vertex_count_keeps_full_ring(self):
        result = publish_boundary(self.ring, max_vertices=99)
        self.assertEqual(result.outer_indices, tuple(range(len(self.ring))))
        self.assertEqual(result.extra_area2, 0)
        self.assertEqual(result.outer, tuple(self.ring))

    def test_budget_three_is_minimum(self):
        # A triangle subsequence of this rectangle can contain the original
        # only if it is the full rectangle -- impossible with 3 vertices;
        # but budget 3 is accepted as a parameter and yields no legal answer.
        with self.assertRaises(NoLegalPublicationError):
            publish_boundary(self.ring, max_vertices=3)

    def test_budget_below_three_rejected(self):
        with self.assertRaises(ValueError):
            publish_boundary(self.ring, max_vertices=2)
        with self.assertRaises(ValueError):
            publish_boundary(self.ring, max_vertices=0)

    def test_malformed_ring_rejected(self):
        with self.assertRaises(ValueError):
            publish_boundary([(0, 0), (1, 0)], max_vertices=5)
        bowtie = [(0, 0), (2, 2), (0, 2), (2, 0)]
        with self.assertRaises(ValueError):
            publish_boundary(bowtie, max_vertices=4)

    def test_deterministic_unique_answer(self):
        r1 = publish_boundary(self.ring, max_vertices=5)
        r2 = publish_boundary(self.ring, max_vertices=5)
        self.assertEqual(r1.outer_indices, r2.outer_indices)
        self.assertEqual(r1.outer, r2.outer)


class TestEnumerationCompleteness(unittest.TestCase):
    ring = [(0, 0), (3, 0), (6, 0), (6, 4), (3, 4), (0, 4)]

    def test_candidate_count_is_all_subsequences_in_budget(self):
        budget = 4
        candidates = enumerate_candidates(self.ring, max_vertices=budget)
        expected = sum(
            len(list(itertools.combinations(range(len(self.ring)), k)))
            for k in range(3, budget + 1)
        )
        self.assertEqual(len(candidates), expected)
        # Every index tuple is a unique increasing combination.
        tuples = [c.indices for c in candidates]
        self.assertEqual(len(tuples), len(set(tuples)))

    def test_legal_candidates_sorted_by_area_then_index(self):
        result = publish_boundary(self.ring, max_vertices=4)
        keys = [(c.extra_area2, c.indices) for c in result.legal_candidates]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(
            result.legal_candidates[0].indices, result.outer_indices
        )

    def test_no_legal_raises_with_histogram(self):
        ring12 = [
            (0, 0), (12, 0), (12, 10), (11, 10), (11, 7), (8, 7),
            (8, 10), (4, 10), (4, 6), (1, 6), (1, 10), (0, 10),
        ]
        with self.assertRaises(NoLegalPublicationError) as ctx:
            publish_boundary(ring12, max_vertices=3)
        self.assertIn("confidential_not_contained", ctx.exception.rejected_counts)


if __name__ == "__main__":
    unittest.main()
