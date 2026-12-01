"""Marker loss ends the valid interval; re-lock needs two consecutive common rounds."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stripe_receiver import ReceiverConfig, Receiver, standard_stripe_scenario  # noqa: E402


CHANNELS = ("A", "B", "C")
SKEWS = {"A": 0, "B": 1, "C": 2}
# T=8 -> half period 4; the maximum same-round spread here is 2 ticks.
CFG = ReceiverConfig(channels=CHANNELS, modulus=4, marker_period=8, buffer_depth=8)


class MarkerLossRelockTests(unittest.TestCase):
    def _run_loss_at_round_3(self, *, rounds):
        scenario = standard_stripe_scenario(
            CHANNELS,
            rounds=tuple(rounds),
            modulus=4,
            period=8,
            skews=SKEWS,
            dropped={"B": {3}},  # B's round-3 marker is missing entirely
            idle_len=3,
        )
        return Receiver(CFG).run(scenario.channel_inputs())

    def test_lost_marker_ends_interval_and_two_common_rounds_relock(self):
        result = self._run_loss_at_round_3(rounds=range(0, 8))

        # --- lock lifecycle -------------------------------------------------
        self.assertEqual([(e.kind, e.tick, e.round_tag, e.round_seq)
                          for e in result.lock_events],
                         [("initial", 2, 0, 0),
                          ("relock", 42, 1, 5)])
        relock = result.lock_events[1]
        self.assertEqual(relock.required_consecutive_rounds, 2)

        # --- first loss evidence -------------------------------------------
        self.assertEqual(len(result.loss_events), 1)
        loss = result.first_loss
        self.assertIsNotNone(loss)
        self.assertEqual(loss.reason, "marker_lost")
        self.assertEqual(loss.channel, "B")
        self.assertEqual(loss.tick, 33)          # detected at B's next marker
        self.assertEqual(loss.occurrence_tick, 25)  # expected B round-3 marker time
        self.assertEqual(loss.expected_tag, 3)
        self.assertEqual(loss.received_tag, 0)   # B's next marker is round 4 tag 0
        self.assertIn("skips 1 round", loss.detail)

        # --- undecidable interval ------------------------------------------
        self.assertEqual(len(result.invalid_intervals), 1)
        iv = result.invalid_intervals[0]
        self.assertEqual(iv.reason, "marker_lost")
        self.assertEqual(iv.start_tick, 25)
        self.assertEqual(iv.end_tick, 42)
        self.assertEqual(iv.loss, loss)
        self.assertEqual(iv.relock_tick, 42)
        self.assertEqual(iv.relock_round_tag, 1)

        # --- valid stripes: rounds 0..2 before the break, 5..7 after -------
        self.assertEqual([(s.round_tag, s.round_seq) for s in result.stripes],
                         [(0, 0), (1, 1), (2, 2), (1, 5), (2, 6), (3, 7)])
        self.assertEqual(
            [list(s.interleaved) for s in result.stripes],
            [[0, 10, 20],
             [100, 110, 120],
             [200, 210, 220],
             [500, 510, 520],
             [600, 610, 620],
             [700, 710, 720]],
        )
        # Round 4 is the FIRST of the two recovery rounds: it must not be
        # emitted as a stripe because re-lock only happens on the second.
        self.assertNotIn(4, [s.round_seq for s in result.stripes])
        self.assertEqual(result.stats.overflow_events, 0)

    def test_one_recovery_round_is_not_enough_to_relock(self):
        # Keep round 3 on A/C (so only B loses it) but end the stream after
        # the first recovery round r=4: no second consecutive common round,
        # so the interval stays open.
        result = self._run_loss_at_round_3(rounds=(0, 1, 2, 3, 4))

        self.assertEqual([e.kind for e in result.lock_events], ["initial"])
        self.assertEqual(len(result.invalid_intervals), 1)
        iv = result.invalid_intervals[0]
        self.assertEqual(iv.reason, "marker_lost")
        self.assertEqual(iv.start_tick, 25)
        self.assertIsNone(iv.end_tick)
        self.assertIsNone(iv.relock_tick)
        self.assertIsNone(iv.relock_round_tag)
        # Only the pre-loss valid stripes are output.
        self.assertEqual([s.round_seq for s in result.stripes], [0, 1, 2])
        self.assertEqual(result.first_loss.reason, "marker_lost")
        self.assertEqual(result.first_loss.channel, "B")

    def test_marker_timeout_for_silent_channel(self):
        # C stops sending after round 1; the watchdog must declare marker
        # loss even though no tag-skip marker ever arrives.
        scenario = standard_stripe_scenario(
            CHANNELS,
            rounds=(0, 1, 2, 3, 4, 5),
            modulus=8,
            period=8,
            skews=SKEWS,
            dropped={"C": {2, 3, 4, 5}},
        )
        result = Receiver(CFG).run(scenario.channel_inputs(), horizon=30)

        loss = result.first_loss
        self.assertIsNotNone(loss)
        self.assertEqual(loss.reason, "marker_timeout")
        self.assertEqual(loss.channel, "C")
        # C's last marker (tag 1) arrived at tick 10 and was consumed then;
        # timeout = 2*T = 16 ticks; assertion fires at t=27.
        self.assertEqual(loss.tick, 27)
        self.assertEqual(loss.occurrence_tick, 18)
        self.assertEqual(len(result.invalid_intervals), 1)
        self.assertIsNone(result.invalid_intervals[0].end_tick)
        self.assertEqual([s.round_tag for s in result.stripes], [0, 1])
        self.assertEqual([e.kind for e in result.lock_events], ["initial"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
