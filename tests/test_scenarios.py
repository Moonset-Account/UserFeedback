"""End-to-end synthetic photo scenario.

A bent seal edge is read as 2-D pixel points along a polyline whose segment
chord lengths are exactly the intended arc coordinates
``[0, 40, 76, 108, 136]``.  One global calibration is built from those arc
coordinates and per-cell true-length intervals with a ratio-change cap that
is deliberately non-binding (the raw ratio box endpoints already satisfy it),
so the exact expected bounds are the plain traversal-weighted interval sums
computed independently in this test.

The scenario exercises:
* normal multi-cell pairs,
* two endpoints inside the same cell,
* an interleaving pair straddling one shared tick,
* exact tick-boundary endpoints,
* whole-image reuse of one calibration,
* the three required verdicts plus the safe verdict,
* the incompatible-calibration branch.
"""

import unittest

from seal_ruler import (
    RulerCalibration,
    Status,
    arc_length_coordinates,
    evaluate_opening,
    judge_gap,
)


# Bent edge polyline: axis-walking segments of lengths 40, 36, 32, 28 px.
EDGE_POINTS = [
    (0.0, 0.0),
    (40.0, 0.0),    # +40 along x
    (40.0, 36.0),   # +36 along y (the edge bends)
    (72.0, 36.0),   # +32 along x
    (72.0, 8.0),    # +28 along -y (bends again)
]
ARC_PIXELS = [0.0, 40.0, 76.0, 108.0, 136.0]

# True cell length intervals (mm), close to nominal 10/9/8/7.
CELL_INTERVALS = [
    (9.9, 10.1),
    (8.9, 9.1),
    (7.9, 8.1),
    (6.9, 7.1),
]
CAP = 0.01  # mm/px; raw ratio endpoint chains change by << 0.01


def traversal_fractions(pixels, x1, x2):
    """Independent re-implementation of cell traversal fractions."""
    lo, hi = sorted((x1, x2))
    import bisect

    def frac(x):
        k = bisect.bisect_right(pixels, x) - 1
        k = max(0, min(k, len(pixels) - 2))
        return k, (x - pixels[k]) / (pixels[k + 1] - pixels[k])

    ka, sa = frac(lo)
    kb, sb = frac(hi)
    g = [0.0] * (len(pixels) - 1)
    if ka == kb:
        g[ka] = sb - sa
    else:
        g[ka] = 1.0 - sa
        for i in range(ka + 1, kb):
            g[i] = 1.0
        g[kb] = sb
    return g


def direct_interval_bounds(pixels, intervals, x1, x2):
    g = traversal_fractions(pixels, x1, x2)
    lo = sum(g[i] * intervals[i][0] for i in range(len(intervals)))
    hi = sum(g[i] * intervals[i][1] for i in range(len(intervals)))
    return lo, hi


class TestBentPhotoScenario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arc = arc_length_coordinates(EDGE_POINTS)
        cls.cal = RulerCalibration.from_cell_lengths(
            cls.arc,
            CELL_INTERVALS,
            ratio_change_limit=CAP,
            change_mode="absolute",
            name="synthetic-bent-seal-photo",
        )

    def test_arc_coordinates_recover_segment_lengths(self):
        self.assertEqual([round(v, 9) for v in self.arc], ARC_PIXELS)

    def test_cap_is_non_binding_for_this_data(self):
        # Closure envelopes must equal the raw ratio boxes when both box
        # endpoint vectors are themselves cap-feasible.
        rl, rh = self.cal.ratio_bounds()
        widths = [ARC_PIXELS[i + 1] - ARC_PIXELS[i] for i in range(4)]
        for i in range(4):
            self.assertAlmostEqual(rl[i], CELL_INTERVALS[i][0] / widths[i], places=12)
            self.assertAlmostEqual(rh[i], CELL_INTERVALS[i][1] / widths[i], places=12)

    def _assert_matches_direct_sum(self, x1, x2):
        got = self.cal.distance_bounds(x1, x2)
        exp_lo, exp_hi = direct_interval_bounds(ARC_PIXELS, CELL_INTERVALS, x1, x2)
        self.assertAlmostEqual(got.lower, exp_lo, places=9)
        self.assertAlmostEqual(got.upper, exp_hi, places=9)
        return got

    def test_normal_multi_cell_pair(self):
        b = self._assert_matches_direct_sum(10, 126)
        self.assertAlmostEqual(b.lower, 28.6607142857, places=6)
        self.assertAlmostEqual(b.upper, 29.3392857143, places=6)

    def test_same_cell_pair(self):
        b = self._assert_matches_direct_sum(45, 70)
        self.assertAlmostEqual(b.lower, (25 / 36) * 8.9, places=9)
        self.assertAlmostEqual(b.upper, (25 / 36) * 9.1, places=9)

    def test_interleaving_pair_across_shared_tick(self):
        b = self._assert_matches_direct_sum(38, 42)
        self.assertAlmostEqual(b.lower, 0.05 * 9.9 + (1 / 18) * 8.9, places=9)
        self.assertAlmostEqual(b.upper, 0.05 * 10.1 + (1 / 18) * 9.1, places=9)
        self.assertLess(b.lower, 1.0)
        self.assertGreater(b.upper, 1.0)

    def test_exact_tick_endpoints(self):
        self._assert_matches_direct_sum(ARC_PIXELS[0], ARC_PIXELS[-1])
        self._assert_matches_direct_sum(ARC_PIXELS[1], ARC_PIXELS[2])
        # Pair ending exactly on an internal tick is continuous with the
        # adjacent-cell interpretation.
        b_left = self.cal.distance_bounds(0, ARC_PIXELS[1])
        b_right = self.cal.distance_bounds(ARC_PIXELS[1], ARC_PIXELS[2])
        self.assertAlmostEqual(b_left.lower, 9.9, places=10)
        self.assertAlmostEqual(b_left.upper, 10.1, places=10)
        self.assertAlmostEqual(b_right.lower, 8.9, places=10)
        self.assertAlmostEqual(b_right.upper, 9.1, places=10)

    def test_one_calibration_serves_all_pairs_and_verdicts(self):
        # (pair, limit, expected status)
        cases = [
            ((10, 126), 30.0, Status.WITHIN_LIMIT),
            ((10, 126), 29.0, Status.POSSIBLE_EXCEED),
            ((10, 126), 28.0, Status.EXCEEDS),
            ((45, 70), 7.0, Status.WITHIN_LIMIT),
            ((45, 70), 6.25, Status.POSSIBLE_EXCEED),
            ((45, 70), 6.0, Status.EXCEEDS),
            ((38, 42), 1.05, Status.WITHIN_LIMIT),
            ((38, 42), 1.0, Status.POSSIBLE_EXCEED),
            ((38, 42), 0.95, Status.EXCEEDS),
        ]
        for (ep, limit, expected) in cases:
            j = judge_gap(self.cal, ep[0], ep[1], limit)
            self.assertIs(
                j.status,
                expected,
                msg=f"pair={ep} G={limit}: got {j.status} "
                f"bounds={j.distance.as_tuple() if j.distance else None}",
            )
            self.assertEqual(j.calibration_name, "synthetic-bent-seal-photo")

    def test_high_level_api_reports_incompatible(self):
        # Good calibration through the one-shot API on the same photo.
        good = evaluate_opening(
            endpoints=(10, 126),
            permitted_opening=30,
            pixels=ARC_PIXELS,
            cell_intervals=CELL_INTERVALS,
            ratio_change_limit=CAP,
        )
        self.assertIs(good.status, Status.WITHIN_LIMIT)

        # Bad calibration: cell ratios ~0.25 and ~0.81 force a jump far above
        # the cap 0.001 -> no compatible ruler -> INCOMPATIBLE verdict.
        bad = evaluate_opening(
            endpoints=(10, 120),
            permitted_opening=30,
            pixels=[0.0, 40.0, 76.0],
            cell_intervals=[(9.9, 10.1), (30.0, 31.0)],
            ratio_change_limit=0.001,
            change_mode="absolute",
        )
        self.assertIs(bad.status, Status.INCOMPATIBLE)
        self.assertIsNone(bad.distance)
        self.assertTrue(any("cap" in r or "chain" in r for r in bad.reasons))


if __name__ == "__main__":
    unittest.main()
