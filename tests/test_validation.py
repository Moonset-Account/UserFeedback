"""Input validation, malformed structures and boundary conditions."""

from __future__ import annotations

import unittest

from bidi_review import (
    InputError,
    IsolateSpan,
    ReviewStatus,
    render_visual,
    resolve_fragment,
    resolve_selection,
)

try:
    from ._helpers import make, single_field
except ImportError:
    from _helpers import make, single_field


class TestValidation(unittest.TestCase):
    def _good_kwargs(self, **overrides):
        kwargs = dict(
            text="abc",
            fields=("f", "f", "f"),
            levels=(0, 0, 0),
            cluster_starts=(0, 1, 2),
        )
        kwargs.update(overrides)
        return kwargs

    def test_field_length_mismatch_rejected(self):
        with self.assertRaises(InputError):
            render_visual(make("abc", [0, 0, 0], ["f", "f"]))

    def test_level_length_mismatch_rejected(self):
        with self.assertRaises(InputError):
            render_visual(
                make("abc", [0, 0], ["f", "f", "f"])
            )

    def test_negative_level_rejected(self):
        with self.assertRaises(InputError):
            render_visual(single_field("abc", [0, -1, 0]))

    def test_cluster_starts_must_start_at_zero(self):
        with self.assertRaises(InputError):
            render_visual(single_field("abc", [0, 0, 0], cluster_starts=(1, 2)))

    def test_cluster_starts_must_be_strictly_increasing(self):
        with self.assertRaises(InputError):
            render_visual(
                single_field("abc", [0, 0, 0], cluster_starts=(0, 1, 1))
            )

    def test_cluster_start_outside_text_rejected(self):
        with self.assertRaises(InputError):
            render_visual(
                single_field("abc", [0, 0, 0], cluster_starts=(0, 9))
            )

    def test_cluster_cannot_mix_levels(self):
        with self.assertRaises(InputError):
            render_visual(
                single_field("abc", [0, 1, 0], cluster_starts=(0, 1))
            )

    def test_cluster_cannot_mix_fields(self):
        with self.assertRaises(InputError):
            render_visual(
                make("abc", [0, 0, 0], ["p", "a", "p"], cluster_starts=(0, 1))
            )

    def test_empty_field_id_rejected(self):
        with self.assertRaises(InputError):
            render_visual(make("abc", [0, 0, 0], ["", "f", "f"]))

    def test_invalid_isolate_span_rejected(self):
        with self.assertRaises(InputError):
            render_visual(
                single_field("abcd", [0] * 4, isolates=(IsolateSpan(2, 2),))
            )
        with self.assertRaises(InputError):
            render_visual(
                single_field("abcd", [0] * 4, isolates=(IsolateSpan(-1, 2),))
            )
        with self.assertRaises(InputError):
            render_visual(
                single_field("abcd", [0] * 4, isolates=(IsolateSpan(1, 9),))
            )

    def test_partially_overlapping_isolates_rejected(self):
        with self.assertRaises(InputError):
            render_visual(
                single_field(
                    "abcdef",
                    [0] * 6,
                    isolates=(IsolateSpan(0, 3), IsolateSpan(2, 5)),
                )
            )

    def test_isolate_edge_must_align_with_cluster_boundary(self):
        # clusters are [0,2) and [2,3), so offset 1 sits *inside* a cluster;
        # an isolate starting there must be rejected.
        with self.assertRaises(InputError):
            render_visual(
                single_field(
                    "abc",
                    [0, 0, 0],
                    cluster_starts=(0, 2),
                    isolates=IsolateSpan(1, 3),
                )
            )
        with self.assertRaises(InputError):
            render_visual(
                single_field(
                    "abc",
                    [0, 0, 0],
                    cluster_starts=(0, 2),
                    isolates=IsolateSpan(0, 1),
                )
            )

    def test_nested_isolates_are_accepted(self):
        data = single_field(
            "abcdef",
            [1, 0, 0, 0, 0, 1],
            isolates=(
                IsolateSpan(1, 5, outer_level=1),
                IsolateSpan(2, 4, outer_level=0),
            ),
        )
        # must not raise
        line = render_visual(data)
        self.assertEqual(sorted(line.visual_text), sorted("abcdef"))

    def test_selection_outside_visual_line_rejected(self):
        data = single_field("abc", [0] * 3)
        with self.assertRaises(InputError):
            resolve_selection(data, 0, 9)
        with self.assertRaises(InputError):
            resolve_selection(data, -1, 2)

    def test_empty_fragment_rejected(self):
        data = single_field("abc", [0] * 3)
        with self.assertRaises(InputError):
            resolve_fragment(data, "")


class TestBoundariesAndInterleaving(unittest.TestCase):
    def test_single_character_document(self):
        data = single_field("a", [1])
        line = render_visual(data)
        self.assertEqual(line.visual_text, "a")
        result = resolve_selection(data, 0, 1)
        self.assertEqual(result.status, ReviewStatus.OK)
        self.assertEqual(
            (result.logical_ranges[0].start, result.logical_ranges[0].end),
            (0, 1),
        )

    def test_field_boundary_listed_once_per_visual_transition(self):
        data = make(
            "abcabc",
            [1, 1, 1, 1, 1, 1],  # full reversal -> visual c b a c b a
            ["p", "p", "p", "n", "n", "n"],
        )
        line = render_visual(data)
        self.assertEqual(line.visual_text, "cbacba")
        # in visual order the two fields still meet exactly once
        self.assertEqual(len(line.field_boundaries), 1)
        self.assertEqual(line.field_boundaries[0].visual_offset, 3)

    def test_interleaved_fields_in_rtl_line_suspend_at_each_crossing(self):
        # alternating provenance, all reversed together
        data = make(
            "abcd",
            [1, 1, 1, 1],
            ["p", "n", "p", "n"],
        )
        line = render_visual(data)
        self.assertEqual(line.visual_text, "dcba")
        result = resolve_selection(data, 0, 4)
        self.assertEqual(result.status, ReviewStatus.SUSPENDED_CROSS_FIELD)
        # three transitions between four alternating cells
        self.assertEqual(len(result.field_boundaries), 3)

    def test_ranges_of_one_field_split_by_another_are_both_reported(self):
        # L0 identity: p p n n p p ; select whole line is suspended; selecting
        # the two p-runs separately yields two distinct logical ranges
        data = make(
            "abcdef",
            [0] * 6,
            ["p", "p", "n", "n", "p", "p"],
        )
        first = resolve_selection(data, 0, 2)
        second = resolve_selection(data, 4, 6)
        self.assertEqual(first.status, ReviewStatus.OK)
        self.assertEqual(second.status, ReviewStatus.OK)
        self.assertEqual(
            (first.logical_ranges[0].start, first.logical_ranges[0].end),
            (0, 2),
        )
        self.assertEqual(
            (second.logical_ranges[0].start, second.logical_ranges[0].end),
            (4, 6),
        )

    def test_adjacent_logical_positions_merge_into_one_range(self):
        data = single_field("abcde", [1, 1, 0, 1, 1])
        # visual b a c e d ; select all -> logical positions 0..4 all touched
        result = resolve_selection(data, 0, 5)
        self.assertEqual(result.status, ReviewStatus.OK)
        self.assertEqual(len(result.logical_ranges), 1)
        self.assertEqual(
            (result.logical_ranges[0].start, result.logical_ranges[0].end),
            (0, 5),
        )


if __name__ == "__main__":
    unittest.main()
