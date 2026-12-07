"""Core attribution tests on hand-built synthetic bands.

Every scenario is fully derived on paper with exact rationals; no random data,
network or real device is involved.
"""

import unittest
from fractions import Fraction

from sourceattr import (
    AttributionError,
    Explanation,
    ambiguous_pair,
    attribute,
    positions,
    replay,
)

# A distinctive alternating band so that a wrong step is pruned immediately.
SQUARE_BAND = [0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10]
F = Fraction


class MultiSegmentTest(unittest.TestCase):
    """Three segments, fractional phase carried across both boundaries.

    The archived copy is itself produced through the public :func:`replay`
    helper so the expected positions and steps are exact, machine-checked
    rationals rather than error-prone hand arithmetic.
    """

    BOUNDARIES = (3, 6)
    PHASES = [F(1, 3), F(1, 2), 0]
    STEPS = [F(2, 3), F(1, 2), 1, F(1, 4)]
    PLAN = [F(2, 3), F(2, 3), F(1, 2), F(1, 2), F(1, 2), 1, 1]
    EXPECTED_POSITIONS = [
        F(1, 3), F(1), F(5, 3), F(13, 6),
        F(8, 3), F(19, 6), F(25, 6), F(31, 6),
    ]

    @classmethod
    def setUpClass(cls):
        cls.COPY = replay(
            SQUARE_BAND, F(1, 3), cls.PLAN, count=8
        )
        assert cls.COPY == [3, 10, 3, 2, 7, 8, 2, 8]

    def test_unique_explanation_replays_every_sample(self):
        result = attribute(
            SQUARE_BAND,
            self.COPY,
            start_phases=self.PHASES,
            allowed_steps=self.STEPS,
            segment_boundaries=self.BOUNDARIES,
        )
        self.assertEqual(len(result.explanations), 1)
        ex = result.explanations[0]
        self.assertIsInstance(ex, Explanation)
        self.assertEqual(ex.start_phase, F(1, 3))
        self.assertEqual(ex.steps, tuple(self.PLAN))
        self.assertEqual(ex.positions, tuple(self.EXPECTED_POSITIONS))
        # Every explanation must re-synthesise the exact copy.
        self.assertEqual(ex.replay(SQUARE_BAND), self.COPY)
        self.assertEqual(
            result.replay_explanations(SQUARE_BAND),
            (self.COPY,),
        )
        self.assertFalse(result.is_ambiguous)

    def test_rounding_rule_changes_the_solution_set(self):
        # t=1/2 between x[0]=1 and x[1]=2 -> interp 3/2: half-even -> 2,
        # floor -> 1; the later positions land on integer samples and are
        # identical under every rounding rule.  The band is padded far enough
        # that every walked position stays inside it.
        band = [1, 2, 4, 9, 7, 7]
        # phase 1/2, single arriving step 3/2 -> t = 1/2, 2, 7/2.
        plan = [F(3, 2), F(3, 2)]
        half_even_copy = replay(
            band, F(1, 2), plan, count=3, rounding="half_even"
        )
        floor_copy = replay(
            band, F(1, 2), plan, count=3, rounding="floor"
        )
        self.assertEqual(half_even_copy[0], 2)
        self.assertEqual(floor_copy[0], 1)
        kwargs = dict(start_phases=[F(1, 2)], allowed_steps=[F(3, 2), 1])
        self.assertEqual(
            len(
                attribute(
                    band, half_even_copy, rounding="half_even", **kwargs
                ).explanations
            ),
            1,
        )
        # The same archived copy is unreachable under floor rounding.
        self.assertEqual(
            attribute(
                band, half_even_copy, rounding="floor", **kwargs
            ).explanations,
            (),
        )
        # And the floor interpretation exists for its own copy.
        self.assertEqual(
            len(
                attribute(
                    band, floor_copy, rounding="floor", **kwargs
                ).explanations
            ),
            1,
        )

    def test_disputed_explicit_index_and_union_merge(self):
        result = attribute(
            SQUARE_BAND,
            self.COPY,
            start_phases=self.PHASES,
            allowed_steps=self.STEPS,
            segment_boundaries=self.BOUNDARIES,
            disputed_indices=[4],
        )
        self.assertEqual(len(result.disputed), 1)
        ref = result.disputed[0]
        self.assertEqual(ref.copy_index, 4)
        # Position 8/3 sits strictly between original indices 2 and 3.
        self.assertEqual(ref.intervals, ((F(2), F(3)),))
        self.assertEqual(ref.union, (F(2), F(3)))
        self.assertIsNone(ref.integer_citation())

    def test_no_match_means_no_disputed_references_either(self):
        result = attribute(
            SQUARE_BAND,
            [3, 10, 3, 2, 99, 8, 2, 8],
            start_phases=self.PHASES,
            allowed_steps=self.STEPS,
            segment_boundaries=self.BOUNDARIES,
        )
        self.assertEqual(result.explanations, ())
        self.assertEqual(result.disputed, ())
        self.assertFalse(result.is_ambiguous)
        with self.assertRaises(AttributionError):
            ambiguous_pair(result)
        with self.assertRaises(AttributionError):
            attribute(
                SQUARE_BAND,
                [3, 10, 3, 2, 99, 8, 2, 8],
                start_phases=self.PHASES,
                allowed_steps=self.STEPS,
                segment_boundaries=self.BOUNDARIES,
                disputed_indices=[0],
            )


class InterleavingPathTest(unittest.TestCase):
    """Competing step branches pruned across segment boundaries.

    The first segment pins the arriving step to 1 and the middle segment to 2;
    the decoy phase 1/3 and step 3/4 branches are pruned as soon as they land
    on the wrong original sample.  The tail band is deliberately flat (all 6),
    so two distinct tail steps both replay -- a genuine, fully-replayable
    ambiguity rather than a spurious duplicate.
    """

    BAND = [0, 3, 7, 2, 9, 4, 1, 8, 5, 6, 6, 6, 6]
    COPY = [0, 3, 7, 9, 1, 5, 6, 6, 6]
    BOUNDARIES = (3, 6)

    def test_branching_search_keeps_only_consistent_paths(self):
        result = attribute(
            self.BAND,
            self.COPY,
            start_phases=[0, F(1, 3)],
            allowed_steps=[1, 2, F(3, 4)],
            segment_boundaries=self.BOUNDARIES,
        )
        # Both survivors share phase 0 and the same first two segment steps;
        # only the flat tail admits two different step choices.
        self.assertEqual(len(result.explanations), 2)
        for ex in result.explanations:
            self.assertEqual(ex.start_phase, 0)
            self.assertEqual(ex.steps[:5], (1, 1, 2, 2, 2))
            self.assertEqual(
                ex.positions[:6], (0, 1, 2, 4, 6, 8)
            )
            # The hard contract: every explanation re-synthesises the copy.
            self.assertEqual(ex.replay(self.BAND), self.COPY)
        tail_steps = {ex.steps[5] for ex in result.explanations}
        self.assertEqual(tail_steps, {1, F(3, 4)})

    def test_distinctive_tail_collapses_to_a_unique_path(self):
        # Replacing the flat tail with distinct values removes the ambiguity.
        band = [0, 3, 7, 2, 9, 4, 1, 8, 5, 6, 3, 11, 9]
        copy = [0, 3, 7, 9, 1, 5, 6, 3, 11]
        result = attribute(
            band,
            copy,
            start_phases=[0, F(1, 3)],
            allowed_steps=[1, 2, F(3, 4)],
            segment_boundaries=self.BOUNDARIES,
        )
        self.assertEqual(len(result.explanations), 1)
        ex = result.explanations[0]
        self.assertEqual(
            ex.steps, (1, 1, 2, 2, 2, 1, 1, 1)
        )
        self.assertEqual(
            ex.positions, (0, 1, 2, 4, 6, 8, 9, 10, 11)
        )
        self.assertEqual(ex.replay(band), copy)


class ExactLandingAndReplayApiTest(unittest.TestCase):
    BAND = [5, -3, 8, 0, 11]

    def test_integer_position_takes_exact_sample_without_interpolation(self):
        result = attribute(
            self.BAND,
            [8],
            start_phases=[2],
            allowed_steps=[1],
            segment_boundaries=(),
        )
        self.assertEqual(len(result.explanations), 1)
        ex = result.explanations[0]
        self.assertEqual(ex.positions, (2,))
        self.assertEqual(ex.steps, ())
        ref = result.disputed  # unique explanation -> no default disputes
        self.assertEqual(ref, ())

    def test_replay_and_positions_helpers_are_exact(self):
        got = replay(
            self.BAND,
            F(1, 2),
            [F(3, 2), F(1, 2)],
            count=3,
            rounding="half_even",
        )
        # t = 1/2 -> between x[0]=5 and x[1]=-3 -> interp = 1 (exact integer)
        # t = 2   -> x[2] = 8
        # t = 5/2 -> between x[2]=8 and x[3]=0 -> interp = 4
        self.assertEqual(got, [1, 8, 4])
        self.assertEqual(
            positions(F(1, 2), [F(3, 2), F(1, 2)], 3),
            [F(1, 2), 2, F(5, 2)],
        )

    def test_replay_accepts_string_and_tuple_rationals(self):
        got = replay(
            self.BAND,
            "1/2",
            [("3", "2"), ("1", "2")],
            count=3,
        )
        self.assertEqual(got, [1, 8, 4])

    def test_replay_out_of_band_raises_attribution_error(self):
        with self.assertRaises(AttributionError):
            replay(self.BAND, 4, [1], count=2)
        with self.assertRaises(AttributionError):
            replay(self.BAND, F(9, 2), [1], count=1)

    def test_single_sample_copy_needs_no_steps(self):
        result = attribute(
            self.BAND, [11], start_phases=[4], allowed_steps=[1]
        )
        self.assertEqual(len(result.explanations), 1)
        self.assertEqual(result.explanations[0].steps, ())


if __name__ == "__main__":
    unittest.main()
