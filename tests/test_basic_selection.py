"""End-to-end selection tests: thresholds, provenance, repeated terms."""

import unittest

from hearing_terms import Group, generate, legal_drafts


class BasicSelectionTest(unittest.TestCase):
    def make_groups(self):
        # g1 and g2 can both produce ("a", "b", "c"); g3 only shares the
        # bare skeleton ("a", "c").
        g1 = Group("g1", ("a", "b", "c"), deletable_positions={1})
        g2 = Group(
            "g2",
            ("a", "b", "b", "c"),
            deletable_positions={1, 2},
        )
        g3 = Group("g3", ("a", "c", "d"), deletable_positions={2})
        return g1, g2, g3

    def test_threshold_two_picks_longer_shared_draft(self):
        g1, g2, g3 = self.make_groups()
        result = generate([g1, g2, g3], min_groups=2)

        self.assertIsNotNone(result)
        self.assertEqual(result.draft, ("a", "b", "c"))
        # Default scorer gives one unit of weight per retained occurrence.
        self.assertEqual(result.score, 3.0)
        self.assertEqual(result.supporting_groups, ("g1", "g2"))
        # Canonical (lexicographically smallest) original positions per group.
        self.assertEqual(result.positions, {
            "g1": (0, 1, 2),
            "g2": (0, 1, 3),
        })

    def test_threshold_three_falls_back_to_skeleton(self):
        g1, g2, g3 = self.make_groups()
        result = generate([g1, g2, g3], min_groups=3)

        self.assertIsNotNone(result)
        self.assertEqual(result.draft, ("a", "c"))
        self.assertEqual(result.score, 2.0)
        self.assertEqual(result.supporting_groups, ("g1", "g2", "g3"))
        self.assertEqual(result.positions, {
            "g1": (0, 2),
            "g2": (0, 3),
            "g3": (0, 1),
        })

    def test_threshold_unreachable_returns_none(self):
        _g1, _g2, _g3 = self.make_groups()
        # Disjoint vocabularies: only the empty draft could be shared, and
        # neither group may delete its sole (non-deletable) term.
        h1 = Group("h1", ("a",), deletable_positions=set())
        h2 = Group("h2", ("b",), deletable_positions=set())
        self.assertIsNone(generate([h1, h2], min_groups=2))

    def test_repeated_terms_collapse_to_one_vote_with_canonical_positions(self):
        dup = Group("dup", ("a", "a", "b"), deletable_positions={0, 1})
        other = Group("other", ("a", "b"), deletable_positions={0})

        # ("a", "b") has two alignments inside `dup`, but the group still
        # contributes exactly one vote and one distinct draft.
        drafts = legal_drafts(dup)
        self.assertEqual(
            set(drafts), {("b",), ("a", "b"), ("a", "a", "b")}
        )
        self.assertEqual(drafts[("a", "b")], (0, 2))

        result = generate([dup, other], min_groups=2)
        self.assertIsNotNone(result)
        self.assertEqual(result.draft, ("a", "b"))
        self.assertEqual(result.supporting_groups, ("dup", "other"))
        self.assertEqual(result.positions, {
            "dup": (0, 2),
            "other": (0, 1),
        })


if __name__ == "__main__":
    unittest.main()
