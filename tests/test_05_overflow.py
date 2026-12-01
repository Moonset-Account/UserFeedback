"""Buffer overflow ends the valid interval; recovery uses two common rounds."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stripe_receiver import (  # noqa: E402
    ReceiverConfig,
    Receiver,
    Scenario,
    data as data_symbol,
)


CHANNELS = ("A", "B", "C")


class OverflowRelockTests(unittest.TestCase):
    def test_burst_overflow_then_two_round_relock(self):
        cfg = ReceiverConfig(
            channels=CHANNELS, modulus=4, marker_period=16, buffer_depth=4,
        )
        scenario = Scenario(CHANNELS)

        # Good locked epoch rounds 0..2 (small lane skew 0/1/2).
        for r in (0, 1, 2):
            for ci, ch in enumerate(CHANNELS):
                scenario.add_round(
                    ch, r, modulus=4,
                    marker_tick=r * 16 + ci,
                    data_payloads=100 * r + ci,
                    idle_len=3,
                )

        # Seven symbols hit A at the same tick; FIFO depth is 4 -> 3 dropped.
        burst_tick = 45
        scenario.burst("A", burst_tick, [data_symbol(900 + k) for k in range(7)])

        # Recovery rounds 4 (tag 0) and 5 (tag 1): two consecutive common rounds.
        for r in (4, 5):
            for ci, ch in enumerate(CHANNELS):
                scenario.add_round(
                    ch, r, modulus=4,
                    marker_tick=r * 16 + ci,
                    data_payloads=100 * r + ci,
                    idle_len=3,
                )

        result = Receiver(cfg).run(scenario.channel_inputs())

        self.assertEqual(result.stats.overflow_events, 3)
        # The three overflowing symbols were rejected and never read.
        self.assertEqual(result.stats.symbols_read, result.stats.events_seen - 3)

        self.assertEqual([(e.kind, e.tick, e.round_tag, e.round_seq)
                          for e in result.lock_events],
                         [("initial", 2, 0, 0),
                          ("relock", 82, 1, 5)])

        loss = result.first_loss
        self.assertIsNotNone(loss)
        self.assertEqual(loss.reason, "buffer_overflow")
        self.assertEqual(loss.channel, "A")
        self.assertEqual(loss.tick, burst_tick)
        self.assertEqual(loss.occurrence_tick, burst_tick)
        self.assertEqual(loss.buffer_depth, 4)
        self.assertIn("depth 4 full", loss.detail)

        self.assertEqual(len(result.invalid_intervals), 1)
        iv = result.invalid_intervals[0]
        self.assertEqual(iv.reason, "buffer_overflow")
        self.assertEqual((iv.start_tick, iv.end_tick), (45, 82))
        self.assertEqual(iv.loss, loss)
        self.assertEqual((iv.relock_tick, iv.relock_round_tag), (82, 1))

        self.assertEqual([(s.round_tag, s.round_seq) for s in result.stripes],
                         [(0, 0), (1, 1), (2, 2), (1, 5)])
        self.assertEqual(
            [list(s.interleaved) for s in result.stripes],
            [[0, 1, 2], [100, 101, 102], [200, 201, 202], [500, 501, 502]],
        )

    def test_depth_one_two_symbols_same_tick_overflows_once(self):
        cfg = ReceiverConfig(
            channels=("A", "B"), modulus=8, marker_period=8, buffer_depth=1,
        )
        scenario = Scenario(("A", "B"))
        for r in (0, 1):
            for ci, ch in enumerate(("A", "B")):
                scenario.add_round(
                    ch, r, modulus=8, marker_tick=r * 8 + ci,
                    data_payloads=r * 10 + ci, idle_len=2,
                )
        # Quiet tick after round 1's segment; two A symbols arrive together.
        scenario.burst("A", 20, [data_symbol(7), data_symbol(8)])

        result = Receiver(cfg).run(scenario.channel_inputs())

        self.assertEqual(result.stats.overflow_events, 1)
        self.assertEqual(result.first_loss.reason, "buffer_overflow")
        self.assertEqual(result.first_loss.channel, "A")
        self.assertEqual(result.first_loss.tick, 20)
        self.assertEqual(len(result.invalid_intervals), 1)
        self.assertEqual(result.invalid_intervals[0].start_tick, 20)
        self.assertIsNone(result.invalid_intervals[0].end_tick)
        # Pre-overflow stripes remain valid.
        self.assertEqual([s.round_seq for s in result.stripes], [0, 1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
