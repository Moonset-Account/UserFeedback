"""Tie-break tests: total weight, then length, then lexicographic order."""

import unittest

from hearing_terms import Group, generate, word_weight_scorer


class TieBreakTest(unittest.TestCase):
    def test_highest_weight_beats_longer_draft(self):
        # Three fully-optional groups, threshold 2. The draft ("b",) and the
        # longer draft ("a", "c") each have two supporters, but "b" is
        # heavier: the shorter, higher-total-weight draft must win.
        g1 = Group("g1", ("a", "b", "c"), deletable_positions={0, 1, 2})
        g2 = Group("g2", ("a", "c"), deletable_positions={0, 1})
        g3 = Group("g3", ("b",), deletable_positions={0})
        scorer = word_weight_scorer({"a": 1.0, "b": 10.0, "c": 1.0})

        result = generate([g1, g2, g3], min_groups=2, scorer=scorer)
        self.assertIsNotNone(result)
        self.assertEqual(result.draft, ("b",))
        self.assertEqual(result.score, 10.0)
        self.assertEqual(result.supporting_groups, ("g1", "g3"))
        self.assertEqual(result.positions, {
            "g1": (1,),
            "g3": (0,),
        })

    def test_equal_weight_longer_draft_wins(self):
        # Unit weights: among shared drafts ("a"), ("b"), ("a","b"),
        # the two-term draft wins on length.
        g1 = Group("g1", ("a", "b", "x"), deletable_positions={2})
        g2 = Group("g2", ("a", "b", "y"), deletable_positions={2})
        result = generate([g1, g2], min_groups=2)
        self.assertEqual(result.draft, ("a", "b"))
        self.assertEqual(result.score, 2.0)

    def test_equal_weight_and_length_smaller_lex_term_wins(self):
        # Reverse word order between groups means the only shared drafts are
        # the length-1 drafts (plus the empty one); equal weights force the
        # lexicographic tie-break.
        g1 = Group("g1", ("a", "b"), deletable_positions={0, 1})
        g2 = Group("g2", ("b", "a"), deletable_positions={0, 1})
        scorer = word_weight_scorer({"a": 5.0, "b": 5.0})

        result = generate([g1, g2], min_groups=2, scorer=scorer)
        self.assertEqual(result.draft, ("a",))
        self.assertEqual(result.score, 5.0)

    def test_lexicographic_tuple_order_uses_second_term(self):
        # The shared drafts include ("a","b") and ("a","c") (same length and
        # weight); comparison must continue to the second term, so "b" wins.
        g1 = Group("g1", ("a", "b", "c"), deletable_positions={0, 1, 2})
        g2 = Group("g2", ("a", "c", "b"), deletable_positions={0, 1, 2})
        result = generate([g1, g2], min_groups=2)
        self.assertEqual(result.draft, ("a", "b"))

    def test_chinese_terms_follow_python_codepoint_lex_order(self):
        # Code-point ordering: "乙" (U+4E59) < "甲" (U+7532), verified at
        # runtime with ord(); reversed word order leaves the two length-1
        # drafts as the longest shared ones.
        g1 = Group("g1", ("甲", "乙"), deletable_positions={0, 1})
        g2 = Group("g2", ("乙", "甲"), deletable_positions={0, 1})
        result = generate([g1, g2], min_groups=2)
        expected = min((("甲",), ("乙",)))
        self.assertEqual(result.draft, expected)

    def test_repeated_terms_accumulate_weight_per_occurrence(self):
        g1 = Group("g1", ("a", "a"), deletable_positions={0, 1})
        g2 = Group("g2", ("a", "a", "b"), deletable_positions={0, 1, 2})
        scorer = word_weight_scorer({"a": 3.0, "b": 1.0})

        result = generate([g1, g2], min_groups=2, scorer=scorer)
        # ("a", "a") scores 6.0 and beats ("a",) at 3.0.
        self.assertEqual(result.draft, ("a", "a"))
        self.assertEqual(result.score, 6.0)
        self.assertEqual(result.positions, {
            "g1": (0, 1),
            "g2": (0, 1),
        })


if __name__ == "__main__":
    unittest.main()
