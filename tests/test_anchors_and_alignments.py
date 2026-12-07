"""Anchor protection, mandatory positions and alignment enumeration."""

import unittest

from hearing_terms import Group, all_alignments, legal_drafts, supports


class AlignmentRuleTest(unittest.TestCase):
    def test_anchor_and_non_deletable_positions_are_mandatory(self):
        # Position 1 is deletable in principle but protected as an anchor;
        # position 2 is not deletable at all. Both must survive.
        g = Group("g", ("a", "b", "c"), deletable_positions={0, 1},
                  anchor_positions={1})
        self.assertEqual(g.mandatory_positions, frozenset({1, 2}))
        self.assertEqual(g.optional_positions, frozenset({0}))
        self.assertEqual(
            set(legal_drafts(g)), {("b", "c"), ("a", "b", "c")}
        )

    def test_draft_dropping_anchor_is_not_supported(self):
        g = Group("g", ("a", "b", "c"), deletable_positions={0, 1},
                  anchor_positions={1})
        self.assertFalse(supports(g, ("a", "c")))       # anchor b removed
        self.assertEqual(all_alignments(g, ("a", "c")), [])
        self.assertFalse(supports(g, ("c",)))           # anchor b skipped
        self.assertFalse(supports(g, ("b",)))           # mandatory c dropped
        self.assertFalse(supports(g, ()))               # anchors cannot vanish
        self.assertTrue(supports(g, ("b", "c")))
        self.assertTrue(supports(g, ("a", "b", "c")))
        self.assertEqual(all_alignments(g, ("a", "b", "c")), [(0, 1, 2)])

    def test_anchor_listed_as_deletable_is_still_retained(self):
        g = Group("g", ("a", "b"), deletable_positions={0, 1},
                  anchor_positions={0})
        self.assertEqual(g.mandatory_positions, frozenset({0}))
        self.assertEqual(set(legal_drafts(g)), {("a",), ("a", "b")})
        self.assertFalse(supports(g, ("b",)))
        self.assertFalse(supports(g, ()))

    def test_non_deletable_positions_cannot_be_skipped(self):
        g = Group("g", ("a", "b", "c"), deletable_positions={2})
        self.assertEqual(set(legal_drafts(g)),
                         {("a", "b"), ("a", "b", "c")})
        self.assertFalse(supports(g, ("a", "c")))
        self.assertFalse(supports(g, ("b", "c")))

    def test_multiple_alignments_are_all_enumerated_in_order(self):
        g = Group("g", ("a", "b", "b", "c"), deletable_positions={1, 2})
        self.assertEqual(
            all_alignments(g, ("a", "b", "c")),
            [(0, 1, 3), (0, 2, 3)],
        )
        self.assertEqual(
            all_alignments(g, ("a", "c")),
            [(0, 3)],
        )

    def test_interleaved_mandatory_and_optional_positions(self):
        g = Group(
            "iv",
            ("m1", "o1", "m2", "o2", "m3"),
            deletable_positions={1, 3},
        )
        self.assertEqual(
            set(legal_drafts(g)),
            {
                ("m1", "m2", "m3"),
                ("m1", "o1", "m2", "m3"),
                ("m1", "m2", "o2", "m3"),
                ("m1", "o1", "m2", "o2", "m3"),
            },
        )
        # Subsequence matches that would skip a mandatory term are rejected.
        self.assertFalse(supports(g, ("m1", "m3")))
        self.assertFalse(supports(g, ("o1", "m2", "m3")))
        self.assertFalse(supports(g, ("m1", "o2", "m3")))
        self.assertTrue(supports(g, ("m1", "m2", "m3")))

    def test_two_groups_different_interleavings_share_skeleton(self):
        ga = Group("ga", ("a", "x", "b", "y", "c"),
                   deletable_positions={1, 3})
        gb = Group("gb", ("a", "p", "b", "q", "c"),
                   deletable_positions={1, 3})
        from hearing_terms import generate

        result = generate([ga, gb], min_groups=2)
        self.assertIsNotNone(result)
        self.assertEqual(result.draft, ("a", "b", "c"))
        self.assertEqual(result.supporting_groups, ("ga", "gb"))
        self.assertEqual(result.positions, {
            "ga": (0, 2, 4),
            "gb": (0, 2, 4),
        })

    def test_fully_optional_group_can_emit_empty_draft(self):
        g = Group("g", ("a", "b"), deletable_positions={0, 1})
        self.assertIn((), legal_drafts(g))
        self.assertEqual(all_alignments(g, ()), [()])
        self.assertTrue(supports(g, ()))


if __name__ == "__main__":
    unittest.main()
