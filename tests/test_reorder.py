"""Reordering: odd-level run reversal, multi-level nests, isolate atomicity."""

from __future__ import annotations

import unittest

from bidi_review import IsolateSpan, render_visual

try:  # package-style import when tests are imported as a package
    from ._helpers import make, single_field
except ImportError:  # top-level import under `unittest discover -s tests`
    from _helpers import make, single_field


class TestLevelReversal(unittest.TestCase):
    def test_all_level_zero_is_identity(self):
        data = single_field("abcde", [0] * 5)
        self.assertEqual(render_visual(data).visual_text, "abcde")

    def test_single_odd_level_run_is_fully_reversed(self):
        data = single_field("abcde", [1] * 5)
        self.assertEqual(render_visual(data).visual_text, "edcba")

    def test_level_three_run_reverses_like_level_one(self):
        # Rule L2 descends level by level; even passes are no-ops, so a
        # uniform level-3 run ends up fully reversed exactly like level 1.
        data = single_field("abcde", [3] * 5)
        self.assertEqual(render_visual(data).visual_text, "edcba")

    def test_odd_run_inside_level_zero(self):
        # logical: a b (L0) | c d (L1) | e (L0)
        data = single_field("abcde", [0, 0, 1, 1, 0])
        self.assertEqual(render_visual(data).visual_text, "abdce")

    def test_even_level_nest_inside_odd_run(self):
        # logical levels: 1 1 2 2 1
        # level 2 pass reverses c,d -> d,c ; level 1 pass reverses the whole
        # resulting run, so the level-2 segment comes out as c,d again
        data = single_field("abcde", [1, 1, 2, 2, 1])
        self.assertEqual(render_visual(data).visual_text, "ecdba")

    def test_three_level_nesting_matches_manual_l2(self):
        # levels: 1 2 3 2 1 on a b c d e
        # level 3: [c] only (no change); level 2: run b..d reversed -> d,c,b;
        # level 1: whole run reversed -> e,b,c,d,a
        data = single_field("abcde", [1, 2, 3, 2, 1])
        self.assertEqual(render_visual(data).visual_text, "ebcda")

    def test_two_separate_odd_runs_each_reverse(self):
        # levels 1 1 0 1 1 -> reverse first pair and last pair independently
        data = single_field("abcde", [1, 1, 0, 1, 1])
        self.assertEqual(render_visual(data).visual_text, "baced")

    def test_render_preserves_full_provenance(self):
        data = make(
            "abcde",
            [0, 0, 1, 1, 0],
            ["p", "p", "a", "a", "n"],
        )
        line = render_visual(data)
        self.assertEqual(
            [cell.logical_index for cell in line.cells], [0, 1, 3, 2, 4]
        )
        self.assertEqual(
            [cell.field for cell in line.cells], ["p", "p", "a", "a", "n"]
        )
        # visual text is exactly the characters in cell order
        self.assertEqual(line.visual_text, "".join(c.char for c in line.cells))

    def test_visual_line_is_a_permutation_of_logical_characters(self):
        data = make(
            "abcdefgh",
            [0, 1, 1, 2, 0, 1, 2, 1],
            ["p", "p", "a", "a", "n", "n", "p", "a"],
        )
        line = render_visual(data)
        self.assertEqual(sorted(line.visual_text), sorted(data.text))
        self.assertEqual(
            sorted(cell.logical_index for cell in line.cells),
            list(range(len(data.text))),
        )


class TestIsolates(unittest.TestCase):
    def test_isolate_reordered_independently_then_treated_as_unit(self):
        # root level 1: a, isolate[b,c (internal level 0)], d
        # isolate stays "bc" internally; root run a, ISO, d reverses -> d, ISO, a
        data = single_field(
            "abcd",
            [1, 0, 0, 1],
            isolates=(IsolateSpan(1, 3, outer_level=1),),
        )
        line = render_visual(data)
        self.assertEqual(line.visual_text, "dbca")
        # the isolate's own characters remain adjacent in the visual line
        positions = {
            cell.logical_index: pos for pos, cell in enumerate(line.cells)
        }
        self.assertEqual(positions[1] + 1, positions[2])

    def test_rtl_isolate_inside_ltr_line(self):
        # outer L0: x, isolate[ a,b,c all level 1 ], y
        # isolate reverses internally to c,b,a; outer stays L0 -> x, ISO, y
        data = single_field(
            "xabcy",
            [0, 1, 1, 1, 0],
            isolates=(IsolateSpan(1, 4, outer_level=0),),
        )
        self.assertEqual(render_visual(data).visual_text, "xcb" + "ay")

    def test_nested_isolates(self):
        # logical chars 0..6:
        #   root level 1: a, outer isolate I=[1,6), g
        #   I (outer level 1): b, c, inner J=[3,5), f
        #   J (outer level 1, internal level 0): d, e
        text = "abcdefg"
        levels = [1, 1, 1, 0, 0, 1, 1]
        data = single_field(
            text,
            levels,
            isolates=(
                IsolateSpan(1, 6, outer_level=1),
                IsolateSpan(3, 5, outer_level=1),
            ),
        )
        line = render_visual(data)
        # J internal level 0 keeps d,e -> "de"
        # I level-1 units b, c, J, f reverse -> f, J, c, b
        # root level-1 units a, I, g reverse -> g, I, a
        expected = "g" + "f" + "de" + "cb" + "a"
        self.assertEqual(line.visual_text, expected)
        # the nested isolate's characters remain contiguous in visual order
        self.assertIn("de", line.visual_text)

    def test_sibling_isolates_both_independent(self):
        # root L0: I1=[x y L1] , z , I2=[u v L1]
        # each isolate reverses internally; root order unchanged (L0)
        data = single_field(
            "xyzuv",
            [1, 1, 0, 1, 1],
            isolates=(
                IsolateSpan(0, 2, outer_level=0),
                IsolateSpan(3, 5, outer_level=0),
            ),
        )
        self.assertEqual(render_visual(data).visual_text, "yxzvu")

    def test_default_outer_level_derived_from_first_character(self):
        # no explicit outer_level: derived from level of char at span start
        data = single_field(
            "abcd",
            [1, 0, 0, 1],
            isolates=(IsolateSpan(1, 3),),  # start char level 0
        )
        line = render_visual(data)
        # root units: a(L1), ISO(L0), d(L1)
        # level-1 runs are "a" and "d" separately -> no visible swap
        self.assertEqual(line.visual_text, "abcd")


if __name__ == "__main__":
    unittest.main()
