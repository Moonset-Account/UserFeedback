"""Tie-breaking by vertex index when extra area is equal."""

import unittest

from vector_boundary import publish_boundary
from vector_boundary.samples import symmetric_tie_sample


class TestIndexTieBreak(unittest.TestCase):
    def setUp(self):
        self.sample = symmetric_tie_sample()
        self.result = publish_boundary(
            self.sample.outer,
            max_vertices=self.sample.max_vertices,
        )

    def test_unique_winner_is_lexicographically_smallest_index_tuple(self):
        # Mirror-symmetric notches: straightening the LEFT notch (dropping
        # indices 8,9) and the RIGHT notch (dropping 4,5) each add area 12
        # (doubled area 24).  The index rule selects the left-notch version.
        self.assertEqual(
            self.result.outer_indices,
            (0, 1, 2, 3, 4, 5, 6, 7, 10, 11),
        )
        self.assertEqual(self.result.extra_area2, 24)
        self.assertEqual(self.result.extra_area, 12)

    def test_equal_area_alternative_exists_and_loses_on_indices(self):
        idx_to_candidate = {c.indices: c for c in self.result.legal_candidates}
        right_straightened = (0, 1, 2, 3, 6, 7, 8, 9, 10, 11)
        self.assertIn(right_straightened, idx_to_candidate)
        right = idx_to_candidate[right_straightened]
        self.assertEqual(right.extra_area2, 24)
        # The winning tuple is lexicographically smaller at the first
        # differing retained index (position 4: 4 < 6).
        self.assertLess(self.result.outer_indices, right_straightened)
        # The chosen candidate is the minimum (area, indices) key.
        best_key = min(
            (c.extra_area2, c.indices) for c in self.result.legal_candidates
        )
        self.assertEqual(
            (self.result.extra_area2, self.result.outer_indices), best_key
        )

    def test_tie_note_recorded(self):
        self.assertTrue(
            any("vertex-index rule" in note for note in self.result.notes)
        )


if __name__ == "__main__":
    unittest.main()
