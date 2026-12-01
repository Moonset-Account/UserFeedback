import unittest

import _bootstrap  # noqa: F401

from auth_codebook.segmentation import (
    cumulative_boundaries,
    prefix_cutoff,
    segment_candidate,
)


class TestSegmentation(unittest.TestCase):
    def test_cumulative_boundaries(self):
        self.assertEqual(cumulative_boundaries((2, 3, 1)), (2, 5))
        self.assertEqual(cumulative_boundaries((4,)), ())
        with self.assertRaises(ValueError):
            cumulative_boundaries((0, 2))

    def test_as_words_policy(self):
        self.assertEqual(
            segment_candidate(5, (2, 3), "as_words"), (2, 3)
        )

    def test_pairs_policy(self):
        self.assertEqual(segment_candidate(6, (3, 3), "pairs"), (2, 2, 2))
        with self.assertRaises(ValueError):
            segment_candidate(5, (5,), "pairs")

    def test_whole_policy(self):
        self.assertEqual(segment_candidate(6, (3, 3), "whole"), (6,))

    def test_explicit_length_policy(self):
        self.assertEqual(
            segment_candidate(6, (3, 3), [1, 2, 3]), (1, 2, 3)
        )
        self.assertEqual(
            segment_candidate(6, (3, 3), (1, 2, 3)), (1, 2, 3)
        )
        with self.assertRaises(ValueError):
            segment_candidate(6, (3, 3), [2, 3])
        with self.assertRaises(ValueError):
            segment_candidate(6, (3, 3), [2, 0, 4])

    def test_unknown_policy_and_validation(self):
        with self.assertRaises(ValueError):
            segment_candidate(4, (2, 2), "nonsense")
        with self.assertRaises(TypeError):
            segment_candidate(4, (2, 2), object())
        with self.assertRaises(ValueError):
            segment_candidate(0, (), "whole")
        with self.assertRaises(ValueError):
            segment_candidate(4, (3, 1, 0), "as_words")

    def test_prefix_cutoff(self):
        # 三段 (2,3,1) -> 边界 (2,5)，前两段结束于 5
        self.assertEqual(prefix_cutoff((2, 5), 6, 2), 5)
        # 两段：前缀即整句
        self.assertEqual(prefix_cutoff((3,), 3, 2), 3)
        # 一段：前缀即整句
        self.assertEqual(prefix_cutoff((), 4, 2), 4)
        # 只取第一段
        self.assertEqual(prefix_cutoff((2, 5), 6, 1), 2)
        with self.assertRaises(ValueError):
            prefix_cutoff((2,), 3, 0)


if __name__ == "__main__":
    unittest.main()
