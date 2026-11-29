"""Basic counting: expected / received / lost / pending on one observation window."""

from __future__ import annotations

import unittest

from _helpers import (
    Generation,
    LinkReport,
    MergeInputError,
    Packet,
    ProbeGroup,
    decisions,
    merge_probe_groups,
    packets,
    single_group,
    single_link,
)


class BasicCountingTests(unittest.TestCase):
    def test_interval_is_half_open(self):
        group = single_link(
            LinkReport(
                "A",
                packets(0, 1, 2, 3),
                live_from=100,
                live_until=103,
                completeness="complete",
            ),
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 104))
        stats = result.group("probe").stats
        self.assertEqual(stats.expected, 4)
        self.assertEqual(stats.received, 4)
        self.assertEqual(stats.lost, 0)
        self.assertEqual(stats.pending, 0)
        self.assertEqual((stats.counted_from, stats.counted_until), (100, 104))
        # period 104 is outside the window and must not exist
        with self.assertRaises(KeyError):
            result.group("probe").trace(104)

    def test_complete_record_makes_missing_periods_lost(self):
        group = single_link(
            LinkReport(
                "A",
                packets(0, 1, 2, 3, 6, 7, 8, 9),
                live_from=100,
                live_until=109,
                completeness="complete",
            ),
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 110))
        stats = result.group("probe").stats
        self.assertEqual(stats.as_dict()["received"], 8)
        self.assertEqual(stats.as_dict()["lost"], 2)
        self.assertEqual(stats.as_dict()["pending"], 0)
        table = decisions(result.group("probe"))
        self.assertEqual(table[104], "lost")
        self.assertEqual(table[105], "lost")
        # the audit record names the witnessing link
        self.assertEqual(result.group("probe").trace(104)["witnesses"], ["A"])

    def test_truncated_record_never_asserts_loss(self):
        group = single_link(
            LinkReport(
                "A",
                packets(0, 1, 4, 5),
                live_from=100,
                live_until=105,
                completeness="truncated",
            ),
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 106))
        stats = result.group("probe").stats
        self.assertEqual(stats.as_dict()["received"], 4)
        self.assertEqual(stats.as_dict()["lost"], 0)
        self.assertEqual(stats.as_dict()["pending"], 2)
        self.assertIn("holes", result.group("probe").trace(102)["reason"])

    def test_pending_is_the_default_for_short_horizon(self):
        group = single_link(
            LinkReport("A", packets(0, 1), live_from=100, live_until=101,
                       completeness="complete"),
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 110), lateness=8)
        stats = result.group("probe").stats
        # only periods 100 and 101 are settled; the rest cannot be final yet
        self.assertEqual(stats.as_dict()["received"], 2)
        self.assertEqual(stats.as_dict()["lost"], 0)
        self.assertEqual(stats.as_dict()["pending"], 8)
        self.assertEqual(stats.counted_from, 100)

    def test_settle_until_horizon_keeps_tail_pending(self):
        # Periods with a copy are always "received"; the horizon only limits
        # whether silence may be declared a loss.
        group = single_link(
            LinkReport(
                "A",
                packets(0, 1, 2),
                live_from=100,
                live_until=105,
                completeness="complete",
            ),
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 110), settle_until=103)
        table = decisions(result.group("probe"))
        self.assertEqual(table[102], "received")
        self.assertEqual(table[103], "pending")
        self.assertEqual(table[105], "pending")
        self.assertEqual(result.group("probe").stats.as_dict()["lost"], 0)

    def test_periods_before_first_watermark_are_not_expected(self):
        group = single_link(
            LinkReport("A", packets(0, 1), live_from=200, live_until=201,
                       completeness="complete"),
            [Generation(1, 200)],
        )
        result = merge_probe_groups([group], interval=(100, 202))
        stats = result.group("probe").stats
        self.assertEqual((stats.counted_from, stats.counted_until), (200, 202))
        self.assertEqual(stats.expected, 2)

    def test_interval_entirely_before_watermark_counts_nothing(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=200, live_until=200),
            [Generation(1, 200)],
        )
        result = merge_probe_groups([group], interval=(100, 150))
        stats = result.group("probe").stats
        self.assertEqual(stats.expected, 0)
        self.assertEqual(stats.counted_from, stats.counted_until)
        self.assertEqual(dict(result.group("probe").basis), {})

    def test_empty_interval_returns_no_groups(self):
        result = merge_probe_groups([], interval=(10, 10))
        self.assertEqual(result.groups, ())
        self.assertEqual(result.totals.expected, 0)

    def test_duplicate_group_name_rejected(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=100, live_until=100),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group, group], interval=(100, 101))

    def test_observation_interval_must_be_ordered(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=100, live_until=100),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(101, 100))

    def test_mapping_input_is_accepted(self):
        group = {
            "name": "mapped",
            "boot_generations": [{"boot_epoch": 1, "epoch_base": 100}],
            "links": [
                {
                    "link_id": "A",
                    "packets": [{"period_seq": 0, "t_mono": 0.0}],
                    "live_from": 100,
                    "live_until": 100,
                    "completeness": "complete",
                }
            ],
        }
        result = merge_probe_groups([group], interval=(100, 101))
        self.assertEqual(result.group("mapped").stats.received, 1)

    def test_string_period_seq_is_parsed(self):
        group = {
            "name": "strings",
            "boot_generations": [{"boot_epoch": 1, "epoch_base": 100}],
            "links": [
                {
                    "link_id": "A",
                    "packets": [{"period_seq": "0", "t_mono": 0.0}],
                    "live_from": 100,
                    "live_until": 100,
                    "completeness": "complete",
                }
            ],
        }
        result = merge_probe_groups([group], interval=(100, 101))
        self.assertEqual(result.group("strings").stats.received, 1)


if __name__ == "__main__":
    unittest.main()
