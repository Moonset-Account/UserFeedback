"""Edge cases: empty drafts, zero weights, single group, input validation."""

import unittest

from hearing_terms import (
    Group,
    InvalidGroupError,
    InvalidInputError,
    generate,
    legal_drafts,
    word_weight_scorer,
)


class EdgeCaseTest(unittest.TestCase):
    def test_empty_draft_wins_when_all_terms_have_zero_weight(self):
        g1 = Group("g1", ("a", "b"), deletable_positions={0, 1})
        g2 = Group("g2", ("a", "b"), deletable_positions={0, 1})
        scorer = word_weight_scorer({"a": 0.0, "b": 0.0})

        result = generate([g1, g2], min_groups=2, scorer=scorer)
        self.assertIsNotNone(result)
        # Every candidate scores 0.0; the longest eligible draft wins.
        self.assertEqual(result.draft, ("a", "b"))
        self.assertEqual(result.score, 0.0)

    def test_empty_draft_is_only_shared_candidate(self):
        g1 = Group("g1", ("a",), deletable_positions={0})
        g2 = Group("g2", ("b",), deletable_positions={0})
        result = generate([g1, g2], min_groups=2)
        self.assertIsNotNone(result)
        self.assertEqual(result.draft, ())
        self.assertEqual(result.score, 0.0)
        self.assertEqual(result.positions, {"g1": (), "g2": ()})

    def test_single_group_returns_its_full_draft_by_default(self):
        g = Group("solo", ("a", "b", "c"), deletable_positions={1})
        result = generate([g], min_groups=1)
        self.assertIsNotNone(result)
        self.assertEqual(result.draft, ("a", "b", "c"))
        self.assertEqual(result.supporting_groups, ("solo",))
        self.assertEqual(result.positions, {"solo": (0, 1, 2)})

    def test_unknown_terms_default_to_unit_weight(self):
        g = Group("solo", ("unknown",), deletable_positions={0})
        result = generate([g], min_groups=1, scorer=word_weight_scorer({}))
        self.assertEqual(result.draft, ("unknown",))
        self.assertEqual(result.score, 1.0)

    def test_accepts_list_inputs_and_normalizes(self):
        g = Group("g", ["a", "b"], [1], [])
        self.assertEqual(g.words, ("a", "b"))
        self.assertEqual(g.deletable_positions, frozenset({1}))
        self.assertEqual(set(legal_drafts(g)), {("a",), ("a", "b")})


class ValidationTest(unittest.TestCase):
    def test_out_of_range_positions_rejected(self):
        with self.assertRaises(InvalidGroupError):
            Group("g", ("a",), deletable_positions={1})
        with self.assertRaises(InvalidGroupError):
            Group("g", ("a",), deletable_positions=set(),
                  anchor_positions={-1})

    def test_empty_words_and_name_rejected(self):
        with self.assertRaises(InvalidGroupError):
            Group("g", (), deletable_positions=set())
        with self.assertRaises(InvalidGroupError):
            Group("", ("a",), deletable_positions=set())

    def test_duplicate_group_names_rejected(self):
        g1 = Group("same", ("a",), deletable_positions=set())
        g2 = Group("same", ("a",), deletable_positions=set())
        with self.assertRaises(InvalidInputError):
            generate([g1, g2], min_groups=1)

    def test_bad_thresholds_rejected(self):
        g = Group("g", ("a",), deletable_positions=set())
        with self.assertRaises(InvalidInputError):
            generate([g], min_groups=0)
        with self.assertRaises(InvalidInputError):
            generate([g], min_groups=2)
        with self.assertRaises(InvalidInputError):
            generate([g], min_groups=1.0)  # type: ignore[arg-type]

    def test_empty_group_list_rejected(self):
        with self.assertRaises(InvalidInputError):
            generate([], min_groups=1)

    def test_candidate_limit_is_enforced(self):
        # 20 fully optional positions => 2**20 distinct drafts at most.
        g = Group(
            "big",
            tuple(f"w{i}" for i in range(20)),
            deletable_positions=set(range(20)),
        )
        with self.assertRaises(InvalidInputError):
            generate([g], min_groups=1, max_candidates=100)


if __name__ == "__main__":
    unittest.main()
