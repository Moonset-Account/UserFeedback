"""Translation-range behaviour: coverage must hold for every allowed shift."""

import unittest

from mask_selector import Problem, evaluate_subset, select_patches, solve


def all_shifts(dx_range, dy_range):
    for dy in range(dy_range[0], dy_range[1] + 1):
        for dx in range(dx_range[0], dx_range[1] + 1):
            yield dx, dy


class ShiftCoverageTests(unittest.TestCase):
    def test_zero_range_is_plain_cover(self):
        result = select_patches(
            [(0, 0, 4, 2)], [], [(1, (0, 0, 4, 2))], dx_range=(0, 0), dy_range=(0, 0)
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))

    def test_shift_enlarges_required_patch(self):
        # With dx in [-1, 1] a patch exactly the size of the sensitive area
        # cannot follow the paper; only a wider patch works.
        result = select_patches(
            [(0, 0, 2, 2)], [], [(1, (0, 0, 2, 2))], dx_range=(-1, 1)
        )
        self.assertFalse(result.feasible)
        self.assertIsNotNone(result.witness_shift)
        self.assertGreater(result.witness_exposed_count, 0)

    def test_shifted_large_patch_covers_everywhere(self):
        result = select_patches(
            [(0, 0, 2, 2)], [], [(1, (-1, -1, 3, 3))], dx_range=(-1, 1), dy_range=(-1, 1)
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))

    def test_only_positive_shift_direction(self):
        # dx in [0, 2] lets the mask only move right, so coverage must extend
        # two cells to the left: required region is [-2, 2) x [0, 2).
        result = select_patches(
            [(0, 0, 2, 2)], [], [(1, (-2, 0, 2, 2))], dx_range=(0, 2)
        )
        self.assertTrue(result.feasible)
        result_too_narrow = select_patches(
            [(0, 0, 2, 2)], [], [(1, (0, 0, 2, 2))], dx_range=(0, 2)
        )
        self.assertFalse(result_too_narrow.feasible)

    def test_asymmetric_ranges(self):
        # dx in [-1, 2] widens [0, 2) to [-2, 3).
        result = select_patches(
            [(0, 0, 2, 2)], [], [(1, (-2, 0, 3, 2))], dx_range=(-1, 2)
        )
        self.assertTrue(result.feasible)
        too_narrow = select_patches(
            [(0, 0, 2, 2)], [], [(1, (-2, 0, 2, 2))], dx_range=(-1, 2)
        )
        self.assertFalse(too_narrow.feasible)

    def test_marker_shift_widens_forbidden_band(self):
        # At dx=0 the patch would just touch the marker; at dx=1 it would
        # overlap, so the patch must be excluded for the whole problem.
        result = select_patches(
            [(0, 0, 2, 2)],
            [(2, 0, 4, 2)],
            [(1, (0, 0, 2, 2)), (2, (0, 0, 2, 2))],
            dx_range=(0, 1),
        )
        self.assertFalse(result.feasible)
        self.assertEqual(result.excluded_patches, (1, 2))

    def test_marker_shift_allows_patch_far_away(self):
        # Marker [4,0)-(6,2) is far right; dx in [-1,1] widens its forbidden
        # band to [3, 7), which merely touches the patch edge at x=3.
        result = select_patches(
            [(0, 0, 2, 2)],
            [(4, 0, 6, 2)],
            [(1, (-1, -1, 3, 3))],
            dx_range=(-1, 1),
            dy_range=(-1, 1),
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))
        self.assertEqual(result.excluded_patches, ())

    def test_shifted_cover_needs_two_abutting_patches(self):
        # S = [0,4)x[0,2), dx in [0,2] => required region [-2,4)x[0,2).
        # Patches [-2,1) and [1,4) abut and jointly cover it; neither does alone.
        result = select_patches(
            [(0, 0, 4, 2)],
            [],
            [(1, (-2, 0, 1, 2)), (2, (1, 0, 4, 2))],
            dx_range=(0, 2),
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1, 2))

    def test_every_shift_checked_by_evaluate_subset(self):
        problem = Problem(
            sensitive=[(0, 0, 2, 2)],
            patches=[(1, (-1, -1, 3, 3))],
            dx_range=(-1, 1),
            dy_range=(-1, 1),
        )
        report = evaluate_subset(problem, [1])
        self.assertTrue(report["valid"])
        self.assertEqual(report["shifts_checked"], 9)

    def test_evaluate_subset_finds_bad_shift(self):
        problem = Problem(
            sensitive=[(0, 0, 2, 2)],
            patches=[(1, (0, 0, 2, 2))],
            dx_range=(-1, 1),
            dy_range=(-1, 1),
        )
        report = evaluate_subset(problem, [1])
        self.assertFalse(report["valid"])
        violation = report["first_violation"]
        self.assertIsNotNone(violation)
        self.assertIn(violation["shift"], list(all_shifts((-1, 1), (-1, 1))))


if __name__ == "__main__":
    unittest.main()
