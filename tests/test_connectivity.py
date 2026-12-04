"""Direct tests for passage checking and the lattice reachability probe."""

import unittest

from vector_boundary import Passage
from vector_boundary.connectivity import check_passage, lattice_connected


class TestCheckPassage(unittest.TestCase):
    outer = ((0, 0), (10, 0), (10, 10), (0, 10))

    def test_clear_passage_outside_ring_is_ok(self):
        p = Passage([(-2, 5), (-2, 12), (12, 12), (12, 5)], name="outside")
        report = check_passage(p, self.outer)
        self.assertTrue(report.ok, report.reason)
        self.assertTrue(report.connected)
        self.assertEqual(report.crossed_by_fence, ())
        self.assertEqual(report.covered_segments, ())

    def test_passage_crossing_fence_is_cut(self):
        # Vertical corridor crossing the top edge y=10 at x=5.
        p = Passage([(5, 8), (5, 12)], name="crosses-top")
        report = check_passage(p, self.outer)
        self.assertFalse(report.ok)
        self.assertIn(0, report.crossed_by_fence)
        self.assertIn(0, report.covered_segments)
        self.assertFalse(report.connected)

    def test_passage_inside_solid_is_covered(self):
        # Both ends inside the rectangle and the segment stays inside.
        p = Passage([(2, 2), (8, 8)], name="inside")
        report = check_passage(p, self.outer)
        self.assertFalse(report.ok)
        self.assertIn(0, report.covered_segments)
        self.assertTrue(report.endpoint_in_solid)

    def test_passage_through_hole_is_public(self):
        hole = ((3, 3), (7, 3), (7, 7), (3, 7))
        # A corridor segment strictly inside the retained public hole is
        # public even though it lies inside the outer fence.
        p = Passage([(4, 5), (6, 5)], name="in-hole")
        report = check_passage(p, self.outer, [hole])
        self.assertTrue(report.ok, report.reason)
        self.assertTrue(report.connected)


class TestLatticeReachability(unittest.TestCase):
    outer = ((0, 0), (10, 0), (10, 10), (0, 10))

    def test_exterior_points_reachable_around_ring(self):
        self.assertTrue(lattice_connected((5, 12), (12, 5), self.outer))
        self.assertTrue(lattice_connected((-2, 5), (5, 12), self.outer))

    def test_inside_endpoint_blocked(self):
        self.assertFalse(lattice_connected((5, 5), (5, 12), self.outer))

    def test_hole_is_island_for_lattice_probe(self):
        hole = ((3, 3), (7, 3), (7, 7), (3, 7))
        # Point inside the hole and an exterior point cannot meet on the
        # unit lattice without crossing the outer/hole barriers.
        self.assertFalse(lattice_connected((5, 5), (5, 12), self.outer, [hole]))
        # Two strict interior lattice points of the same hole are reachable.
        self.assertTrue(lattice_connected((4, 4), (5, 5), self.outer, [hole]))


if __name__ == "__main__":
    unittest.main()
