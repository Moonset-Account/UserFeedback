"""Visual selection and screen-reader fragment -> logical field mapping."""

from __future__ import annotations

import unittest

from bidi_review import (
    IsolateSpan,
    ReviewStatus,
    resolve_fragment,
    resolve_selection,
    render_visual,
)

try:
    from ._helpers import make, single_field
except ImportError:
    from _helpers import make, single_field


class TestSelectionMapping(unittest.TestCase):
    def test_ltr_selection_maps_to_same_logical_range(self):
        data = make(
            "abcdef",
            [0] * 6,
            ["p"] * 2 + ["a"] * 2 + ["n"] * 2,
        )
        result = resolve_selection(data, 1, 4)
        self.assertEqual(result.status, ReviewStatus.SUSPENDED_CROSS_FIELD)
        self.assertEqual(len(result.field_boundaries), 1)
        self.assertEqual(result.field_boundaries[0].visual_offset, 2)

    def test_single_field_selection_returns_logical_range(self):
        data = make("abcdef", [0] * 6, ["p"] * 6)
        result = resolve_selection(data, 1, 4)
        self.assertEqual(result.status, ReviewStatus.OK)
        self.assertEqual(len(result.logical_ranges), 1)
        rng = result.logical_ranges[0]
        self.assertEqual((rng.field, rng.start, rng.end), ("p", 1, 4))

    def test_rtl_selection_maps_back_to_original_logical_characters(self):
        # all level 1: logical "abcde" -> visual "edcba"
        data = single_field("abcde", [1] * 5)
        line = render_visual(data)
        self.assertEqual(line.visual_text, "edcba")
        # visual pick of "dc" (visual offsets 1..3) must resolve to logical c,d
        result = resolve_selection(data, 1, 3)
        self.assertEqual(result.status, ReviewStatus.OK)
        rng = result.logical_ranges[0]
        self.assertEqual(data.text[rng.start:rng.end], "cd")

    def test_reversed_drag_direction_is_normalized(self):
        data = single_field("abcde", [0] * 5)
        result = resolve_selection(data, 4, 1)
        self.assertEqual((result.visual_start, result.visual_end), (1, 4))
        self.assertEqual(result.status, ReviewStatus.OK)

    def test_empty_selection_is_out_of_range(self):
        data = single_field("abc", [0] * 3)
        result = resolve_selection(data, 2, 2)
        self.assertEqual(result.status, ReviewStatus.OUT_OF_RANGE)
        self.assertEqual(result.logical_ranges, ())

    def test_full_line_touching_three_fields_reports_two_boundaries(self):
        data = make(
            "abcdef",
            [0] * 6,
            ["p", "p", "a", "a", "n", "n"],
        )
        result = resolve_selection(data, 0, 6)
        self.assertEqual(result.status, ReviewStatus.SUSPENDED_CROSS_FIELD)
        offsets = [b.visual_offset for b in result.field_boundaries]
        self.assertEqual(offsets, [2, 4])
        self.assertEqual(result.field_boundaries[0].left_field, "p")
        self.assertEqual(result.field_boundaries[0].right_field, "a")


class TestClusterSnapping(unittest.TestCase):
    def setUp(self):
        # clusters: [a + grave] (level 0, 2 code points), b (L1), c (L1)
        self.data = single_field(
            "àbc",
            [0, 0, 1, 1],
            cluster_starts=(0, 2, 3),
        )
        self.line = render_visual(self.data)
        # visual: a, grave, c, b
        self.assertEqual(self.line.visual_text, "àcb")

    def test_half_cluster_from_left_snaps_to_whole_cluster(self):
        # pick only the combining mark (visual offset 1) -> snap back to base
        result = resolve_selection(self.data, 1, 2)
        self.assertTrue(result.snapped)
        self.assertEqual((result.visual_start, result.visual_end), (0, 2))
        rng = result.logical_ranges[0]
        self.assertEqual((rng.start, rng.end), (0, 2))
        self.assertEqual((rng.cluster_start, rng.cluster_end), (0, 1))

    def test_half_cluster_from_right_snaps_forward(self):
        # pick base letter only (offset 0) -> expand to include combining mark
        result = resolve_selection(self.data, 0, 1)
        self.assertTrue(result.snapped)
        self.assertEqual((result.visual_end, 2), (2, 2))

    def test_cluster_aligned_selection_is_not_marked_snapped(self):
        result = resolve_selection(self.data, 0, 2)
        self.assertFalse(result.snapped)
        self.assertEqual(result.status, ReviewStatus.OK)

    def test_snapped_selection_crossing_field_is_suspended(self):
        data = make(
            "àbc",
            [0, 0, 0, 0],
            ["p", "p", "a", "a"],
            cluster_starts=(0, 2, 3),
        )
        # visual order is identity (all L0); picking just the combining mark
        # snaps to the whole base cluster, which is still inside field p
        inside = resolve_selection(data, 1, 2)
        self.assertEqual(inside.status, ReviewStatus.OK)
        # picking combining mark + first char of next field snaps cluster and
        # then crosses the field boundary at offset 2
        crossed = resolve_selection(data, 1, 3)
        self.assertEqual(crossed.status, ReviewStatus.SUSPENDED_CROSS_FIELD)
        self.assertTrue(crossed.snapped)
        self.assertEqual(crossed.field_boundaries[0].visual_offset, 2)


class TestIsolateSelection(unittest.TestCase):
    def test_selection_inside_isolate_resolves_to_inner_logical_chars(self):
        # root L1: a, ISO[b,c internal L0], d -> visual d, b, c, a
        data = single_field(
            "abcd",
            [1, 0, 0, 1],
            isolates=(IsolateSpan(1, 3, outer_level=1),),
        )
        line = render_visual(data)
        self.assertEqual(line.visual_text, "dbca")
        # visual offsets 1..3 are the isolate content "bc"
        result = resolve_selection(data, 1, 3)
        self.assertEqual(result.status, ReviewStatus.OK)
        rng = result.logical_ranges[0]
        self.assertEqual(data.text[rng.start:rng.end], "bc")
        self.assertEqual((rng.start, rng.end), (1, 3))

    def test_selection_spanning_isolate_and_neighbour_merges_logical_runs(self):
        # visual "dbca": pick d,b,c (visual 0..3) -> logical a? no:
        # cell mapping d->3, b->1, c->2 ; touched logical {1,2,3} -> range
        data = single_field(
            "abcd",
            [1, 0, 0, 1],
            isolates=(IsolateSpan(1, 3, outer_level=1),),
        )
        result = resolve_selection(data, 0, 3)
        self.assertEqual(result.status, ReviewStatus.OK)
        rng = result.logical_ranges[0]
        self.assertEqual((rng.start, rng.end), (1, 4))


class TestScreenReaderFragment(unittest.TestCase):
    def test_fragment_resolves_to_logical_range(self):
        data = single_field("abcde", [1] * 5)  # visual edcba
        result = resolve_fragment(data, "dc")
        self.assertEqual(result.status, ReviewStatus.OK)
        self.assertEqual(len(result.occurrences), 1)
        occ = result.occurrences[0]
        self.assertEqual((occ.visual_start, occ.visual_end), (1, 3))
        rng = occ.result.logical_ranges[0]
        self.assertEqual(data.text[rng.start:rng.end], "cd")

    def test_identical_text_from_different_fields_yields_separate_occurrences(self):
        # two fields both contribute the literal "ab"; visual is identity
        data = make(
            "abab",
            [0, 0, 0, 0],
            ["payee", "payee", "note", "note"],
        )
        result = resolve_fragment(data, "ab")
        self.assertEqual(len(result.occurrences), 2)
        fields = [
            occ.result.logical_ranges[0].field for occ in result.occurrences
        ]
        self.assertEqual(fields, ["payee", "note"])
        ranges = [
            (occ.result.logical_ranges[0].start, occ.result.logical_ranges[0].end)
            for occ in result.occurrences
        ]
        self.assertEqual(ranges, [(0, 2), (2, 4)])

    def test_fragment_crossing_field_boundary_is_suspended(self):
        data = make(
            "abcdef",
            [0] * 6,
            ["p", "p", "a", "a", "n", "n"],
        )
        result = resolve_fragment(data, "bcde")
        self.assertEqual(result.status, ReviewStatus.SUSPENDED_CROSS_FIELD)
        self.assertEqual(len(result.occurrences), 1)
        self.assertEqual(
            [b.visual_offset for b in result.occurrences[0].result.field_boundaries],
            [2, 4],
        )

    def test_unknown_fragment_has_no_occurrences(self):
        data = single_field("abc", [0] * 3)
        result = resolve_fragment(data, "zz")
        self.assertEqual(result.occurrences, ())
        self.assertEqual(result.status, ReviewStatus.OUT_OF_RANGE)

    def test_fragment_cutting_combining_cluster_is_snapped(self):
        data = single_field(
            "àbc",
            [0, 0, 1, 1],
            cluster_starts=(0, 2, 3),
        )
        # visual a, grave, c, b ; fragment "a" matches the base only and must
        # snap to include the combining mark
        result = resolve_fragment(data, "a")
        self.assertTrue(result.snapped)
        occ = result.occurrences[0]
        # the occurrence records the raw visual match [0,1) ...
        self.assertEqual((occ.visual_start, occ.visual_end), (0, 1))
        # ... while the resolved selection is snapped to the whole cluster
        self.assertEqual(
            (occ.result.visual_start, occ.result.visual_end), (0, 2)
        )
        self.assertEqual(
            occ.result.logical_ranges[0].start,
            0,
        )


if __name__ == "__main__":
    unittest.main()
