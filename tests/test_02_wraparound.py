"""Marker-number rollover (modulus wrap) and the combined wrap+late case."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stripe_receiver import (  # noqa: E402
    ReceiverConfig,
    Receiver,
    TagUnwrapper,
    standard_stripe_scenario,
)


class TagUnwrapperTests(unittest.TestCase):
    def test_wrap_sequence_mod4(self):
        u = TagUnwrapper(4)
        self.assertEqual([u.unwrap(t) for t in (2, 3, 0, 1, 2)], [2, 3, 4, 5, 6])

    def test_same_tag_after_full_cycle(self):
        u = TagUnwrapper(8)
        self.assertEqual(u.unwrap(7), 7)
        self.assertEqual(u.unwrap(0), 8)
        self.assertEqual(u.unwrap(7), 15)


class WraparoundTests(unittest.TestCase):
    def test_two_round_number_wrap_is_tracked_across_boundary(self):
        # Modulus 4: consecutive rounds 3 (tag 3) and 4 (tag 0) are the
        # mandated "two-round wraparound".  Stream starts at round 2 so the
        # receiver also sees tag 2 before the wrap.
        channels = ("A", "B", "C")
        cfg = ReceiverConfig(channels=channels, modulus=4, marker_period=8, buffer_depth=8)
        scenario = standard_stripe_scenario(
            channels,
            rounds=(2, 3, 4, 5, 6),
            modulus=4,
            period=8,
            skews={"A": 0, "B": 0, "C": 1},
        )
        result = Receiver(cfg).run(scenario.channel_inputs())

        self.assertEqual(result.loss_events, ())
        self.assertIsNone(result.first_loss)
        self.assertEqual(result.invalid_intervals, ())
        self.assertEqual([e.kind for e in result.lock_events], ["initial"])

        tags = [s.round_tag for s in result.stripes]
        seqs = [s.round_seq for s in result.stripes]
        self.assertEqual(tags, [2, 3, 0, 1, 2])
        self.assertEqual(seqs, [2, 3, 4, 5, 6])
        # The wrap pair itself: stripe for round 3 tag 3 then round 4 tag 0.
        wrap_pair = result.stripes[1:3]
        self.assertEqual([s.round_tag for s in wrap_pair], [3, 0])
        self.assertEqual([s.round_seq for s in wrap_pair], [3, 4])

        expected = [
            200, 210, 220,
            300, 310, 320,
            400, 410, 420,
            500, 510, 520,
            600, 610, 620,
        ]
        self.assertEqual(list(result.interleaved_data), expected)
        # Every stripe keeps the same channel arrangement across the wrap.
        for stripe in result.stripes:
            self.assertEqual(stripe.order, channels)
            self.assertEqual(tuple(stripe.interleaved),
                             tuple(100 * stripe.round_seq + 10 * i for i in range(3)))

    def test_wrap_and_one_beat_late_channel_together(self):
        # The task's two required verification conditions in one scenario:
        # modulus-4 wrap AND channel D delivering every marker one tick late.
        channels = ("A", "B", "C", "D")
        cfg = ReceiverConfig(channels=channels, modulus=4, marker_period=8, buffer_depth=16)
        scenario = standard_stripe_scenario(
            channels,
            rounds=(2, 3, 4, 5, 6),
            modulus=4,
            period=8,
            skews={"A": 0, "B": 0, "C": 0, "D": 1},
        )
        result = Receiver(cfg).run(scenario.channel_inputs())

        self.assertEqual(result.invalid_intervals, ())
        self.assertIsNone(result.first_loss)
        self.assertEqual(len(result.stripes), 5)
        self.assertEqual([s.round_tag for s in result.stripes], [2, 3, 0, 1, 2])
        self.assertEqual([s.round_seq for s in result.stripes], [2, 3, 4, 5, 6])

        lock = result.lock_events[0]
        self.assertEqual(lock.kind, "initial")
        self.assertEqual(lock.spread, 1)
        self.assertTrue(2 * lock.spread < cfg.marker_period)  # 2 < 8

        for stripe in result.stripes:
            ticks = stripe.marker_arrival_ticks
            self.assertEqual(ticks["D"], ticks["A"] + 1,
                             "channel D must remain exactly one beat late")
            self.assertEqual(stripe.spread, 1)
            self.assertEqual(
                tuple(stripe.interleaved),
                tuple(100 * stripe.round_seq + 10 * i for i in range(4)),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
