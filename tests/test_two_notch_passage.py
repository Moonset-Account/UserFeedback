"""Headline verification: the <=16-vertex two-notch passage sample.

Covers the task's explicit acceptance checks on a local synthetic sample
whose outer ring has 12 vertices (<= 16):

* containment  -- the whole confidential ring stays inside the published fence;
* holes        -- the inner hole is retained and its observation point is public;
* connectivity -- both ends of the mandatory U-shaped public passage stay
                  connected through the chosen vector ring;
* interaction  -- full straightening of either notch (and of both together)
                  is evaluated by the exhaustive search and rejected by the
                  global passage constraint; the unique legal version is the
                  forced partial-trim answer;
* budget boundaries -- the answer changes at budgets 12/11/10 and no legal
                  version exists at budget 9.
"""

import unittest
from fractions import Fraction

from vector_boundary import (
    NoLegalPublicationError,
    Passage,
    enumerate_candidates,
    publish_boundary,
)
from vector_boundary.connectivity import point_in_solid, point_public
from vector_boundary.geometry import (
    COLLINEAR_OVERLAP,
    PROPER_CROSS,
    point_in_ring,
    polygon_contains_polygon,
    segment_intersection_kind,
)
from vector_boundary.samples import headline_two_notch_sample


def independent_passage_connected(passage, outer, holes):
    """Test-side oracle: union-find over passage segments using raw predicates."""
    pts = passage.points
    parent = list(range(len(pts)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        cut = False
        for ring in (outer, *holes):
            for j in range(len(ring)):
                c, d = ring[j], ring[(j + 1) % len(ring)]
                kind = segment_intersection_kind(a, b, c, d)
                if kind in (PROPER_CROSS, COLLINEAR_OVERLAP):
                    cut = True
        mid = (
            Fraction(a[0] + b[0], 2),
            Fraction(a[1] + b[1], 2),
        )
        mid_solid = point_in_ring(mid, outer) == "inside" and not any(
            point_in_ring(mid, h) == "inside" for h in holes
        )
        if not cut and not mid_solid:
            union(i, i + 1)
    return find(0) == find(len(pts) - 1)


class HeadlineTwoNotchSample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = headline_two_notch_sample()
        cls.result = publish_boundary(
            cls.sample.outer,
            holes=cls.sample.holes,
            passages=cls.sample.passages,
            observations=cls.sample.observations,
            max_vertices=cls.sample.max_vertices,
        )
        cls.all_candidates = enumerate_candidates(
            cls.sample.outer,
            holes=cls.sample.holes,
            passages=cls.sample.passages,
            observations=cls.sample.observations,
            max_vertices=cls.sample.max_vertices,
        )

    def test_sample_uses_at_most_16_vertices(self):
        self.assertLessEqual(len(self.sample.outer), 16)
        self.assertEqual(len(self.sample.outer), 12)

    def test_exhaustive_count_matches_subsequence_total(self):
        # sum_{k=3}^{10} C(12, k) = 4004
        self.assertEqual(self.result.candidates_evaluated, 4004)
        self.assertEqual(len(self.all_candidates), 4004)

    def test_unique_legal_version_and_golden_indices(self):
        self.assertEqual(len(self.result.legal_candidates), 1)
        self.assertEqual(
            self.result.outer_indices,
            (0, 1, 2, 3, 5, 6, 7, 9, 10, 11),
        )
        self.assertEqual(len(self.result.outer), 10)
        self.assertLessEqual(len(self.result.outer), 10)
        # Extra covered area = 21/2 square units (doubled area 21).
        self.assertEqual(self.result.extra_area2, 21)
        self.assertEqual(self.result.extra_area, Fraction(21, 2))

    def test_output_is_subsequence_in_original_order(self):
        idx = self.result.outer_indices
        self.assertEqual(self.result.outer, tuple(self.sample.outer[i] for i in idx))
        self.assertEqual(list(idx), sorted(idx))

    def test_containment_of_confidential_ring(self):
        # The whole original closed ring must lie in the published fence.
        self.assertTrue(
            polygon_contains_polygon(self.result.outer, self.result.original_outer)
        )
        # Every original vertex is in/on the result.
        for v in self.sample.outer:
            self.assertIn(
                point_in_ring(v, self.result.outer), ("inside", "boundary")
            )
        # The two trimmed-away notch corners are now inside the fence.
        self.assertEqual(point_in_ring((11, 7), self.result.outer), "inside")
        self.assertEqual(point_in_ring((4, 6), self.result.outer), "inside")

    def test_holes_retained_and_observation_public(self):
        self.assertEqual(self.result.holes, self.sample.holes)
        hole = self.sample.holes[0]
        self.assertTrue(polygon_contains_polygon(self.result.outer, hole))
        obs = self.sample.observations[0]
        self.assertEqual(point_in_ring(obs, hole), "inside")
        self.assertTrue(point_public(obs, self.result.outer, self.result.holes))
        self.assertFalse(point_in_solid(obs, self.result.outer, self.result.holes))

    def test_passage_end_connectivity(self):
        report = self.result.passage_reports[0]
        self.assertTrue(report.connected, report.reason)
        self.assertTrue(report.ok, report.reason)
        self.assertEqual(report.crossed_by_fence, ())
        self.assertEqual(report.covered_segments, ())
        # Independent test-side oracle on the raw segments.
        self.assertTrue(
            independent_passage_connected(
                self.sample.passages[0], self.result.outer, self.result.holes
            )
        )
        # The passage ends themselves remain in public space.
        for end in (self.sample.passages[0].start, self.sample.passages[0].end):
            self.assertTrue(
                point_public(end, self.result.outer, self.result.holes),
                f"passage end {end} swallowed",
            )

    def test_full_straightenings_joint_and_single_are_rejected(self):
        by_index = {c.indices: c for c in self.all_candidates}
        # Straighten notch A only: drop indices 8,9.
        ca = by_index[(0, 1, 2, 3, 4, 5, 6, 7, 10, 11)]
        self.assertFalse(ca.legal)
        self.assertIn("passage_connectivity", ca.rejection_reasons)
        self.assertEqual(ca.passage_reports[0].crossed_by_fence, (2,))
        # Straighten notch B only: drop indices 4,5.
        cb = by_index[(0, 1, 2, 3, 6, 7, 8, 9, 10, 11)]
        self.assertFalse(cb.legal)
        self.assertIn("passage_connectivity", cb.rejection_reasons)
        self.assertEqual(cb.passage_reports[0].crossed_by_fence, (0,))
        # Straighten both: drop 4,5,8,9.
        cab = by_index[(0, 1, 2, 3, 6, 7, 10, 11)]
        self.assertFalse(cab.legal)
        self.assertIn("passage_connectivity", cab.rejection_reasons)
        self.assertEqual(cab.passage_reports[0].crossed_by_fence, (0, 2))
        # The chosen partial-trim candidate is the sole survivor.
        chosen = by_index[self.result.outer_indices]
        self.assertTrue(chosen.legal)
        self.assertEqual(chosen.passage_reports[0].crossed_by_fence, ())


class TestBudgetBoundaries(unittest.TestCase):
    def setUp(self):
        self.sample = headline_two_notch_sample()
        kw = dict(
            holes=self.sample.holes,
            passages=self.sample.passages,
            observations=self.sample.observations,
        )
        self.kw = kw

    def test_budget_12_keeps_original_zero_extra(self):
        r = publish_boundary(self.sample.outer, max_vertices=12, **self.kw)
        self.assertEqual(r.outer_indices, tuple(range(12)))
        self.assertEqual(r.extra_area2, 0)

    def test_budget_11_trims_one_notch_corner(self):
        r = publish_boundary(self.sample.outer, max_vertices=11, **self.kw)
        self.assertEqual(r.outer_indices, (0, 1, 2, 3, 5, 6, 7, 8, 9, 10, 11))
        self.assertEqual(r.extra_area2, 9)
        self.assertTrue(r.passage_reports[0].connected)

    def test_budget_10_unique_partial_trim(self):
        r = publish_boundary(self.sample.outer, max_vertices=10, **self.kw)
        self.assertEqual(r.outer_indices, (0, 1, 2, 3, 5, 6, 7, 9, 10, 11))
        self.assertEqual(len(r.legal_candidates), 1)

    def test_budget_9_has_no_legal_version(self):
        with self.assertRaises(NoLegalPublicationError):
            publish_boundary(self.sample.outer, max_vertices=9, **self.kw)


class TestAreaObjectiveAvoidsJointStraightening(unittest.TestCase):
    """Symmetric two-notch ring with a clear over-top passage.

    Each full notch straightening is legal and adds equal area; straightening
    both adds the sum.  The area-first objective (plus index tie-break) must
    choose exactly one notch, never the joint double straightening.
    """

    R = [
        (0, 0), (12, 0), (12, 10),
        (11, 10), (11, 6), (8, 6), (8, 10),
        (4, 10), (4, 6), (1, 6), (1, 10), (0, 10),
    ]
    passage = Passage([(-1, 13), (13, 13)], name="over-top")

    def test_prefers_single_notch_and_rejects_joint_by_cost(self):
        result = publish_boundary(
            self.R, passages=[self.passage], max_vertices=10
        )
        self.assertEqual(
            result.outer_indices, (0, 1, 2, 3, 4, 5, 6, 7, 10, 11)
        )
        self.assertEqual(result.extra_area2, 24)
        cands = {c.indices: c for c in enumerate_candidates(
            self.R, passages=[self.passage], max_vertices=10)}
        joint = cands[(0, 1, 2, 3, 6, 7, 10, 11)]
        self.assertTrue(joint.legal)
        self.assertEqual(joint.extra_area2, 48)  # 24 + 24
        self.assertGreater(joint.extra_area2, result.extra_area2)
        self.assertTrue(result.passage_reports[0].connected)


if __name__ == "__main__":
    unittest.main()
