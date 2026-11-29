"""The anti-anticipation rule: an early-ended link cannot settle another's loss."""

from __future__ import annotations

import unittest

from _helpers import (
    Generation,
    LinkReport,
    decisions,
    merge_probe_groups,
    packets,
    reasons,
    single_group,
)


class EarlyWindowTests(unittest.TestCase):
    def test_early_ended_link_is_not_a_witness_past_its_end(self):
        # line-A stops at 103; line-B covers to 109 (missing 104/105) and is
        # settled through 105.  Periods 104/105 can be lost, but only line-B
        # may witness it.
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 2, 3), live_from=100,
                           live_until=103, completeness="complete"),
                LinkReport("line-B", packets(0, 1, 2, 3, 6, 7, 8, 9), live_from=100,
                           live_until=109, completeness="complete", history_cutoff=110),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 110))
        gm = result.group("probe")
        for period in (104, 105):
            record = gm.trace(period)
            self.assertEqual(record["decision"], "lost")
            self.assertEqual(record["witnesses"], ["line-B"])
            self.assertIn("line-A", record["early_ended_links"])

    def test_early_link_claiming_completeness_cannot_settle_survivor(self):
        # line-A ends early but claims completeness and a later horizon; line-B
        # is still live and unsettled past 106.  Those periods stay pending.
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 2, 3, 4, 5), live_from=100,
                           live_until=105, completeness="complete", history_cutoff=110),
                LinkReport("line-B", packets(0, 1, 2, 3, 4, 5), live_from=100,
                           live_until=105, completeness="complete", history_cutoff=106),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 110))
        table = decisions(result.group("probe"))
        self.assertEqual(table[106], "pending")
        self.assertEqual(table[109], "pending")
        self.assertIn("ended before", reasons(result.group("probe"))[106])

    def test_single_early_link_leaves_later_periods_pending(self):
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 2, 3), live_from=100,
                           live_until=103, completeness="complete"),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 110), lateness=0)
        table = decisions(result.group("probe"))
        self.assertEqual(table[102], "received")
        self.assertEqual(table[104], "pending")
        self.assertEqual(result.group("probe").stats.lost, 0)

    def test_every_observing_link_must_be_complete_for_loss(self):
        # line-B is truncated across the gap, so a copy-less period is pending
        # even though line-A is complete and settled.
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 4, 5), live_from=100,
                           live_until=105, completeness="complete"),
                LinkReport("line-B", packets(0, 1), live_from=100,
                           live_until=105, completeness="truncated"),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 106))
        table = decisions(result.group("probe"))
        self.assertEqual(table[102], "pending")
        self.assertEqual(table[103], "pending")
        self.assertIn("line-B", result.group("probe").trace(102)["truncated_links"])

    def test_started_later_link_does_not_block_loss(self):
        # line-B only starts at 104, so it cannot observe 102, and line-A's
        # complete settled silence there is enough to say "lost".
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 4, 5), live_from=100,
                           live_until=105, completeness="complete"),
                LinkReport("line-B", packets(4, 5), live_from=104,
                           live_until=105, completeness="complete"),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 106))
        table = decisions(result.group("probe"))
        self.assertEqual(table[102], "lost")
        self.assertEqual(table[103], "lost")
        self.assertIn("line-B", result.group("probe").trace(102)["not_started_links"])


if __name__ == "__main__":
    unittest.main()
