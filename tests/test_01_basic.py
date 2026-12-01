"""Basic happy-path, configuration validation and interleaving tests."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stripe_receiver import (  # noqa: E402
    ChannelInput,
    Event,
    ReceiverConfig,
    Receiver,
    run_receiver,
    standard_stripe_scenario,
    marker,
)


class ConfigValidationTests(unittest.TestCase):
    def test_valid_config(self):
        cfg = ReceiverConfig(channels=("A", "B"), modulus=4, marker_period=10)
        self.assertEqual(cfg.timeout, 20)
        cfg2 = ReceiverConfig(channels=("A",), marker_period=4, marker_timeout=7)
        self.assertEqual(cfg2.timeout, 7)
        cfg3 = ReceiverConfig(channels=("A",), marker_timeout=None)
        self.assertEqual(cfg3.timeout, 32)  # default 2 * marker_period (16)

    def test_invalid_configs(self):
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=())
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A", "A"))
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), modulus=1)
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), marker_period=0)
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), buffer_depth=0)
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), read_period=0)
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), read_phase=2, read_period=2)
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), data_per_stripe=0)
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), symbol_tick=0)
        with self.assertRaises(ValueError):
            ReceiverConfig(channels=("A",), marker_timeout=3, marker_period=8)

    def test_event_tick_must_be_non_negative(self):
        with self.assertRaises(ValueError):
            Event(marker(0), tick=-1)

    def test_missing_and_extra_channel_inputs(self):
        cfg = ReceiverConfig(channels=("A", "B"))
        with self.assertRaises(ValueError):
            Receiver(cfg).run({"A": ChannelInput("A", [Event(marker(0), 0)])})
        cfg2 = ReceiverConfig(channels=("A",))
        extra = {
            "A": ChannelInput("A", [Event(marker(0), 0)]),
            "Z": ChannelInput("Z", [Event(marker(0), 0)]),
        }
        with self.assertRaises(ValueError):
            Receiver(cfg2).run(extra)


class NormalScenarioTests(unittest.TestCase):
    def test_standard_four_rounds_lock_and_stripes(self):
        channels = ("A", "B", "C")
        cfg = ReceiverConfig(channels=channels, modulus=8, marker_period=8, buffer_depth=8)
        scenario = standard_stripe_scenario(
            channels,
            rounds=(0, 1, 2, 3),
            modulus=8,
            period=8,
            skews={"A": 0, "B": 1, "C": 2},
        )
        result = run_receiver(cfg, scenario.channel_inputs())

        self.assertEqual([e.kind for e in result.lock_events], ["initial"])
        self.assertEqual(len(result.stripes), 4)
        self.assertEqual([s.round_tag for s in result.stripes], [0, 1, 2, 3])
        self.assertEqual([s.round_seq for s in result.stripes], [0, 1, 2, 3])

        expected_flat = [
            0, 10, 20,
            100, 110, 120,
            200, 210, 220,
            300, 310, 320,
        ]
        self.assertEqual(list(result.interleaved_data), expected_flat)
        for i, stripe in enumerate(result.stripes):
            self.assertEqual(stripe.order, channels)
            self.assertEqual(tuple(stripe.interleaved), tuple(expected_flat[3 * i:3 * i + 3]))
            self.assertEqual(stripe.spread, 2)
            self.assertEqual(stripe.marker_arrival_ticks,
                             {"A": i * 8, "B": i * 8 + 1, "C": i * 8 + 2})
            self.assertEqual(stripe.compensation, ())

        self.assertEqual(result.loss_events, ())
        self.assertIsNone(result.first_loss)
        self.assertEqual(result.invalid_intervals, ())
        self.assertEqual(result.compensation, ())
        self.assertEqual(result.stats.overflow_events, 0)
        self.assertEqual(result.stats.markers_seen, 12)
        # Every generated event was read exactly once (no burst, depth ample).
        self.assertEqual(result.stats.symbols_read, result.stats.events_seen)

    def test_two_data_symbols_per_stripe_round_robin_interleave(self):
        channels = ("A", "B", "C")
        cfg = ReceiverConfig(
            channels=channels, modulus=8, marker_period=8,
            buffer_depth=8, data_per_stripe=2,
        )
        scenario = standard_stripe_scenario(
            channels,
            rounds=(0, 1, 2),
            modulus=8,
            period=8,
            skews={"A": 0, "B": 0, "C": 0},
            data_per_stripe=2,
            idle_len=2,
        )
        result = Receiver(cfg).run(scenario.channel_inputs())

        self.assertEqual(len(result.stripes), 3)
        # Round-robin interleave: position k across channels, then k+1.
        self.assertEqual(
            list(result.stripes[0].interleaved),
            [0, 10, 20, 1, 11, 21],
        )
        self.assertEqual(
            list(result.stripes[1].interleaved),
            [100, 110, 120, 101, 111, 121],
        )
        self.assertEqual(
            list(result.interleaved_data),
            [0, 10, 20, 1, 11, 21,
             100, 110, 120, 101, 111, 121,
             200, 210, 220, 201, 211, 221],
        )
        self.assertEqual(tuple(result.stripes[0].data["A"]), (0, 1))
        self.assertEqual(tuple(result.stripes[0].data["B"]), (10, 11))
        self.assertEqual(tuple(result.stripes[0].data["C"]), (20, 21))
        self.assertEqual(result.invalid_intervals, ())


if __name__ == "__main__":
    unittest.main(verbosity=2)
