"""Hole retention and public observation-point constraints."""

import unittest

from vector_boundary import enumerate_candidates, publish_boundary
from vector_boundary.connectivity import point_in_solid, point_public
from vector_boundary.geometry import point_in_ring, polygon_contains_polygon


class TestHolesAndObservations(unittest.TestCase):
    rectangle = [(0, 0), (10, 0), (10, 10), (0, 10)]
    hole = [(3, 3), (7, 3), (5, 7)]
    observation_in_hole = (5, 4)

    def test_observation_inside_retained_hole_is_public(self):
        result = publish_boundary(
            self.rectangle,
            holes=[self.hole],
            observations=[self.observation_in_hole],
            max_vertices=4,
        )
        self.assertEqual(result.outer_indices, (0, 1, 2, 3))
        self.assertEqual(result.holes, (tuple(self.hole),))
        self.assertEqual(point_in_ring(self.observation_in_hole, self.hole), "inside")
        self.assertTrue(
            point_public(self.observation_in_hole, result.outer, result.holes)
        )
        self.assertFalse(
            point_in_solid(self.observation_in_hole, result.outer, result.holes)
        )
        self.assertTrue(polygon_contains_polygon(result.outer, self.hole))

    def test_observation_in_notch_forbids_that_straightening(self):
        # Headline-style two-notch ring; an authorised observation sits in the
        # LEFT notch pocket A at (2,8).  Fully straightening A would swallow
        # it; the cheaper right-notch (B) straightening remains legal and is
        # the unique area/tie-break winner.
        ring = [
            (0, 0), (12, 0), (12, 10), (11, 10), (11, 7), (8, 7),
            (8, 10), (4, 10), (4, 6), (1, 6), (1, 10), (0, 10),
        ]
        obs = (2, 8)
        self.assertEqual(point_in_ring(obs, ring), "outside")  # in the notch void

        result = publish_boundary(ring, observations=[obs], max_vertices=10)
        self.assertEqual(
            result.outer_indices, (0, 1, 2, 3, 6, 7, 8, 9, 10, 11)
        )
        self.assertEqual(result.extra_area2, 18)
        self.assertTrue(point_public(obs, result.outer, result.holes))
        self.assertFalse(point_in_solid(obs, result.outer, result.holes))

        cands = {c.indices: c for c in enumerate_candidates(
            ring, observations=[obs], max_vertices=10)}
        straighten_a = cands[(0, 1, 2, 3, 4, 5, 6, 7, 10, 11)]
        self.assertFalse(straighten_a.legal)
        self.assertIn("observation_swallowed", straighten_a.rejection_reasons)
        # The observation is strictly inside that fill candidate.
        self.assertEqual(point_in_ring(obs, straighten_a.ring), "inside")

    def test_two_holes_with_two_observations(self):
        ring = [
            (0, 0), (20, 0), (20, 14), (14, 14), (14, 12), (6, 12),
            (6, 14), (0, 14),
        ]
        hole1 = [(2, 2), (7, 2), (4, 6)]
        hole2 = [(13, 3), (18, 3), (15, 8)]
        obs1, obs2 = (4, 3), (15, 4)
        result = publish_boundary(
            ring,
            holes=[hole1, hole2],
            observations=[obs1, obs2],
            max_vertices=8,
        )
        self.assertEqual(len(result.holes), 2)
        for h in (hole1, hole2):
            self.assertTrue(polygon_contains_polygon(result.outer, h))
        for o in (obs1, obs2):
            self.assertTrue(point_public(o, result.outer, result.holes))
            self.assertFalse(point_in_solid(o, result.outer, result.holes))


if __name__ == "__main__":
    unittest.main()
