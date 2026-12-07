"""Property-style checks on locally generated synthetic groups.

All inputs are generated in-process from a fixed seed. The tests cross-check
the generator's output against an independently written brute-force oracle:

* every reported position tuple is a strictly increasing subsequence whose
  terms rebuild the draft and whose retained positions cover every mandatory
  position (non-deletable + anchor);
* each supporting group's draft is reproduced by ``all_alignments``;
* non-supporting groups truly have no legal alignment;
* the winner satisfies the threshold and the weight/length/lex ordering.
"""

import random
import unittest

from hearing_terms import (
    Group,
    all_alignments,
    generate,
    legal_drafts,
    supports,
    word_weight_scorer,
)

VOCAB = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta")


SHARED_SKELETON = ("alpha", "beta", "gamma")


def _make_group(rng: random.Random, name: str) -> Group:
    # Every group contains the shared mandatory skeleton at fixed anchor
    # positions, interleaved with random optional terms, so thresholds up to
    # the number of groups always have at least one eligible draft.
    words: list[str] = []
    mandatory_indexes: list[int] = []
    for skeleton_term in SHARED_SKELETON:
        if rng.random() < 0.5:
            words.append(rng.choice(VOCAB))
        mandatory_indexes.append(len(words))
        words.append(skeleton_term)
    if rng.random() < 0.5:
        words.append(rng.choice(VOCAB))

    size = len(words)
    optional_positions = [
        p for p in range(size) if p not in mandatory_indexes
    ]
    deletable = set(
        p for p in optional_positions if rng.random() < 0.7
    )
    # Anchors come from the deletable set sometimes, to exercise the rule
    # that an anchor survives even when deletion would otherwise be allowed.
    anchors = set(
        p for p in deletable if rng.random() < 0.35
    )
    return Group(name, tuple(words), deletable, anchors)


def _brute_force_drafts(group: Group) -> set[tuple[str, ...]]:
    """Independent oracle: iterate all position subsets and filter them."""
    words = group.words
    mandatory = group.mandatory_positions
    drafts: set[tuple[str, ...]] = set()
    for mask in range(1 << len(words)):
        kept = tuple(p for p in range(len(words)) if mask & (1 << p))
        if not mandatory.issubset(kept):
            continue
        drafts.add(tuple(words[p] for p in kept))
    return drafts


class SyntheticPropertyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rng = random.Random(20261208)
        self.groups = [
            _make_group(self.rng, f"panel-{i}") for i in range(6)
        ]
        self.weights = {
            term: self.rng.randint(0, 5) for term in VOCAB
        }
        self.scorer = word_weight_scorer(self.weights)

    def test_enumeration_matches_brute_force_oracle(self):
        for group in self.groups:
            with self.subTest(group=group.name):
                self.assertEqual(
                    set(legal_drafts(group)), _brute_force_drafts(group)
                )

    def test_every_alignment_is_legal_and_rebuilds_the_draft(self):
        for group in self.groups:
            for draft in _brute_force_drafts(group):
                with self.subTest(group=group.name, draft=draft):
                    alignments = all_alignments(group, draft)
                    self.assertTrue(alignments)
                    self.assertEqual(alignments, sorted(alignments))
                    self.assertEqual(len(alignments), len(set(alignments)))
                    mandatory = group.mandatory_positions
                    for positions in alignments:
                        self.assertEqual(positions, tuple(sorted(positions)))
                        self.assertTrue(
                            all(positions[i] < positions[i + 1]
                                for i in range(len(positions) - 1))
                        )
                        self.assertTrue(mandatory.issubset(positions))
                        self.assertEqual(
                            tuple(group.words[p] for p in positions), draft
                        )
                    # supports() must agree with alignment enumeration.
                    self.assertTrue(supports(group, draft))

    def test_winner_contract_and_vote_counting(self):
        for min_groups in (1, 2, 3, 4):
            with self.subTest(min_groups=min_groups):
                result = generate(
                    self.groups, min_groups, scorer=self.scorer
                )
                # Recompute the candidate set independently.
                per_group = {
                    g.name: _brute_force_drafts(g) for g in self.groups
                }
                votes: dict[tuple[str, ...], list[str]] = {}
                for g in self.groups:
                    for draft in per_group[g.name]:
                        votes.setdefault(draft, []).append(g.name)

                eligible = {
                    draft: names
                    for draft, names in votes.items()
                    if len(names) >= min_groups
                }
                if not eligible:
                    self.assertIsNone(result)
                    continue

                self.assertIsNotNone(result)
                assert result is not None
                expected = min(
                    eligible,
                    key=lambda d: (
                        -self.scorer(d), -len(d), d
                    ),
                )
                self.assertEqual(result.draft, expected)
                self.assertEqual(result.score, self.scorer(expected))
                expected_names = tuple(sorted(eligible[expected]))
                self.assertEqual(result.supporting_groups, expected_names)
                self.assertEqual(
                    tuple(sorted(result.positions)), expected_names
                )

                # One group, one vote even with multiple alignments.
                self.assertEqual(
                    len(result.supporting_groups),
                    len(set(result.supporting_groups)),
                )

                for group in self.groups:
                    if group.name in expected_names:
                        self.assertIn(
                            result.positions[group.name],
                            all_alignments(group, result.draft),
                        )
                    else:
                        self.assertFalse(supports(group, result.draft))
                        self.assertEqual(
                            all_alignments(group, result.draft), []
                        )

    def test_default_scorer_counts_occurrences(self):
        result = generate(self.groups, min_groups=2)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.score, float(len(result.draft)))

    def test_deterministic_across_group_order_shuffle(self):
        first = generate(self.groups, min_groups=3, scorer=self.scorer)
        shuffled = self.groups[:]
        self.rng.shuffle(shuffled)
        second = generate(shuffled, min_groups=3, scorer=self.scorer)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(first.draft, second.draft)
        self.assertEqual(first.score, second.score)
        self.assertEqual(
            first.supporting_groups, second.supporting_groups
        )


if __name__ == "__main__":
    unittest.main()
