"""Receiver read beat (cadence/phase) and FIFO depth interaction."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stripe_receiver import ReceiverConfig, Receiver, Scenario  # noqa: E402


class ReadBeatTests(unittest.TestCase):
    def test_read_period_two_defers_consumption_of_off_beat_marker(self):
        channels = ("A", "B")
        cfg = ReceiverConfig(
            channels=channels,
            modulus=8,
            marker_period=16,
            buffer_depth=16,
            read_period=2,
            read_phase=0,
        )
        scenario = Scenario(channels)
        # Symbols are spaced two ticks apart so arrival rate matches the read
        # beat (one pop per channel every two ticks).  A's markers sit on even
        # ticks (consumed at their arrival beat); B's markers sit one tick late
        # on odd ticks and are only consumed at the next even read beat.
        for r in (0, 1, 2):
            scenario.add_round(
                "A", r, modulus=8,
                marker_tick=r * 16,
                data_payloads=r * 10,
                idle_len=3, step=2,
            )
            scenario.add_round(
                "B", r, modulus=8,
                marker_tick=r * 16 + 1,
                data_payloads=r * 10 + 1,
                idle_len=3, step=2,
            )

        result = Receiver(cfg).run(scenario.channel_inputs())

        # A's round-0 marker arrives at t=0 and is read at t=0; B's arrives at
        # t=1 and waits for the t=2 read beat, so initial lock is declared at 2.
        self.assertEqual(len(result.lock_events), 1)
        lock = result.lock_events[0]
        self.assertEqual(lock.tick, 2)
        self.assertEqual(lock.marker_ticks, {"A": 0, "B": 1})
        self.assertEqual(lock.spread, 1)

        # Every generated symbol is drained by the horizon (no backlog loss).
        self.assertEqual(result.stats.symbols_read, result.stats.events_seen)
        self.assertEqual(result.stats.overflow_events, 0)
        self.assertGreater(result.stats.empty_read_beats, 0)  # gaps between rounds

        self.assertEqual([s.round_tag for s in result.stripes], [0, 1, 2])
        self.assertEqual([list(s.interleaved) for s in result.stripes],
                         [[0, 1], [10, 11], [20, 21]])
        # Data-ready emission is also paced by the read beat: stripe 0's B data
        # arrives at tick 3 and is read at t=4, when the stripe completes.
        self.assertEqual(result.stripes[0].data_ready_tick, 4)

    def test_read_phase_shifts_read_grid(self):
        # read_phase=1 with period=2 -> reads at ticks 1,3,5,...; a marker
        # arriving at tick 0 waits until tick 1.
        channels = ("A",)
        cfg = ReceiverConfig(
            channels=channels, modulus=8, marker_period=8,
            buffer_depth=4, read_period=2, read_phase=1,
        )
        scenario = Scenario(channels)
        scenario.add_round("A", 0, modulus=8, marker_tick=0,
                           data_payloads=42, idle_len=0, step=1)
        result = Receiver(cfg).run(scenario.channel_inputs())
        # Single channel: the round-0 match is its marker; it is consumed at
        # the first phase-shifted read beat t=1.  The data symbol queued behind
        # it is consumed at the next read beat t=3.
        self.assertEqual(result.lock_events[0].tick, 1)
        self.assertEqual(result.stripes[0].data_ready_tick, 3)
        self.assertEqual(result.stats.symbols_read, result.stats.events_seen)


if __name__ == "__main__":
    unittest.main(verbosity=2)
