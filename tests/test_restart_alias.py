"""Restart generations, downtime gaps, and the alias table across a rename."""

from __future__ import annotations

import unittest

from _helpers import (
    MODULUS,
    Generation,
    LinkReport,
    MergeInputError,
    Packet,
    decisions,
    merge_probe_groups,
    packets,
    single_group,
)


class RestartTests(unittest.TestCase):
    def test_two_generations_count_separately(self):
        # gen1 watermark 100, gen2 watermark 200 with 97 periods of downtime.
        group = single_group(
            [
                LinkReport("A", packets(0, 1), live_from=100, live_until=102,
                           completeness="complete"),
                LinkReport("B", packets(0, 1, 2, 3), live_from=200, live_until=203,
                           completeness="complete"),
            ],
            [Generation(1, 100), Generation(2, 200, 97)],
        )
        result = merge_probe_groups([group], interval=(100, 204))
        gm = result.group("probe")
        table = decisions(gm)
        self.assertEqual(table[100], "received")
        self.assertEqual(table[102], "lost")  # A was observing it, complete, settled
        self.assertEqual(table[200], "received")
        # downtime range 103..199 is not expected at all
        self.assertNotIn(150, table)
        self.assertEqual(gm.gaps, ((103, 200),))
        self.assertEqual(gm.stats.expected, 7)

    def test_single_record_spanning_restart_uses_ordering(self):
        # One reporter keeps recording across the reboot: seq 3,4 belong to
        # epoch 1, then the counter restarts at 0,1 for epoch 2.  The record
        # order alone (a period never repeats) disambiguates it.
        group = single_group(
            [
                LinkReport(
                    "A",
                    (Packet(3, 1.0), Packet(4, 2.0), Packet(0, 3.0), Packet(1, 4.0)),
                    live_from=103,
                    live_until=201,
                    completeness="truncated",
                ),
            ],
            [Generation(1, 100), Generation(2, 200, 95)],
        )
        result = merge_probe_groups([group], interval=(100, 202))
        copies = [(c.period, c.boot_epoch) for c in result.group("probe").copies]
        self.assertEqual(copies, [(103, 1), (104, 1), (200, 2), (201, 2)])

    def test_restart_without_wrap_uses_new_watermark(self):
        group = single_group(
            [
                LinkReport(
                    "A",
                    (Packet(5, 1.0), Packet(6, 2.0), Packet(0, 3.0), Packet(1, 4.0)),
                    live_from=105,
                    live_until=202,
                    completeness="truncated",
                ),
            ],
            [Generation(1, 100), Generation(2, 200, 93)],
        )
        result = merge_probe_groups([group], interval=(100, 204))
        statuses = decisions(result.group("probe"))
        self.assertEqual(statuses[105], "received")
        self.assertEqual(statuses[200], "received")

    def test_declared_downtime_must_leave_room(self):
        group = single_group(
            [
                LinkReport("A", packets(0), live_from=100, live_until=100),
            ],
            [Generation(1, 100), Generation(2, 110, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 111))

    def test_first_generation_cannot_declare_downtime(self):
        group = single_group(
            [
                LinkReport("A", packets(0), live_from=100, live_until=100),
            ],
            [Generation(1, 100, 5)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_watermarks_must_increase_with_epoch(self):
        group = single_group(
            [
                LinkReport("A", packets(0), live_from=100, live_until=100),
            ],
            [Generation(1, 200), Generation(2, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_copy_inside_downtime_is_rejected(self):
        # seq 5 for gen2 would land inside the declared downtime 103..199
        group = single_group(
            [
                LinkReport("A", (Packet(95, 1.0),), live_from=195, live_until=195,
                           completeness="truncated"),
            ],
            [Generation(1, 100), Generation(2, 200, 97)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 204))


class AliasTests(unittest.TestCase):
    def test_alias_links_reports_as_consecutive_segments(self):
        # The renamed reporter: before the restart it was "node-7", after the
        # restart it is "node-7b", and the alias table says they are one device.
        group = single_group(
            [
                LinkReport("node-7", packets(0, 1, 2), live_from=100,
                           live_until=102, completeness="complete"),
                LinkReport("node-7b", packets(0, 1, 2, 3), live_from=200,
                           live_until=203, completeness="complete"),
            ],
            [Generation(1, 100), Generation(2, 200, 97)],
        )
        result = merge_probe_groups(
            [group], interval=(100, 204), aliases={"node-7": "node-7b"}
        )
        gm = result.group("probe")
        self.assertEqual(gm.stats.received, 7)
        self.assertEqual(gm.stats.lost, 0)
        # both copies are attributed to the canonical owner
        self.assertEqual({c.link for c in gm.copies}, {"node-7b"})
        self.assertEqual(
            {c.report_link for c in gm.copies}, {"node-7", "node-7b"}
        )
        self.assertTrue(any("alias of 'node-7b'" in note for note in result.notes))

    def test_alias_chain_is_followed(self):
        group = single_group(
            [
                LinkReport("old", packets(0, 1), live_from=100, live_until=101,
                           completeness="complete"),
            ],
            [Generation(1, 100)],
        )
        result = merge_probe_groups(
            [group], interval=(100, 102),
            aliases={"old": "middle", "middle": "new"},
        )
        self.assertEqual(result.group("probe").copies[0].link, "new")

    def test_alias_cycle_is_rejected(self):
        group = single_group(
            [
                LinkReport("a", packets(0), live_from=100, live_until=100),
            ],
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101), aliases={"a": "b", "b": "a"})

    def test_sender_identity_must_match_alias_owner(self):
        group = single_group(
            [
                LinkReport(
                    "node-7",
                    (Packet(0, 0.0, sender_id="node-7-old"),),
                    live_from=100,
                    live_until=100,
                    completeness="complete",
                ),
            ],
            [Generation(1, 100)],
        )
        # mapping node-7-old -> other makes the packet disagree with its record
        with self.assertRaises(MergeInputError):
            merge_probe_groups(
                [group], interval=(100, 101), aliases={"node-7-old": "other"}
            )


if __name__ == "__main__":
    unittest.main()
