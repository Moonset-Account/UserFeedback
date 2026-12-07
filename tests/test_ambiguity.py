"""Ambiguity tests: repeated waveforms admit multiple full replays.

The contract under test is that *every* returned explanation must
re-synthesise the exact same copy sample-for-sample, and that disputed copy
indices expose the original-band interval each explanation cites.
"""

import unittest
from fractions import Fraction

from sourceattr import ambiguous_pair, attribute

F = Fraction


class PeriodTwoAmbiguityTest(unittest.TestCase):
    """Band alternates 0/10: shifting the phase by a whole period is invisible."""

    BAND = [0, 10, 0, 10, 0, 10, 0, 10, 0, 10]
    COPY = [3, 7, 3, 7, 3, 7, 3]
    # Two starting phases 1/3 and 7/3 (= 1/3 + 2, one full period) with step 1
    # walk identical interpolated values because the waveform has period 2.
    PHASES = [F(1, 3), F(7, 3), F(1, 4)]
    STEPS = [1, F(1, 2)]

    def test_two_explanations_each_replay_the_whole_copy(self):
        result = attribute(
            self.BAND,
            self.COPY,
            start_phases=self.PHASES,
            allowed_steps=self.STEPS,
        )
        self.assertTrue(result.is_ambiguous)
        self.assertEqual(len(result.explanations), 2)
        for ex in result.explanations:
            self.assertEqual(ex.steps, (1,) * 6)
            self.assertEqual(ex.replay(self.BAND), self.COPY)
        # And the two replayed copies are mutually identical, not just each
        # equal to the archived one.
        replays = result.replay_explanations(self.BAND)
        self.assertEqual(replays[0], replays[1])

    def test_ambiguous_pair_returns_distinct_full_replays(self):
        result = attribute(
            self.BAND,
            self.COPY,
            start_phases=self.PHASES,
            allowed_steps=self.STEPS,
        )
        first, second = ambiguous_pair(result)
        self.assertNotEqual(first.start_phase, second.start_phase)
        self.assertEqual(first.positions[0] + 2, second.positions[0])
        self.assertEqual(
            first.replay(self.BAND), second.replay(self.BAND)
        )

    def test_disputed_indices_default_to_every_diverging_citation(self):
        result = attribute(
            self.BAND,
            self.COPY,
            start_phases=self.PHASES,
            allowed_steps=self.STEPS,
        )
        self.assertEqual(len(result.disputed), len(self.COPY))
        ref = result.disputed[0]
        self.assertEqual(ref.copy_index, 0)
        # Explanation 0 cites [0,1], explanation 1 cites [2,3].
        self.assertEqual(ref.intervals, ((0, 1), (2, 3)))
        # Disjoint citations merge into one spanning union.
        self.assertEqual(ref.union, (0, 3))
        self.assertIsNone(ref.integer_citation())

    def test_constant_band_ambiguity_with_integer_landing(self):
        # Every original sample equals 4: any in-band phase/step combination
        # fits, but integral landings appear as point citations.
        band = [4] * 8
        result = attribute(
            band,
            [4, 4, 4],
            start_phases=[1, 3, F(1, 2)],
            allowed_steps=[1, 2],
            segment_boundaries=(1,),
        )
        # Under the arriving-sample convention each segment's first advance is
        # a free choice and later advances inside the segment are locked; with
        # three phases, two segments and two steps every in-band combo survives.
        self.assertGreaterEqual(len(result.explanations), 6)
        for ex in result.explanations:
            self.assertEqual(ex.replay(band), [4, 4, 4])
        disputed = attribute(
            band,
            [4, 4, 4],
            start_phases=[1, 3, F(1, 2)],
            allowed_steps=[1, 2],
            segment_boundaries=(1,),
            disputed_indices=[0],
        ).disputed
        self.assertEqual(len(disputed), 1)
        ref = disputed[0]
        # Explanations starting at phase 1 land exactly on index 1.
        self.assertIn((1, 1), ref.intervals)
        # The fractional phase 1/2 cites [0,1]; phase 3 cites point 3.
        self.assertIn((0, 1), ref.intervals)
        self.assertIn((3, 3), ref.intervals)
        self.assertEqual(ref.union, (0, 3))
        # Not every explanation agrees on one integer index.
        self.assertIsNone(ref.integer_citation())

    def test_unanimous_integer_citation_is_reported_as_point(self):
        # Distinctive band: only phase 1 survives; phase 3 walks out of band.
        band = [7, 5, 9, 2, 8]
        result = attribute(
            band,
            [5, 9, 2],
            start_phases=[1, 3],
            allowed_steps=[1],
            disputed_indices=[1],
        )
        self.assertEqual(len(result.explanations), 1)
        ex = result.explanations[0]
        self.assertEqual(ex.positions, (1, 2, 3))
        ref = result.disputed[0]
        self.assertEqual(ref.intervals, ((2, 2),))
        self.assertEqual(ref.union, (2, 2))
        self.assertEqual(ref.integer_citation(), 2)


if __name__ == "__main__":
    unittest.main()
