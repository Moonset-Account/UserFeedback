"""Exact hand-computed scenarios for the conservative distance gate.

Every expected distance is derived by hand from
    E * s = 2D/v + p  ->  D in [v/2 (E s - p_hi), v/2 (E s - p_lo)]
with Fraction arithmetic, so the assertions pin the exact rational output
including inclusive radius boundaries and wrap/interleaving unions.
"""

import pathlib
import sys
import unittest
from fractions import Fraction as F

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from nearfield import (  # noqa: E402
    Interval,
    RadiusRelation,
    TickPair,
    Verdict,
    assess_nearfield,
    candidate_elapsed_ticks,
    merge_intervals,
)

ONE_NS = F(1, 10**9)
SPEED_LIGHT = F(300_000_000)
DELAY_10_20_NS = (F(1, 10**8), F(1, 5 * 10**7))  # [10 ns, 20 ns]


def assess_simple(rounds, **overrides):
    """Convenient wrapper with the abstract hand-checkable defaults:
    one tick = 1 second, speed = 2 distance units/s => v/2 = 1."""
    params = dict(
        modulus=1000,
        tick_seconds=F(1),
        processing_delay=(F(0), F(0)),
        speed=F(2),
        max_wraps=0,
        admission_radius=F(10**9),
    )
    params.update(overrides)
    if "tick_range" in overrides:
        params.pop("tick_seconds", None)
    return assess_nearfield(rounds, **params)


class TestParsingAndMerging(unittest.TestCase):
    def test_interval_parse_accepts_rational_strings(self):
        iv = Interval.parse("1/3", "0.5")
        self.assertEqual(iv.low, F(1, 3))
        self.assertEqual(iv.high, F(1, 2))
        self.assertTrue(iv.contains(F(1, 3)))
        self.assertTrue(iv.contains(F(1, 2)))

    def test_interval_rejects_reversed(self):
        with self.assertRaises(ValueError):
            Interval.parse(2, 1)

    def test_merge_overlapping_and_touching_closed_intervals(self):
        merged = merge_intervals([Interval(F(3), F(5)), Interval(F(5), F(7))])
        self.assertEqual(merged, [Interval(F(3), F(7))])  # touch at 5 merges
        merged = merge_intervals([Interval(F(0), F(1)), Interval(F(3), F(4))])
        self.assertEqual(merged, [Interval(F(0), F(1)), Interval(F(3), F(4))])
        merged = merge_intervals(
            [Interval(F(4), F(5)), Interval(F(0), F(5)), Interval(F(14), F(15))]
        )
        self.assertEqual(merged, [Interval(F(0), F(5)), Interval(F(14), F(15))])

    def test_candidate_elapsed_ticks_wrap_enumeration(self):
        # b >= a: w=0 is the direct difference, w adds whole modulus periods
        self.assertEqual(
            candidate_elapsed_ticks(10, 20, 100, 2), [10, 110, 210]
        )
        # b < a: w=0 gives a negative elapsed count and is dropped;
        # w=1 is exactly one rollover (b - a + M).
        self.assertEqual(candidate_elapsed_ticks(90, 10, 100, 0), [])
        self.assertEqual(candidate_elapsed_ticks(90, 10, 100, 1), [20])
        self.assertEqual(candidate_elapsed_ticks(90, 10, 100, 2), [20, 120])


class TestSingleRoundHandComputed(unittest.TestCase):
    def test_realistic_ns_round_exact_interval(self):
        # E = 300 - 100 = 200 ticks of 1 ns; delay in [10,20] ns; c = 3e8 m/s.
        report = assess_nearfield(
            [(100, 300)],
            modulus=10**10,
            tick_seconds=ONE_NS,
            processing_delay=DELAY_10_20_NS,
            speed=SPEED_LIGHT,
            max_wraps=0,
            admission_radius=F(30),
        )
        self.assertEqual(
            report.intervals, (Interval(F(27), F(57, 2)),)
        )  # [27 m, 28.5 m]
        self.assertEqual(report.verdict, Verdict.ADMIT)
        self.assertEqual(report.relation, RadiusRelation.WITHIN)
        self.assertTrue(report.admitted)

    def test_radius_equality_at_upper_endpoint_admits(self):
        kwargs = dict(
            modulus=10**10,
            tick_seconds=ONE_NS,
            processing_delay=DELAY_10_20_NS,
            speed=SPEED_LIGHT,
            max_wraps=0,
        )
        # R exactly equals the feasible upper bound 57/2 -> inside (closed).
        report = assess_nearfield([(100, 300)], admission_radius=F(57, 2), **kwargs)
        self.assertEqual(report.verdict, Verdict.ADMIT)
        self.assertEqual(report.relation, RadiusRelation.WITHIN)

        # One thousandth below the upper bound -> the union straddles R.
        report = assess_nearfield(
            [(100, 300)], admission_radius=F(57, 2) - F(1, 1000), **kwargs
        )
        self.assertEqual(report.verdict, Verdict.REJECT)
        self.assertEqual(report.relation, RadiusRelation.STRADDLE)

    def test_radius_below_lower_endpoint_is_beyond(self):
        report = assess_nearfield(
            [(100, 300)],
            modulus=10**10,
            tick_seconds=ONE_NS,
            processing_delay=DELAY_10_20_NS,
            speed=SPEED_LIGHT,
            max_wraps=0,
            admission_radius=F(26),
        )
        self.assertEqual(report.verdict, Verdict.REJECT)
        self.assertEqual(report.relation, RadiusRelation.BEYOND)
        self.assertEqual(report.min_distance, F(27))
        self.assertEqual(report.max_distance, F(57, 2))

    def test_common_tick_range_widens_interval_exactly(self):
        # Shared scale s in [0.9 ns, 1.1 ns] -> D in [24, 31.5] metres.
        report = assess_nearfield(
            [(100, 300)],
            modulus=10**10,
            tick_range=(F(9, 10**10), F(11, 10**10)),
            processing_delay=DELAY_10_20_NS,
            speed=SPEED_LIGHT,
            max_wraps=0,
            admission_radius=F(63, 2),  # exactly the widened upper bound
        )
        self.assertEqual(report.intervals, (Interval(F(24), F(63, 2)),))
        self.assertEqual(report.verdict, Verdict.ADMIT)

        report = assess_nearfield(
            [(100, 300)],
            modulus=10**10,
            tick_range=(F(9, 10**10), F(11, 10**10)),
            processing_delay=DELAY_10_20_NS,
            speed=SPEED_LIGHT,
            max_wraps=0,
            admission_radius=F(30),
        )
        self.assertEqual(report.verdict, Verdict.REJECT)
        self.assertEqual(report.relation, RadiusRelation.STRADDLE)


class TestMultiRoundAndConflict(unittest.TestCase):
    def test_two_agreeing_rounds_share_distance(self):
        # Both rounds have E=4 ticks and delay [1/4, 3/4] -> D in [13/4,15/4].
        report = assess_nearfield(
            [TickPair(10, 14), TickPair(100, 104)],
            modulus=1000,
            tick_seconds="1",
            processing_delay=("1/4", "3/4"),
            speed="2",
            max_wraps=0,
            admission_radius="15/4",  # exact upper boundary
        )
        self.assertEqual(report.intervals, (Interval.parse("13/4", "15/4"),))
        self.assertEqual(report.verdict, Verdict.ADMIT)

    def test_disjoint_exact_distances_conflict(self):
        # Zero delay + exact scale pins D == E per round; E sets never agree.
        report = assess_simple([(0, 2), (0, 3)])
        self.assertFalse(report.feasible)
        self.assertEqual(report.intervals, ())
        self.assertEqual(report.verdict, Verdict.UNDECIDABLE)
        self.assertEqual(report.relation, RadiusRelation.EMPTY)

    def test_wrap_bound_zero_forces_conflict_when_wrap_required(self):
        # (90,10) modulo 100 needs at least one rollover; W=0 forbids it.
        report = assess_simple([(90, 10)], modulus=100, max_wraps=0)
        self.assertEqual(report.verdict, Verdict.UNDECIDABLE)
        self.assertEqual(report.wrap_combinations_tested, 0)

    def test_wrap_allowed_resolves_residue_pair(self):
        report = assess_simple([(90, 10)], modulus=100, max_wraps=1,
                               admission_radius=F(20))
        self.assertEqual(report.intervals, (Interval(F(20), F(20)),))
        self.assertEqual(report.verdict, Verdict.ADMIT)

    def test_zero_elapsed_needs_zero_min_delay_for_feasibility(self):
        # Same tick on both stamps: E=0, zero delay -> D=0; radius 0 admits.
        report = assess_simple([(7, 7)], admission_radius=F(0))
        self.assertEqual(report.intervals, (Interval(F(0), F(0)),))
        self.assertEqual(report.verdict, Verdict.ADMIT)
        self.assertEqual(report.relation, RadiusRelation.WITHIN)

        # Positive calibrated minimum processing delay cannot fit E=0.
        report = assess_simple(
            [(7, 7)], processing_delay=(F(1, 100), F(1, 10))
        )
        self.assertEqual(report.verdict, Verdict.UNDECIDABLE)


class TestWrapUnionAndInterleaving(unittest.TestCase):
    def test_wrap_candidates_become_separate_point_bands(self):
        # M=10, W=2, pair (0,2): E in {2,12,22}; identical second round
        # forces equal E, yielding three point intervals.
        report = assess_simple(
            [(0, 2), (0, 2)], modulus=10, max_wraps=2, admission_radius=F(22)
        )
        self.assertEqual(
            report.intervals,
            (Interval(F(2), F(2)), Interval(F(12), F(12)), Interval(F(22), F(22))),
        )
        self.assertEqual(report.wrap_combinations_tested, 9)
        self.assertEqual(report.wrap_combinations_feasible, 3)
        self.assertEqual(report.verdict, Verdict.ADMIT)  # R == max D

        report = assess_simple(
            [(0, 2), (0, 2)], modulus=10, max_wraps=2, admission_radius=F(13)
        )
        self.assertEqual(report.verdict, Verdict.REJECT)
        self.assertEqual(report.relation, RadiusRelation.STRADDLE)

        report = assess_simple(
            [(0, 2), (0, 2)], modulus=10, max_wraps=2, admission_radius=F(1)
        )
        self.assertEqual(report.relation, RadiusRelation.BEYOND)

    def test_interleaved_joint_bands_from_different_wrap_combinations(self):
        # Round A E in {5,15}, round B E in {6,16}; delay [0,2].
        # Joint feasible combos: (5,6)->[4,5], (15,16)->[14,15]; cross combos
        # are empty.  The two bands interleave with a wide gap.
        report = assess_simple(
            [(0, 5), (0, 6)],
            modulus=10,
            max_wraps=1,
            processing_delay=(F(0), F(2)),
            admission_radius=F(15),
        )
        self.assertEqual(
            report.intervals,
            (Interval(F(4), F(5)), Interval(F(14), F(15))),
        )
        self.assertEqual(report.wrap_combinations_tested, 4)
        self.assertEqual(report.wrap_combinations_feasible, 2)
        self.assertEqual(report.verdict, Verdict.ADMIT)  # R = 15 inclusive

        report = assess_simple(
            [(0, 5), (0, 6)],
            modulus=10,
            max_wraps=1,
            processing_delay=(F(0), F(2)),
            admission_radius=F(29, 2),  # 14.5 cuts the upper band
        )
        self.assertEqual(report.verdict, Verdict.REJECT)
        self.assertEqual(report.relation, RadiusRelation.STRADDLE)

        report = assess_simple(
            [(0, 5), (0, 6)],
            modulus=10,
            max_wraps=1,
            processing_delay=(F(0), F(2)),
            admission_radius=F(3),
        )
        self.assertEqual(report.relation, RadiusRelation.BEYOND)

        # R = 5 closes the first band exactly but the second band is outside.
        report = assess_simple(
            [(0, 5), (0, 6)],
            modulus=10,
            max_wraps=1,
            processing_delay=(F(0), F(2)),
            admission_radius=F(5),
        )
        self.assertEqual(report.verdict, Verdict.REJECT)
        self.assertEqual(report.relation, RadiusRelation.STRADDLE)

    def test_overlapping_combo_bands_merge_into_one_interval(self):
        # Wider delay [0,12] makes all four combo bands overlap chain-wise,
        # so the union is the single interval [0,15].
        report = assess_simple(
            [(0, 5), (0, 6)],
            modulus=10,
            max_wraps=1,
            processing_delay=(F(0), F(12)),
            admission_radius=F(15),
        )
        self.assertEqual(report.intervals, (Interval(F(0), F(15)),))
        self.assertEqual(report.verdict, Verdict.ADMIT)


class TestCommonTickScaleIsShared(unittest.TestCase):
    """The same unknown scale s must serve all rounds in one session.

    With E1=2, E2=3, s in [1,4], delay [0,2] and v/2=1 the joint condition
    is (E2-E1)*s <= delay_hi -> s <= 2, giving D in [1,4].  An implementation
    that let each round draw its own scale would (wrongly) intersect the
    per-round projections to [1,8].
    """

    def test_shared_scale_coupling_tightens_union(self):
        report = assess_simple(
            [(0, 2), (0, 3)],
            tick_range=(F(1), F(4)),
            processing_delay=(F(0), F(2)),
            admission_radius=F(4),
        )
        self.assertEqual(report.intervals, (Interval(F(1), F(4)),))
        self.assertEqual(report.verdict, Verdict.ADMIT)  # R == 4 inclusive

        report = assess_simple(
            [(0, 2), (0, 3)],
            tick_range=(F(1), F(4)),
            processing_delay=(F(0), F(2)),
            admission_radius=F(7, 2),  # 3.5 inside the union -> straddle
        )
        self.assertEqual(report.verdict, Verdict.REJECT)
        self.assertEqual(report.relation, RadiusRelation.STRADDLE)

        report = assess_simple(
            [(0, 2), (0, 3)],
            tick_range=(F(1), F(4)),
            processing_delay=(F(0), F(2)),
            admission_radius=F(1, 2),
        )
        self.assertEqual(report.relation, RadiusRelation.BEYOND)

    def test_shared_scale_bridge_at_single_scale_point(self):
        # delay hi = 1 forces s <= 1 while s_lo = 1 -> single point s=1, D=2.
        report = assess_simple(
            [(0, 2), (0, 3)],
            tick_range=(F(1), F(2)),
            processing_delay=(F(0), F(1)),
            admission_radius=F(2),
        )
        self.assertEqual(report.intervals, (Interval(F(2), F(2)),))
        self.assertEqual(report.verdict, Verdict.ADMIT)

        report = assess_simple(
            [(0, 2), (0, 3)],
            tick_range=(F(1), F(2)),
            processing_delay=(F(0), F(1)),
            admission_radius=F(2) - F(1, 100),
        )
        self.assertEqual(report.relation, RadiusRelation.BEYOND)
        self.assertEqual(report.verdict, Verdict.REJECT)

    def test_shared_scale_wide_bridge_projection(self):
        # delay hi = 3/2 -> feasible s in [1, 3/2]; projection D in [3/2, 3].
        report = assess_simple(
            [(0, 2), (0, 3)],
            tick_range=(F(1), F(2)),
            processing_delay=(F(0), F(3, 2)),
            admission_radius=F(3),
        )
        self.assertEqual(report.intervals, (Interval(F(3, 2), F(3)),))
        self.assertEqual(report.verdict, Verdict.ADMIT)


class TestInputValidation(unittest.TestCase):
    def _config(self, **overrides):
        config = dict(
            modulus=100,
            tick_seconds=F(1),
            processing_delay=(F(0), F(1)),
            speed=F(2),
            max_wraps=0,
            admission_radius=F(5),
        )
        config.update(overrides)
        return config

    def test_bad_modulus(self):
        for bad in (0, -1, F(10, 3), "abc"):
            with self.assertRaises(ValueError):
                assess_nearfield([(1, 2)], **self._config(modulus=bad))

    def test_bad_wrap_bound(self):
        with self.assertRaises(ValueError):
            assess_nearfield([(1, 2)], **self._config(max_wraps=-1))
        with self.assertRaises(ValueError):
            assess_nearfield([(1, 2)], **self._config(max_wraps=1.5))

    def test_bad_speed_and_delay(self):
        with self.assertRaises(ValueError):
            assess_nearfield([(1, 2)], **self._config(speed=0))
        with self.assertRaises(ValueError):
            assess_nearfield([(1, 2)], **self._config(speed=-3))
        with self.assertRaises(ValueError):
            assess_nearfield([(1, 2)], **self._config(processing_delay=(1, 0)))
        with self.assertRaises(ValueError):
            assess_nearfield([(1, 2)], **self._config(processing_delay=(-1, 1)))

    def test_bad_tick_range(self):
        with self.assertRaises(ValueError):
            assess_nearfield(
                [(1, 2)], **self._config(tick_range=(2, 1), tick_seconds=None)
            )
        with self.assertRaises(ValueError):
            assess_nearfield(
                [(1, 2)], **self._config(tick_range=(0, 1), tick_seconds=None)
            )
        with self.assertRaises(ValueError):
            assess_nearfield([(1, 2)], **self._config(tick_seconds=None))
        with self.assertRaises(ValueError):
            assess_nearfield(
                [(1, 2)], **self._config(tick_seconds=1, tick_range=(1, 2))
            )

    def test_empty_rounds_and_out_of_range_ticks(self):
        with self.assertRaises(ValueError):
            assess_nearfield([], **self._config())
        with self.assertRaises(ValueError):
            assess_nearfield([(100, 2)], **self._config(modulus=100))
        with self.assertRaises(TypeError):
            assess_nearfield([123], **self._config())


if __name__ == "__main__":
    unittest.main(verbosity=2)
