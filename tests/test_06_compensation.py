"""Drift compensation: add/delete only inside designated idle groups."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stripe_receiver import (  # noqa: E402
    ReceiverConfig,
    Receiver,
    DriftCompensator,
    Scenario,
    data as data_symbol,
    idle as idle_symbol,
)


class EndToEndCompensationTests(unittest.TestCase):
    def setUp(self):
        self.channels = ("A", "B", "C")
        self.cfg = ReceiverConfig(
            channels=self.channels,
            modulus=8,
            marker_period=16,
            buffer_depth=16,
            symbol_tick=1,
            max_compensation=2,
            compensable_groups=frozenset({0}),  # only group 0 is compensable
        )
        # Nominal A: interval 16.  Fast B: 15 (-1 tick -> delete one idle).
        # Slow C: 17 (+1 tick -> add one idle).  Drift stays inside the skew
        # window for rounds 0..3 (max spread 6 < 8 = T/2).
        self.periods = {"A": 16, "B": 15, "C": 17}
        scenario = Scenario(self.channels)
        for r in (0, 1, 2, 3, 4):  # round 4 closes the interval of stripe 3
            for ci, ch in enumerate(self.channels):
                scenario.add_round(
                    ch,
                    r,
                    modulus=8,
                    marker_tick=r * self.periods[ch],
                    data_payloads=100 * r + ci,
                    idle_len=4,
                    idle_group=0,
                    extra_idle_groups={1: 2},  # non-designated idle group
                )
        self.result = Receiver(self.cfg).run(scenario.channel_inputs())

    def test_fast_channel_deletes_slow_channel_adds(self):
        result = self.result
        self.assertEqual(result.invalid_intervals, ())
        self.assertIsNone(result.first_loss)
        # Rounds 0..3 are emitted; round 4 fails the cumulative skew window
        # at the boundary (spread 8, strict half-period 8) and is not a stripe.
        self.assertEqual([s.round_seq for s in result.stripes], [0, 1, 2, 3])

        deletes = [a for a in result.compensation if a.operation == "delete"]
        adds = [a for a in result.compensation if a.operation == "add"]
        self.assertEqual(len(deletes), 4)
        self.assertEqual(len(adds), 4)

        self.assertTrue({a.channel for a in deletes} == {"B"})
        self.assertTrue(all(a.group == 0 and a.count == 1 and a.drift_ticks == -1
                            for a in deletes))
        self.assertTrue({a.channel for a in adds} == {"C"})
        self.assertTrue(all(a.group == 0 and a.count == 1 and a.drift_ticks == 1
                            for a in adds))
        # The structural rule: every compensation action targets a designated
        # idle group only.
        self.assertTrue(all(a.group in self.cfg.compensable_groups
                            for a in result.compensation))

        # Per-stripe timing and idle-group accounting.
        for stripe in result.stripes:
            details = stripe.channels
            self.assertEqual(details["A"].marker_interval, 16)
            self.assertEqual(details["A"].compensation, ())
            self.assertEqual(details["B"].marker_interval, 15)
            self.assertEqual(details["C"].marker_interval, 17)
            for ch in self.channels:
                # Group 0 has 4 received idles; group 1 has 2 and must be
                # reported unchanged (compensation never touches it).
                self.assertEqual(details[ch].idle_group_counts, {0: 4, 1: 2})
            b_actions = [a for a in details["B"].compensation if a.operation == "delete"]
            c_actions = [a for a in details["C"].compensation if a.operation == "add"]
            self.assertEqual(len(b_actions), 1)
            self.assertEqual(len(c_actions), 1)
            # Stripe data is exactly the data symbols, unaffected by idle ops.
            self.assertEqual(tuple(stripe.interleaved),
                             (100 * stripe.round_seq,
                              100 * stripe.round_seq + 1,
                              100 * stripe.round_seq + 2))

    def test_input_streams_are_not_mutated(self):
        # Compensation is a receiver-side decision; the original scheduled
        # symbols remain intact, including every non-designated group-1 idle.
        total_group1 = 0
        total_group0 = 0
        for stripe in self.result.stripes:
            for ch in self.channels:
                total_group1 += stripe.channels[ch].idle_group_counts.get(1, 0)
                total_group0 += stripe.channels[ch].idle_group_counts.get(0, 0)
        # 4 stripes * 3 channels * (4 group0 + 2 group1)
        self.assertEqual(total_group0, 4 * 3 * 4)
        self.assertEqual(total_group1, 4 * 3 * 2)


class CompensatorUnitTests(unittest.TestCase):
    def setUp(self):
        self.comp = DriftCompensator()
        self.cfg = ReceiverConfig(
            channels=("A",), marker_period=10, symbol_tick=1,
            max_compensation=2, compensable_groups=frozenset({0}),
        )

    def test_delete_bounded_by_available_designated_idles(self):
        segment = [data_symbol(1), idle_symbol(0), idle_symbol(0)]
        actions = self.comp.evaluate(
            channel="A", round_seq=0, round_tag=0, segment=segment,
            interval=1, decision_tick=99, cfg=self.cfg,  # drift -9 -> wants 9
        )
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0].operation, "delete")
        self.assertEqual(actions[0].group, 0)
        self.assertEqual(actions[0].count, 2)  # only two designated idles exist

    def test_add_bounded_by_max_compensation(self):
        segment = [idle_symbol(0), idle_symbol(0), idle_symbol(0),
                   idle_symbol(0), idle_symbol(0)]
        actions = self.comp.evaluate(
            channel="A", round_seq=0, round_tag=0, segment=segment,
            interval=110, decision_tick=99, cfg=self.cfg,  # drift +100
        )
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0].operation, "add")
        self.assertEqual(actions[0].count, 2)  # max_compensation cap

    def test_no_designated_group_means_no_action(self):
        segment = [idle_symbol(1), idle_symbol(1)]
        actions = self.comp.evaluate(
            channel="A", round_seq=0, round_tag=0, segment=segment,
            interval=1, decision_tick=0, cfg=self.cfg,
        )
        self.assertEqual(actions, ())

    def test_small_drift_below_one_symbol_tick_no_action(self):
        cfg = ReceiverConfig(
            channels=("A",), marker_period=10, symbol_tick=2,
            max_compensation=2, compensable_groups=frozenset({0}),
        )
        segment = [idle_symbol(0)]
        actions = self.comp.evaluate(
            channel="A", round_seq=0, round_tag=0, segment=segment,
            interval=11, decision_tick=0, cfg=cfg,  # drift +1 < symbol_tick 2
        )
        self.assertEqual(actions, ())

    def test_zero_drift_and_missing_interval_no_action(self):
        segment = [idle_symbol(0)]
        self.assertEqual(self.comp.evaluate(
            channel="A", round_seq=0, round_tag=0, segment=segment,
            interval=10, decision_tick=0, cfg=self.cfg), ())
        self.assertEqual(self.comp.evaluate(
            channel="A", round_seq=0, round_tag=0, segment=segment,
            interval=None, decision_tick=0, cfg=self.cfg), ())


if __name__ == "__main__":
    unittest.main(verbosity=2)
