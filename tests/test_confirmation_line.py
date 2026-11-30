"""End-to-end security-desktop confirmation-line scenarios.

These tests tie the whole pipeline together on synthetic data: a single visual
row carrying payee, action and note text, including RTL runs, an isolate and
the same literal text contributed by two different source fields.
"""

from __future__ import annotations

import unittest

from bidi_review import (
    IsolateSpan,
    ReviewStatus,
    review,
    resolve_fragment,
    resolve_selection,
    render_visual,
)

try:
    from ._helpers import make
except ImportError:
    from _helpers import make


class TestConfirmationLine(unittest.TestCase):
    def test_payee_action_note_line_drag_copy_maps_to_original_chars(self):
        # Logical line:
        #   payee field: "abc" (L0)
        #   action field: "xy"  (RTL level 1)
        #   note field:   "m"   (L0)
        data = make(
            "abcxym",
            [0, 0, 0, 1, 1, 0],
            ["payee", "payee", "payee", "action", "action", "note"],
        )
        line = render_visual(data)
        # level-1 run "xy" reverses to "yx"; everything else stays
        self.assertEqual(line.visual_text, "abcyxm")

        # user drags across the action text visually ("yx")
        result = resolve_selection(data, 3, 5)
        self.assertEqual(result.status, ReviewStatus.OK)
        rng = result.logical_ranges[0]
        self.assertEqual(rng.field, "action")
        # the mapped logical slice must be the original authorized characters
        self.assertEqual(data.text[rng.start:rng.end], "xy")

        # dragging across payee->action boundary must be suspended
        crossed = resolve_selection(data, 2, 5)
        self.assertEqual(crossed.status, ReviewStatus.SUSPENDED_CROSS_FIELD)
        self.assertEqual(crossed.field_boundaries[0].visual_offset, 3)
        self.assertEqual(crossed.field_boundaries[0].left_field, "payee")
        self.assertEqual(crossed.field_boundaries[0].right_field, "action")

    def test_screen_reader_reads_isolated_payee_without_leaking_into_note(self):
        # payee contains an RTL isolate embedded in an LTR confirmation row
        # logical: "p" payee, isolate["ab" RTL] payee, "z" note
        data = make(
            "pabz",
            [0, 1, 1, 0],
            ["payee", "payee", "payee", "note"],
            isolates=(IsolateSpan(1, 3, outer_level=0),),
        )
        line = render_visual(data)
        # isolate reverses internally to "ba"; outer L0 keeps positions
        self.assertEqual(line.visual_text, "pbaz")

        frag = resolve_fragment(data, "ba")
        self.assertEqual(frag.status, ReviewStatus.OK)
        self.assertEqual(len(frag.occurrences), 1)
        rng = frag.occurrences[0].result.logical_ranges[0]
        self.assertEqual(rng.field, "payee")
        self.assertEqual(data.text[rng.start:rng.end], "ab")

    def test_same_word_from_two_fields_is_not_collapsed(self):
        # the literal "ok" appears once as payee text and once as note text;
        # a screen-reader query must return both, with distinct provenance
        data = make(
            "okok",
            [0, 0, 0, 0],
            ["payee", "payee", "note", "note"],
        )
        result = resolve_fragment(data, "ok")
        self.assertEqual(len(result.occurrences), 2)
        provenance = [
            (
                occ.result.logical_ranges[0].field,
                occ.result.logical_ranges[0].start,
                occ.result.logical_ranges[0].end,
            )
            for occ in result.occurrences
        ]
        self.assertEqual(
            provenance,
            [("payee", 0, 2), ("note", 2, 4)],
        )

    def test_nested_isolate_confirmation_text_round_trips(self):
        # outer RTL row with an LTR note isolate nested inside a payee isolate
        text = "abcdefgh"
        levels = [1, 1, 1, 0, 0, 1, 1, 0]
        fields = (
            ["payee"] * 6 + ["note"] * 2
        )
        data = make(
            text,
            levels,
            fields,
            isolates=(
                IsolateSpan(0, 6, outer_level=1),  # payee isolate
                IsolateSpan(3, 5, outer_level=1),  # nested LTR note-like part
            ),
        )
        bundle = review(data, fragment=data.text[:1])  # fragment "a"
        line = bundle.line
        self.assertEqual(sorted(line.visual_text), sorted(text))
        self.assertEqual(bundle.fragment is not None, True)
        # every visual cell carries an original logical index and field
        self.assertEqual(
            sorted(cell.logical_index for cell in line.cells),
            list(range(len(text))),
        )

    def test_combining_cluster_in_payee_cannot_be_split_by_copy(self):
        # 4 code points: a, combining grave, b, c ; clusters [a+grave], b, c
        data = make(
            "àbc",
            [1, 1, 1, 1],
            ["payee", "payee", "action", "action"],
            cluster_starts=(0, 2, 3),
        )
        line = render_visual(data)
        # all RTL reverses the three *clusters*: [c], [b], [a+grave].  A
        # cluster is an atomic unit, so its internal code-point order (base a
        # then combining grave) is preserved.  Visual code points: c, b, a, `.
        self.assertEqual(
            [ord(ch) for ch in line.visual_text],
            [ord("c"), ord("b"), ord("a"), 0x0300],
        )
        self.assertEqual(len(line.visual_text), 4)
        # the base and its combining mark are still adjacent and share a cell
        grave_cell = next(cell for cell in line.cells if cell.char == "̀")
        base_cell = next(cell for cell in line.cells if cell.char == "a")
        self.assertEqual(grave_cell.cluster_id, base_cell.cluster_id)
        # attempt to select only the combining mark, now at visual offset 3
        result = resolve_selection(data, 3, 4)
        self.assertTrue(result.snapped)
        self.assertEqual(result.status, ReviewStatus.OK)
        rng = result.logical_ranges[0]
        self.assertEqual(rng.field, "payee")
        self.assertEqual(data.text[rng.start:rng.end], "à")


if __name__ == "__main__":
    unittest.main()
