"""Public API smoke tests and README usage examples."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from online_forced_align import (  # noqa: E402
    IncompleteStreamError,
    OnlineForcedAligner,
    align_full,
    enumerate_all_paths,
)


class TestPublicApiSmoke(unittest.TestCase):
    def test_readme_streaming_example(self):
        tokens = ["你", "好"]
        blank = "<blank>"
        labels = ["<blank>", "你", "好"]
        total_frames = 6
        aligner = OnlineForcedAligner(tokens, blank, total_frames, labels=labels)

        frames = [
            [0, 1, 0],   # frame 0
            [0, 5, 0],   # frame 1
            [1, 4, 1],   # frame 2
            [0, 0, 6],   # frame 3
            [1, 0, 5],   # frame 4
            [3, 0, 0],   # frame 5
        ]
        shard0 = [
            {lab: val for lab, val in zip(labels, row)}
            for row in frames[0:2]
        ]
        pub0 = aligner.feed_frames(shard0, start=0, shard_id="shard-0")
        self.assertEqual(pub0.received_prefix, 2)
        self.assertEqual(pub0.total_frames, 6)

        pub1 = aligner.feed_frames(frames[2:], start=2, shard_id="shard-1")
        self.assertTrue(aligner.is_complete)
        self.assertEqual(pub1.received_prefix, 6)

        final = aligner.finish()
        self.assertEqual(final.best_score, 24)
        self.assertEqual(final.best_path, (1, 1, 1, 3, 3, 4))
        self.assertEqual(
            [(span.token_index, span.frames) for span in final.token_spans],
            [(0, (0, 1, 2)), (1, (3, 4))],
        )

    def test_align_full_convenience(self):
        # Same-price last-token / trailing-blank terminal tie (score 9).
        frames = [[0, 3], [0, 3], [3, 3]]
        final = align_full(["x"], frames, "<B>", labels=["<B>", "x"])
        self.assertEqual(final.best_score, 9)
        self.assertTrue(final.terminal_tie)
        self.assertEqual(final.winning_terminals, (1, 2))

    def test_finish_before_all_frames_raises(self):
        aligner = OnlineForcedAligner(["a"], "<B>", 3, labels=["<B>", "a"])
        aligner.push([1, 2], frame_index=0)
        with self.assertRaises(IncompleteStreamError):
            aligner.finish()

    def test_enumerate_all_paths_utility(self):
        frames = [[0, 5], [3, 3], [4, 2]]
        paths = enumerate_all_paths(["早"], frames, "<B>", labels=["<B>", "早"])
        # Every returned path ends at a legal terminal.
        self.assertTrue(paths)
        for path in paths:
            self.assertIn(path.states[-1], (1, 2))
        best = max(p.score for p in paths)
        final = align_full(["早"], frames, "<B>", labels=["<B>", "早"])
        self.assertEqual(final.best_score, best)

    def test_publication_token_locks_carry_distinct_positions(self):
        aligner = OnlineForcedAligner(["早", "早"], "<B>", 6,
                                      labels=["<B>", "早"])
        aligner.feed_frames(
            [[0, 5], [0, 4], [3, 3], [4, 2], [1, 6], [2, 1]], start=0
        )
        pub = aligner.last_publication
        by_index = {lock.token_index: lock for lock in pub.token_locks}
        self.assertEqual(by_index[0].state_id, 1)
        self.assertEqual(by_index[1].state_id, 3)
        # Only token #0 is inside the final streaming stable prefix.
        self.assertEqual(by_index[0].frames, (0, 1))
        self.assertEqual(by_index[1].frames, ())
        assignments = pub.locked_assignments
        self.assertEqual([a.frame for a in assignments], [0, 1])
        self.assertEqual([a.token_index for a in assignments], [0, 0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
