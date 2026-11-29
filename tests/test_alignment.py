"""Unit tests for the segmented marker alignment module.

Run from the workspace root:
    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alignment import (
    AlignmentResult,
    Marker,
    SegmentResult,
    align_segment,
    align_tracks,
)

SLOPE = (0.98, 1.03)


def markers(specs):
    """Build markers from (pos, label[, error]) tuples."""
    out = []
    for spec in specs:
        if len(spec) == 2:
            out.append(Marker(spec[0], spec[1]))
        else:
            out.append(Marker(spec[0], spec[1], spec[2]))
    return out


class TestBasicAlignment(unittest.TestCase):
    def test_single_segment_exact_fit(self):
        # True map: b = 1.01 * a + 20
        a = markers([(100.0, "ALPHA", 1.0), (200.0, "BETA", 1.0), (300.0, "GAMMA", 1.0)])
        b = markers([(121.0, "ALPHA", 1.0), (222.0, "BETA", 1.0), (323.0, "GAMMA", 1.0)])
        res = align_segment(a, b, SLOPE)
        self.assertIsInstance(res, SegmentResult)
        self.assertEqual(res.match_count, 3)
        self.assertFalse(res.is_ambiguous)
        sol = res.primary
        self.assertAlmostEqual(sol.slope, 1.01, places=6)
        self.assertAlmostEqual(sol.offset, 20.0, places=6)
        self.assertAlmostEqual(sol.max_residual, 0.0, places=6)
        self.assertEqual([(p.a_index, p.b_index) for p in sol.pairs], [(0, 0), (1, 1), (2, 2)])
        self.assertEqual(sol.unmatched_a, ())
        self.assertEqual(sol.unmatched_b, ())

    def test_slope_within_given_range(self):
        a = markers([(0.0, "X", 0.0), (10.0, "X", 0.0)])
        b = markers([(0.0, "X", 0.0), (20.0, "X", 0.0)])  # true slope 2.0
        res = align_segment(a, b, (1.9, 2.1))
        self.assertEqual(res.match_count, 2)
        self.assertAlmostEqual(res.primary.slope, 2.0, places=9)
        for sol in res.solutions:
            self.assertGreaterEqual(sol.slope, 1.9 - 1e-9)
            self.assertLessEqual(sol.slope, 2.1 + 1e-9)

    def test_slope_range_excludes_full_match(self):
        # True slope 2.0 is outside (0.9, 1.1): both markers cannot match.
        a = markers([(0.0, "X", 0.0), (10.0, "X", 0.0)])
        b = markers([(0.0, "X", 0.0), (20.0, "X", 0.0)])
        res = align_segment(a, b, (0.9, 1.1))
        self.assertEqual(res.match_count, 1)
        # Every single-pair assignment is equally good (residual 0).
        self.assertEqual(len(res.solutions), 4)

    def test_empty_tracks(self):
        res = align_segment([], [], (1.0, 1.0))
        self.assertEqual(res.match_count, 0)
        self.assertEqual(res.primary.pairs, ())
        self.assertAlmostEqual(res.primary.slope, 1.0)
        self.assertFalse(res.is_ambiguous)


class TestRequiredScenario(unittest.TestCase):
    """题面要求的验证：重复两次的口令 + 一处漏记。"""

    def test_repeated_command_twice_and_one_missed(self):
        # GO appears twice on both tracks; STOP was missed by recorder B.
        a = markers([(100.0, "GO", 0.5), (200.0, "GO", 0.5), (300.0, "STOP", 0.5)])
        b = markers([(105.0, "GO", 0.5), (210.0, "GO", 0.5)])  # b = 1.05 * a
        res = align_segment(a, b, (1.0, 1.1))
        self.assertEqual(res.match_count, 2)
        self.assertFalse(res.is_ambiguous)
        sol = res.primary
        # The two GO markers must be paired in order, not crossed.
        self.assertEqual([(p.a_index, p.b_index) for p in sol.pairs], [(0, 0), (1, 1)])
        self.assertEqual([p.label for p in sol.pairs], ["GO", "GO"])
        self.assertEqual(sol.unmatched_a, (2,))  # STOP has no counterpart
        self.assertEqual(sol.unmatched_b, ())
        self.assertAlmostEqual(sol.slope, 1.05, places=6)
        self.assertAlmostEqual(sol.max_residual, 0.0, places=6)

    def test_missed_marker_on_b_side(self):
        # Y was never recorded on track B.
        a = markers([(0.0, "X"), (10.0, "Y"), (20.0, "Z")])
        b = markers([(0.0, "X"), (20.0, "Z")])
        res = align_segment(a, b, (1.0, 1.0))
        self.assertEqual(res.match_count, 2)
        self.assertFalse(res.is_ambiguous)
        self.assertEqual(res.primary.unmatched_a, (1,))
        self.assertEqual(res.primary.unmatched_b, ())


class TestAmbiguityEnumeration(unittest.TestCase):
    def test_same_command_assigned_to_different_positions(self):
        # Three GO on B, two on A; two equally optimal correspondences exist
        # that place the GO commands at different B positions.
        a = markers([(0.0, "GO", 2.0), (10.0, "GO", 2.0)])
        b = markers([(0.0, "GO", 2.0), (10.0, "GO", 2.0), (20.0, "GO", 2.0)])
        res = align_segment(a, b, (1.0, 1.0))
        self.assertEqual(res.match_count, 2)
        self.assertTrue(res.is_ambiguous)
        self.assertEqual(len(res.solutions), 2)
        assignments = {
            tuple(p.b_index for p in sol.pairs) for sol in res.solutions
        }
        self.assertEqual(assignments, {(0, 1), (1, 2)})
        for sol in res.solutions:
            self.assertAlmostEqual(sol.max_residual, 0.0, places=9)

    def test_single_b_marker_two_candidates(self):
        a = markers([(0.0, "X"), (10.0, "X")])
        b = markers([(5.0, "X")])
        res = align_segment(a, b, (0.5, 2.0))
        self.assertEqual(res.match_count, 1)
        self.assertEqual(len(res.solutions), 2)
        used_a = {sol.pairs[0].a_index for sol in res.solutions}
        self.assertEqual(used_a, {0, 1})

    def test_max_solutions_cap_sets_truncated(self):
        a = markers([(0.0, "X"), (10.0, "X")])
        b = markers([(5.0, "X")])
        res = align_segment(a, b, (0.5, 2.0), max_solutions=1)
        self.assertTrue(res.truncated)
        self.assertEqual(len(res.solutions), 1)


class TestConstraints(unittest.TestCase):
    def test_labels_must_agree(self):
        a = markers([(0.0, "X")])
        b = markers([(0.0, "Y")])
        res = align_segment(a, b, (1.0, 1.0))
        self.assertEqual(res.match_count, 0)
        self.assertEqual(res.primary.unmatched_a, (0,))
        self.assertEqual(res.primary.unmatched_b, (0,))

    def test_localisation_error_gates_match(self):
        # Slope fixed at 1.0: the two pairs demand offsets 0 and 0.5, but the
        # combined tolerance 0.2 cannot cover both -> full match infeasible.
        a = markers([(0.0, "X", 0.1), (10.0, "Y", 0.1)])
        b = markers([(0.0, "X", 0.1), (10.5, "Y", 0.1)])
        res = align_segment(a, b, (1.0, 1.0))
        self.assertEqual(res.match_count, 1)
        # With generous errors both pairs match; best offset is the midpoint.
        a2 = markers([(0.0, "X", 0.5), (10.0, "Y", 0.5)])
        b2 = markers([(0.0, "X", 0.5), (10.5, "Y", 0.5)])
        res2 = align_segment(a2, b2, (1.0, 1.0))
        self.assertEqual(res2.match_count, 2)
        self.assertAlmostEqual(res2.primary.max_residual, 0.25, places=9)

    def test_order_is_preserved(self):
        # B's markers are too close together for a slope-1 full match;
        # crossing assignments must never appear.
        a = markers([(0.0, "X"), (10.0, "X")])
        b = markers([(5.0, "X"), (6.0, "X")])
        res = align_segment(a, b, (1.0, 1.0))
        self.assertEqual(res.match_count, 1)
        for sol in res.solutions:
            self.assertEqual(len(sol.pairs), 1)

    def test_residual_minimisation_prefers_tighter_fit(self):
        # Three size-2 matchings are feasible (tolerance 10 each):
        #   (0,1): offsets 0,-1 -> max residual 0.5
        #   (1,2): offsets 9,10 -> max residual 0.5
        #   (0,2): offsets 0,10 -> max residual 5.0  <- must be excluded
        a = markers([(0.0, "X", 5.0), (10.0, "X", 5.0)])
        b = markers([(0.0, "X", 5.0), (9.0, "X", 5.0), (20.0, "X", 5.0)])
        res = align_segment(a, b, (1.0, 1.0))
        self.assertEqual(res.match_count, 2)
        assignments = {
            tuple(p.b_index for p in sol.pairs) for sol in res.solutions
        }
        self.assertEqual(assignments, {(0, 1), (1, 2)})
        for sol in res.solutions:
            self.assertAlmostEqual(sol.max_residual, 0.5, places=9)


class TestSegmentedTracks(unittest.TestCase):
    def test_pause_breakpoints_split_segments(self):
        # Segment 0: b = 1.01 a + 20 ; pause ; segment 1: b = 1.02 (a-5000) + 6000
        a = markers([
            (100.0, "ALPHA", 1.0), (200.0, "BETA", 1.0),
            (300.0, "ALPHA", 1.0), (400.0, "GAMMA", 1.0),
            (5100.0, "DELTA", 1.0), (5200.0, "ALPHA", 1.0), (5300.0, "OMEGA", 1.0),
        ])
        b = markers([
            (121.0, "ALPHA", 1.0), (222.0, "BETA", 1.0), (323.0, "ALPHA", 1.0),
            # GAMMA missed by recorder B (漏记)
            (6102.0, "DELTA", 1.0), (6204.0, "ALPHA", 1.0), (6306.0, "OMEGA", 1.0),
        ])
        res = align_tracks(a, [5000.0], b, [5100.0], SLOPE)
        self.assertIsInstance(res, AlignmentResult)
        self.assertEqual(len(res.segments), 2)
        self.assertEqual(res.total_matches, 6)

        seg0, seg1 = res.segments
        self.assertEqual(seg0.match_count, 3)
        self.assertEqual(seg0.primary.unmatched_a, (3,))  # GAMMA unmatched
        self.assertAlmostEqual(seg0.primary.slope, 1.01, places=6)
        self.assertAlmostEqual(seg0.primary.offset, 20.0, places=6)
        # Repeated ALPHA paired in order within the segment.
        self.assertEqual(
            [(p.a_index, p.b_index) for p in seg0.primary.pairs],
            [(0, 0), (1, 1), (2, 2)],
        )
        self.assertEqual(seg1.match_count, 3)
        self.assertAlmostEqual(seg1.primary.slope, 1.02, places=6)
        self.assertAlmostEqual(seg1.primary.offset, 900.0, places=6)
        for seg in res.segments:
            for p in seg.primary.pairs:
                tol = seg.markers_a[p.a_index].error + seg.markers_b[p.b_index].error
                self.assertLessEqual(abs(p.residual), tol + 1e-6)

    def test_marker_exactly_at_pause_goes_to_later_segment(self):
        a = markers([(50.0, "X"), (100.0, "Y")])
        b = markers([(55.0, "X"), (105.0, "Y")])
        res = align_tracks(a, [100.0], b, [100.0], (1.0, 1.0))
        self.assertEqual(len(res.segments), 2)
        self.assertEqual(res.segments[0].match_count, 1)
        self.assertEqual(res.segments[1].match_count, 1)
        self.assertEqual(res.total_matches, 2)

    def test_mismatched_segment_counts_raise(self):
        a = markers([(1.0, "X")])
        b = markers([(1.0, "X")])
        with self.assertRaises(ValueError):
            align_tracks(a, [100.0], b, [], (1.0, 1.0))


class TestFullBatch(unittest.TestCase):
    def test_twelve_markers_with_noise_repeat_and_miss(self):
        # 12 markers per track (the stated batch cap), labels cycling with
        # period 3, one marker missed by B, sub-tolerance noise.
        labels = ["ALPHA", "BETA", "GAMMA"]
        a = [Marker(100.0 * k, labels[k % 3], 1.5) for k in range(12)]
        b = []
        for k in range(12):
            if k == 5:
                continue  # missed recording (漏记)
            noise = 0.5 if k % 2 == 0 else -0.5
            b.append(Marker(1.02 * 100.0 * k + 7.0 + noise, labels[k % 3], 1.5))
        res = align_tracks(a, [], b, [], (0.98, 1.04))
        self.assertEqual(len(res.segments), 1)
        seg = res.segments[0]
        self.assertEqual(seg.match_count, 11)
        self.assertFalse(seg.is_ambiguous)
        sol = seg.primary
        self.assertEqual(sol.unmatched_a, (5,))
        self.assertEqual(sol.unmatched_b, ())
        self.assertAlmostEqual(sol.slope, 1.02, places=6)
        self.assertAlmostEqual(sol.offset, 7.0, places=6)
        self.assertLessEqual(sol.max_residual, 0.5 + 1e-6)
        for p in sol.pairs:
            self.assertLessEqual(abs(p.residual), 3.0 + 1e-6)  # combined tolerance


class TestInputValidation(unittest.TestCase):
    def test_unsorted_markers_raise(self):
        a = markers([(10.0, "X"), (5.0, "Y")])
        with self.assertRaises(ValueError):
            align_segment(a, [], (1.0, 1.0))

    def test_negative_error_raises(self):
        with self.assertRaises(ValueError):
            align_segment([Marker(0.0, "X", -1.0)], [], (1.0, 1.0))

    def test_empty_label_raises(self):
        with self.assertRaises(ValueError):
            align_segment([Marker(0.0, "")], [], (1.0, 1.0))

    def test_bad_slope_range_raises(self):
        a = markers([(0.0, "X")])
        for bad in [(1.1, 1.0), (0.0, 1.0), (-1.0, 1.0), (1.0,)]:
            with self.assertRaises(ValueError):
                align_segment(a, a, bad)

    def test_unsorted_pauses_raise(self):
        a = markers([(1.0, "X")])
        with self.assertRaises(ValueError):
            align_tracks(a, [200.0, 100.0], a, [], (1.0, 1.0))

    def test_non_marker_raises(self):
        with self.assertRaises(TypeError):
            align_segment([(0.0, "X")], [], (1.0, 1.0))


if __name__ == "__main__":
    unittest.main()
