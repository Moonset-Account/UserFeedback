import unittest

from tests.helpers import packet

from recording_timeline import (
    Packet,
    SampleConflict,
    assert_disjoint,
    clip_spans,
    intersect_spans,
    merge_spans,
    overlap,
    span_repr,
    subtract_spans,
)


class SpanAlgebraTests(unittest.TestCase):
    def test_merge_touching_and_overlapping(self):
        self.assertEqual(
            merge_spans([(0, 3), (3, 5), (4, 8), (10, 12)]),
            [(0, 8), (10, 12)],
        )

    def test_merge_drops_empty_and_orders(self):
        self.assertEqual(merge_spans([(7, 7), (3, 4), (0, 0)]), [(3, 4)])

    def test_intersect_two_collections(self):
        self.assertEqual(
            intersect_spans([(0, 5), (8, 12)], [(2, 9), (11, 14)]),
            [(2, 5), (8, 9), (11, 12)],
        )

    def test_subtract_hole_in_middle(self):
        self.assertEqual(subtract_spans([(0, 10)], [(3, 6)]), [(0, 3), (6, 10)])

    def test_subtract_touching_boundary_is_noop(self):
        # Half-open: [3,6) does not touch sample 3 of [6,10) and vice versa.
        self.assertEqual(subtract_spans([(0, 3), (6, 10)], [(3, 6)]), [(0, 3), (6, 10)])

    def test_subtract_removes_whole(self):
        self.assertEqual(subtract_spans([(2, 5)], [(0, 10)]), [])

    def test_clip_spans(self):
        self.assertEqual(clip_spans([(0, 10)], (3, 7)), [(3, 7)])

    def test_overlap_half_open_boundaries(self):
        self.assertFalse(overlap((0, 3), (3, 6)))
        self.assertTrue(overlap((0, 4), (3, 6)))

    def test_assert_disjoint_accepts_adjacent(self):
        assert_disjoint([(0, 3), (3, 6)])

    def test_assert_disjoint_rejects_shared_sample(self):
        with self.assertRaises(SampleConflict):
            assert_disjoint([(0, 4), (3, 5)])

    def test_span_repr(self):
        self.assertEqual(span_repr((2, 5)), "[2, 5)")


class ValidationTests(unittest.TestCase):
    def test_packet_rejects_bool_and_negative(self):
        with self.assertRaises(ValueError):
            Packet("S", True, 0, 1)
        with self.assertRaises(ValueError):
            Packet("S", 0, -1, 1)
        with self.assertRaises(ValueError):
            Packet("S", -2, 0, 1)

    def test_packet_rejects_non_int_seq(self):
        with self.assertRaises(ValueError):
            Packet("S", "1", 0, 1)
        with self.assertRaises(ValueError):
            Packet("S", 1.0, 0, 1)

    def test_packet_rejects_empty_session(self):
        with self.assertRaises(ValueError):
            Packet("", 0, 0, 1)

    def test_zero_count_packet_is_allowed_and_empty(self):
        p = packet("S", 0, 7, 0)
        self.assertEqual(p.span, (7, 7))
        self.assertEqual(p.end, 7)

    def test_packet_id_is_stable_and_identifying(self):
        a = packet("S", 3, 10, 4)
        b = packet("S", 3, 10, 4, payload="different")
        self.assertEqual(a.packet_id, b.packet_id)
        c = packet("S", 3, 10, 5)
        self.assertNotEqual(a.packet_id, c.packet_id)


if __name__ == "__main__":
    unittest.main()
