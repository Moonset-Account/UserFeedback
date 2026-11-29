"""Duplicated delivery over two links must count once."""

from __future__ import annotations

import unittest

from _helpers import (
    Generation,
    LinkReport,
    Packet,
    decisions,
    merge_probe_groups,
    packets,
    single_group,
)


class DualLinkDedupTests(unittest.TestCase):
    def test_same_period_on_both_links_counts_once(self):
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 2, 3), live_from=100,
                           live_until=103, completeness="complete"),
                LinkReport("line-B", packets(0, 1, 2, 3), live_from=100,
                           live_until=103, completeness="complete"),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 104))
        stats = result.group("probe").stats
        self.assertEqual(stats.received, 4)
        self.assertEqual(stats.expected, 4)  # four periods, eight wire copies
        # the audit record keeps both physical copies for review
        record = result.group("probe").trace(100)
        self.assertEqual(len(record["copies"]), 2)
        self.assertEqual({c["link"] for c in record["copies"]}, {"line-A", "line-B"})
        self.assertEqual(record["period_seq"], {"line-A": 0, "line-B": 0})

    def test_partial_overlap_counts_once_per_period(self):
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 2, 3, 4), live_from=100,
                           live_until=104, completeness="complete"),
                LinkReport("line-B", packets(2, 3, 4, 5, 6), live_from=100,
                           live_until=106, completeness="complete"),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 107))
        table = decisions(result.group("probe"))
        self.assertEqual(set(table.values()), {"received"})
        self.assertEqual(result.group("probe").stats.received, 7)

    def test_copies_at_different_receive_times_still_merge(self):
        group = single_group(
            [
                LinkReport(
                    "line-A",
                    (Packet(0, 10.0), Packet(1, 11.0)),
                    live_from=100, live_until=101, completeness="complete",
                ),
                LinkReport(
                    "line-B",
                    (Packet(0, 10.4), Packet(1, 11.7)),
                    live_from=100, live_until=101, completeness="complete",
                ),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 102))
        self.assertEqual(result.group("probe").stats.received, 2)
        # copies are ordered by receive time in the audit trail
        copies = result.group("probe").trace(100)["copies"]
        self.assertEqual(copies[0]["link"], "line-A")
        self.assertEqual(copies[1]["link"], "line-B")

    def test_duplicate_copy_inside_one_link_is_rejected(self):
        group = single_group(
            [
                LinkReport(
                    "line-A",
                    (Packet(0, 1.0), Packet(0, 2.0)),
                    live_from=100, live_until=100, completeness="complete",
                ),
            ],
            [Generation(1, 100)],
        )
        from _helpers import MergeInputError

        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_one_link_receives_other_misses(self):
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 3), live_from=100,
                           live_until=103, completeness="complete"),
                LinkReport("line-B", packets(0, 1, 2, 3), live_from=100,
                           live_until=103, completeness="complete"),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 104))
        stats = result.group("probe").stats
        self.assertEqual(stats.received, 4)
        self.assertEqual(stats.lost, 0)
        self.assertEqual(stats.pending, 0)


if __name__ == "__main__":
    unittest.main()
