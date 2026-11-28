"""Core selection behaviour of :mod:`mask_selector`."""

import unittest

from mask_selector import Patch, Problem, Rect, Solution, select_patches, solve


class BasicSelectionTests(unittest.TestCase):
    def test_single_patch_covers_single_sensitive_rect(self):
        result = select_patches([(0, 0, 2, 2)], [], [(1, (0, 0, 2, 2))])
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))
        self.assertEqual(result.count, 1)

    def test_prefers_fewer_patches_over_more(self):
        # One big patch covers everything; three small ones also would.
        patches = [
            (1, (0, 0, 6, 3)),
            (2, (0, 0, 2, 3)),
            (3, (2, 0, 4, 3)),
            (4, (4, 0, 6, 3)),
        ]
        result = select_patches([(0, 0, 6, 3)], [], patches)
        self.assertEqual(result.selected, (1,))

    def test_tie_breaks_by_patch_id(self):
        # Both single patches cover the whole sensitive region.
        patches = [(9, (0, 0, 4, 4)), (3, (0, 0, 4, 4)), (7, (0, 0, 4, 4))]
        result = select_patches([(1, 1, 3, 3)], [], patches)
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (3,))

    def test_covered_by_union_of_abutting_patches(self):
        # [0,2) and [2,4) share no cell but jointly cover [0,4).
        result = select_patches(
            [(0, 0, 4, 2)], [], [(1, (0, 0, 2, 2)), (2, (2, 0, 4, 2))]
        )
        self.assertEqual(result.selected, (1, 2))

    def test_overlapping_patches_are_allowed(self):
        result = select_patches(
            [(0, 0, 4, 2)], [], [(1, (0, 0, 3, 2)), (2, (1, 0, 4, 2))]
        )
        self.assertEqual(result.selected, (1, 2))

    def test_patches_that_abut_only_at_a_corner_do_not_cover(self):
        result = select_patches(
            [(0, 0, 2, 2)], [], [(1, (0, 0, 1, 1)), (2, (1, 1, 2, 2))]
        )
        self.assertFalse(result.feasible)

    def test_multiple_sensitive_rects(self):
        result = select_patches(
            [(0, 0, 2, 2), (5, 0, 7, 2)],
            [],
            [(1, (0, 0, 2, 2)), (2, (5, 0, 7, 2)), (3, (0, 0, 7, 2))],
        )
        # Patch 3 covers both in one piece.
        self.assertEqual(result.selected, (3,))

    def test_no_sensitive_cells_is_trivially_feasible(self):
        result = select_patches([], [], [(1, (0, 0, 1, 1))])
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, ())
        self.assertEqual(result.count, 0)

    def test_solution_is_frozen_dataclass(self):
        result = select_patches([(0, 0, 1, 1)], [], [(1, (0, 0, 1, 1))])
        self.assertIsInstance(result, Solution)
        with self.assertRaises(Exception):
            result.count = 5


class MarkerTests(unittest.TestCase):
    def test_marker_overlapping_patch_makes_it_unusable(self):
        # Marker [4,6)x[0,2) sits beside the sensitive area.  Patch 1 fits,
        # patch 2 runs into the marker and patch 3 sits on it: both excluded.
        result = select_patches(
            [(0, 0, 4, 2)],
            [(4, 0, 6, 2)],
            [(1, (0, 0, 4, 2)), (2, (0, 0, 5, 2)), (3, (4, 0, 6, 2))],
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))
        self.assertEqual(result.excluded_patches, (2, 3))

    def test_marker_still_allows_split_cover(self):
        result = select_patches(
            [(0, 0, 4, 2)],
            [(4, 1, 6, 2)],
            [(1, (0, 0, 2, 2)), (2, (2, 0, 4, 2)), (3, (2, 0, 6, 2))],
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1, 2))
        self.assertEqual(result.excluded_patches, (3,))

    def test_marker_touching_patch_edge_only_is_fine(self):
        # Marker [2,0)-[3,1); patch [0,0)-[2,2) only touches the marker edge.
        result = select_patches(
            [(0, 0, 2, 2)], [(2, 0, 3, 1)], [(1, (0, 0, 2, 2))]
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))

    def test_all_patches_hit_marker_reports_infeasible(self):
        result = select_patches(
            [(0, 0, 4, 2)], [(4, 0, 6, 2)], [(1, (0, 0, 5, 2))]
        )
        self.assertFalse(result.feasible)
        self.assertEqual(result.selected, ())
        self.assertEqual(result.excluded_patches, (1,))
        self.assertIn("expanded marker", result.reason)

    def test_marker_inside_sensitive_rect_is_never_coverable(self):
        # The marker sits in the middle of the sensitive area; covering that
        # cell would hide the marker, so no patch may ever be used.
        result = select_patches(
            [(0, 0, 4, 4)],
            [(1, 1, 3, 3)],
            [(1, (0, 0, 4, 4))],
        )
        self.assertFalse(result.feasible)
        self.assertEqual(result.excluded_patches, (1,))

    def test_multiple_markers(self):
        result = select_patches(
            [(0, 0, 6, 1)],
            [(6, 0, 7, 1), (7, 0, 8, 1)],
            [(1, (0, 0, 7, 1)), (2, (0, 0, 6, 1)), (3, (6, 0, 8, 1))],
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (2,))
        self.assertEqual(result.excluded_patches, (1, 3))


class StringIdTests(unittest.TestCase):
    def test_string_ids_tie_break_lexicographically(self):
        patches = [
            Patch("beta", Rect(0, 0, 4, 4)),
            Patch("alpha", Rect(0, 0, 4, 4)),
        ]
        result = solve(Problem([(0, 0, 4, 4)], [], patches))
        self.assertEqual(result.selected, ("alpha",))

    def test_mixed_id_types_rejected(self):
        with self.assertRaises(TypeError):
            Problem([(0, 0, 1, 1)], [], [(1, (0, 0, 1, 1)), ("b", (0, 0, 1, 1))])

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValueError):
            Problem([(0, 0, 1, 1)], [], [(1, (0, 0, 1, 1)), (1, (0, 0, 1, 1))])


if __name__ == "__main__":
    unittest.main()
