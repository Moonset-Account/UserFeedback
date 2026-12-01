"""Tests for the expanded state lattice and transition / reachability rules."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from online_forced_align import (  # noqa: E402
    OnlineAlignError,
    OnlineForcedAligner,
    build_states,
    legal_predecessors,
    legal_successors,
    shortest_distances,
    skip_legal,
    terminal_state_ids,
)


class TestStateLattice(unittest.TestCase):
    def test_layout_inserts_blanks_around_and_between_tokens(self):
        states = build_states(["你", "好"], "<B>")
        self.assertEqual(
            [(s.id, s.kind, s.token_index, s.blank_index, s.label) for s in states],
            [
                (0, "blank", -1, 0, "<B>"),
                (1, "token", 0, -1, "你"),
                (2, "blank", -1, 1, "<B>"),
                (3, "token", 1, -1, "好"),
                (4, "blank", -1, 2, "<B>"),
            ],
        )
        self.assertEqual(terminal_state_ids(2), (3, 4))

    def test_two_same_words_have_distinct_state_numbers(self):
        # The mandated "两个同字位置有不同编号" case: same label/score column,
        # but two distinct token positions and state ids.
        states = build_states(["早", "早"], "<B>")
        self.assertEqual(len(states), 5)
        first, second = states[1], states[3]
        self.assertEqual(first.label, "早")
        self.assertEqual(second.label, "早")
        self.assertNotEqual(first.id, second.id)
        self.assertEqual((first.token_index, second.token_index), (0, 1))
        self.assertEqual(terminal_state_ids(2), (3, 4))

    def test_empty_transcription_has_single_blank_terminal(self):
        states = build_states([], "<B>")
        self.assertEqual(len(states), 1)
        self.assertEqual(terminal_state_ids(0), (0,))
        aligner = OnlineForcedAligner([], "<B>", total_frames=2, labels=["<B>"])
        pub = aligner.feed_frames([{"<B>": 1}, {"<B>": 2}], start=0)
        final = aligner.finish()
        self.assertEqual(final.best_score, 3)
        self.assertEqual(final.winning_terminals, (0,))
        self.assertEqual(pub.committed_frames, 2)


class TestSkipRule(unittest.TestCase):
    def test_skip_allowed_between_different_adjacent_tokens(self):
        states = build_states(["a", "b"], "<B>")
        # token a at 1 -> token b at 3, jumping over blank cell 2
        self.assertTrue(skip_legal(states, 1, 3))
        self.assertIn(3, legal_successors(states, 1))
        self.assertIn(1, legal_predecessors(states, 3))

    def test_skip_forbidden_between_two_same_words(self):
        states = build_states(["早", "早"], "<B>")
        self.assertFalse(skip_legal(states, 1, 3))
        # Only stay and +1 are available around the repeated-word boundary.
        self.assertEqual(legal_successors(states, 1), (1, 2))
        self.assertEqual(legal_predecessors(states, 3), (3, 2))

    def test_skip_never_starts_or_ends_at_blank(self):
        states = build_states(["a", "b"], "<B>")
        # Leading blank 0 -> interior blank 2 is not a token-to-token skip.
        self.assertFalse(skip_legal(states, 0, 2))
        # Interior blank 2 -> trailing blank 4 is not either.
        self.assertFalse(skip_legal(states, 2, 4))
        # A +2 that does not line up with the token positions is rejected.
        self.assertFalse(skip_legal(states, 0, 1))

    def test_successors_are_stay_advance_and_optional_skip(self):
        states_diff = build_states(["a", "b", "c"], "<B>")
        # ids: B0=0 a=1 B1=2 b=3 B2=4 c=5 B3=6
        self.assertEqual(legal_successors(states_diff, 1), (1, 2, 3))  # skip a->b
        self.assertEqual(legal_successors(states_diff, 3), (3, 4, 5))  # skip b->c
        states_same = build_states(["x", "x", "x"], "<B>")
        self.assertEqual(legal_successors(states_same, 1), (1, 2))
        self.assertEqual(legal_successors(states_same, 3), (3, 4))


class TestReachability(unittest.TestCase):
    def test_minimum_frames_with_and_without_skips(self):
        same = build_states(["早", "早"], "<B>")
        self.assertEqual(shortest_distances(same, terminal_state_ids(2)),
                         [3, 2, 1, 0, 0])
        diff = build_states(["a", "b"], "<B>")
        self.assertEqual(shortest_distances(diff, terminal_state_ids(2)),
                         [2, 1, 1, 0, 0])
        one = build_states(["x"], "<B>")
        self.assertEqual(shortest_distances(one, terminal_state_ids(1)),
                         [1, 0, 0])

    def test_total_frames_below_minimum_is_rejected(self):
        # Two identical tokens need 3 frames even to reach the last token:
        # 0 -> 1 -> 2 -> 3 (the middle blank cannot be skipped).
        with self.assertRaises(OnlineAlignError):
            OnlineForcedAligner(["早", "早"], "<B>", total_frames=2,
                                labels=["<B>", "早"])
        # Exactly the minimum is accepted.
        aligner = OnlineForcedAligner(["早", "早"], "<B>", total_frames=3,
                                      labels=["<B>", "早"])
        self.assertEqual(aligner.distances[0], 3)

    def test_negative_total_frames_rejected(self):
        with self.assertRaises(OnlineAlignError):
            OnlineForcedAligner(["a"], "<B>", total_frames=-1, labels=["<B>", "a"])


class TestScoreInput(unittest.TestCase):
    def test_mapping_and_sequence_frames_give_same_result(self):
        tokens, blank, labels = ["你", "好"], "<B>", ["<B>", "你", "好"]
        seq_frames = [
            [0, 5, 0],
            [0, 4, 1],
            [1, 1, 6],
            [2, 0, 5],
        ]
        dict_frames = [{lab: val for lab, val in zip(labels, row)}
                       for row in seq_frames]
        a_seq = OnlineForcedAligner(tokens, blank, 4, labels=labels)
        a_seq.feed_frames(seq_frames, start=0)
        f_seq = a_seq.finish()

        a_dict = OnlineForcedAligner(tokens, blank, 4, labels=labels)
        a_dict.feed_frames(dict_frames, start=0)
        f_dict = a_dict.finish()

        self.assertEqual(f_seq.best_score, f_dict.best_score)
        self.assertEqual(f_seq.best_path, f_dict.best_path)
        self.assertEqual(f_seq.terminal_scores, f_dict.terminal_scores)

    def test_sequence_width_mismatch_raises(self):
        aligner = OnlineForcedAligner(["a"], "<B>", 1, labels=["<B>", "a"])
        with self.assertRaises(ValueError):
            aligner.feed_frames([[1, 2, 3]], start=0)

    def test_missing_dict_label_raises(self):
        aligner = OnlineForcedAligner(["a"], "<B>", 1, labels=["<B>", "a"])
        with self.assertRaises(KeyError):
            aligner.feed_frames([{"<B>": 1}], start=0)

    def test_float_scores_rejected_by_integer_contract(self):
        aligner = OnlineForcedAligner(["a"], "<B>", 1, labels=["<B>", "a"])
        with self.assertRaises(TypeError):
            aligner.feed_frames([[1.0, 2]], start=0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
