"""Validation and construction-error behaviour.

These tests pin down which malformed inputs are rejected and which are
downgraded to a note, so the merge never silently invents evidence.
"""

from __future__ import annotations

import unittest

from _helpers import (
    MODULUS,
    Generation,
    LinkReport,
    MergeInputError,
    Packet,
    ProbeGroup,
    merge_probe_groups,
    packets,
    single_group,
    single_link,
)


class ValidationTests(unittest.TestCase):
    def test_no_generations(self):
        group = ProbeGroup("g", (), (LinkReport("A", packets(0), live_from=100,
                                                live_until=100),))
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_no_links(self):
        group = ProbeGroup("g", (Generation(1, 100),), ())
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_empty_group_name(self):
        group = ProbeGroup("", (Generation(1, 100),),
                           (LinkReport("A", packets(0), live_from=100, live_until=100),))
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_duplicate_link_report(self):
        group = single_group(
            [
                LinkReport("A", packets(0), live_from=100, live_until=100),
                LinkReport("A", packets(1), live_from=101, live_until=101),
            ],
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 102))

    def test_duplicate_generation(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=100, live_until=100),
            [Generation(1, 100), Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_silent_record_without_bounds_strict_raises(self):
        group = single_link(LinkReport("A", (), completeness="complete"),
                            [Generation(1, 100)])
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_silent_record_without_bounds_lax_ignores_it(self):
        group = single_link(LinkReport("A", (), completeness="complete"),
                            [Generation(1, 100)])
        result = merge_probe_groups([group], interval=(100, 101), strict=False)
        stats = result.group("probe").stats
        self.assertEqual(stats.pending, 1)
        self.assertEqual(stats.lost, 0)
        self.assertTrue(any("no packets" in note for note in result.notes))

    def test_silent_record_with_bounds_is_a_valid_witness(self):
        group = single_link(
            LinkReport("A", (), live_from=100, live_until=101, completeness="complete"),
            [Generation(1, 100)],
        )
        result = merge_probe_groups([group], interval=(100, 102))
        stats = result.group("probe").stats
        self.assertEqual(stats.lost, 2)
        self.assertEqual(result.group("probe").trace(100)["witnesses"], ["A"])

    def test_live_until_before_a_copy_raises(self):
        group = single_link(
            LinkReport("A", (Packet(5, 1.0),), live_from=100, live_until=103),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 110))

    def test_live_from_after_live_until_raises(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=105, live_until=103),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 110))

    def test_bad_completeness_raises(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=100, live_until=100,
                       completeness="partial"),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_negative_lateness_raises(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=100, live_until=100),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101), lateness=-1)

    def test_both_cutoff_and_lateness_raises(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=100, live_until=100,
                       history_cutoff=101, lateness=0),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_unknown_tagged_epoch_raises(self):
        group = single_link(
            LinkReport("A", (Packet(0, 0.0, boot_epoch=9),), live_from=100,
                       live_until=100),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))

    def test_ambiguous_placement_raises(self):
        # seq 100 fits epoch 1 at period 200 and epoch 2 at period 350, and the
        # record declares no liveness, so nothing can disambiguate it.
        group = single_link(
            LinkReport("A", (Packet(100, 0.0),), live_from=200, live_until=400),
            [Generation(1, 100), Generation(2, 250)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 401))

    def test_ambiguity_is_resolved_by_tag(self):
        group = single_link(
            LinkReport("A", (Packet(100, 0.0, boot_epoch=2),), live_from=250,
                       live_until=400),
            [Generation(1, 100), Generation(2, 250)],
        )
        result = merge_probe_groups([group], interval=(100, 401))
        # the tagged copy sits at logical period 350 (epoch 2 watermark 250)
        self.assertEqual(result.group("probe").copies[0].period, 350)

    def test_ambiguity_is_resolved_by_live_span(self):
        group = single_link(
            LinkReport("A", (Packet(100, 0.0),), live_from=350, live_until=350),
            [Generation(1, 100), Generation(2, 250)],
        )
        # 100 could be 200 (epoch 1) or 350 (epoch 2); only 350 is inside the
        # record's liveness, so the span resolves it
        result = merge_probe_groups([group], interval=(100, 401))
        self.assertEqual(result.group("probe").copies[0].period, 350)

    def test_interval_shorter_than_a_lap_requirement(self):
        group = single_link(
            LinkReport("A", packets(0), live_from=0, live_until=0),
            [Generation(1, 0)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(0, MODULUS + 2))

    def test_non_integer_interval_raises(self):
        with self.assertRaises(MergeInputError):
            merge_probe_groups([], interval=(0.5, 2))

    def test_bad_period_seq_type_raises(self):
        group = single_link(
            LinkReport("A", (Packet("not-a-number", 0.0),), live_from=100,
                       live_until=100),
            [Generation(1, 100)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))


if __name__ == "__main__":
    unittest.main()
