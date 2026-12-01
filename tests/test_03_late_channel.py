"""One-beat-late channel and the strict half-marker-period skew boundary."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stripe_receiver import ReceiverConfig, Receiver, standard_stripe_scenario  # noqa: E402


class OneBeatLateTests(unittest.TestCase):
    def test_channel_one_beat_late_still_locks_and_interleaves(self):
        channels = ("A", "B", "C", "D")
        cfg = ReceiverConfig(channels=channels, modulus=8, marker_period=10, buffer_depth=16)
        scenario = standard_stripe_scenario(
            channels,
            rounds=(0, 1, 2, 3, 4),
            modulus=8,
            period=10,
            skews={"A": 0, "B": 0, "C": 0, "D": 1},
        )
        result = Receiver(cfg).run(scenario.channel_inputs())

        self.assertEqual([e.kind for e in result.lock_events], ["initial"])
        lock = result.lock_events[0]
        self.assertEqual(lock.spread, 1)
        # Allowed time difference must be strictly less than half a period:
        # half of T=10 is 5 ticks; a 1-tick lag is well inside.
        self.assertLess(2 * lock.spread, cfg.marker_period)

        self.assertEqual([s.round_tag for s in result.stripes], [0, 1, 2, 3, 4])
        for stripe in result.stripes:
            ticks = stripe.marker_arrival_ticks
            for ch in ("A", "B", "C"):
                self.assertEqual(ticks[ch], stripe.round_seq * 10)
            self.assertEqual(ticks["D"], stripe.round_seq * 10 + 1)
            self.assertEqual(tuple(stripe.interleaved),
                             (100 * stripe.round_seq,
                              100 * stripe.round_seq + 10,
                              100 * stripe.round_seq + 20,
                              100 * stripe.round_seq + 30))
        self.assertEqual(result.invalid_intervals, ())
        self.assertIsNone(result.first_loss)


class SkewBoundaryTests(unittest.TestCase):
    def _run_two_channel(self, period: int, skew_b: int, rounds=(0, 1, 2)):
        channels = ("A", "B")
        cfg = ReceiverConfig(
            channels=channels, modulus=8, marker_period=period, buffer_depth=8,
        )
        scenario = standard_stripe_scenario(
            channels,
            rounds=rounds,
            modulus=8,
            period=period,
            skews={"A": 0, "B": skew_b},
        )
        return Receiver(cfg).run(scenario.channel_inputs()), cfg

    def test_spread_exactly_half_period_is_rejected_strict(self):
        # T=8 -> half period = 4 ticks.  Spread 4 is NOT strictly less.
        result, cfg = self._run_two_channel(period=8, skew_b=4)
        self.assertEqual(result.lock_events, ())
        self.assertEqual(result.stripes, ())
        self.assertIsNone(result.first_loss)
        self.assertEqual(len(result.invalid_intervals), 1)
        interval = result.invalid_intervals[0]
        self.assertEqual(interval.reason, "initial_acquisition_failed")
        self.assertIn("spread 4", interval.detail)
        self.assertIn("2*spread < 8", interval.detail)

    def test_spread_one_tick_inside_half_period_locks(self):
        # Same period but spread 3 (< 4) must lock.
        result, _ = self._run_two_channel(period=8, skew_b=3)
        self.assertEqual(len(result.lock_events), 1)
        self.assertEqual(result.lock_events[0].spread, 3)
        self.assertEqual(len(result.stripes), 3)
        self.assertEqual(result.invalid_intervals, ())

    def test_odd_marker_period_half_is_fractional(self):
        # T=9 -> T/2 = 4.5: integer spread 4 passes (8 < 9), spread 5 fails
        # (10 < 9 is false).
        ok, cfg = self._run_two_channel(period=9, skew_b=4)
        self.assertEqual(len(ok.lock_events), 1)
        self.assertEqual(ok.lock_events[0].spread, 4)
        self.assertTrue(2 * ok.lock_events[0].spread < cfg.marker_period)
        self.assertEqual(len(ok.stripes), 3)

        bad, _ = self._run_two_channel(period=9, skew_b=5)
        self.assertEqual(bad.lock_events, ())
        self.assertEqual(bad.stripes, ())
        self.assertEqual(bad.invalid_intervals[0].reason, "initial_acquisition_failed")
        self.assertIn("spread 5", bad.invalid_intervals[0].detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
