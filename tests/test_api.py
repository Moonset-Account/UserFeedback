"""Public API surface, validation, JSON CLI, and edge cases."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import mask_selector as ms
from mask_selector import Patch, Problem, Rect, Solution, evaluate_subset, select_patches, solve

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RectTests(unittest.TestCase):
    def test_half_open_semantics(self):
        rect = Rect(0, 0, 2, 3)
        self.assertEqual(rect.area, 6)
        self.assertEqual(rect.width, 2)
        self.assertEqual(rect.height, 3)
        self.assertTrue(rect.contains_cell(0, 0))
        self.assertTrue(rect.contains_cell(1, 2))
        self.assertFalse(rect.contains_cell(2, 0))
        self.assertFalse(rect.contains_cell(0, 3))

    def test_abutting_rects_do_not_intersect_but_corner_does_not_either(self):
        self.assertFalse(Rect(0, 0, 2, 2).intersects(Rect(2, 0, 4, 2)))
        self.assertFalse(Rect(0, 0, 2, 2).intersects(Rect(2, 2, 4, 4)))
        self.assertTrue(Rect(0, 0, 2, 2).intersects(Rect(1, 1, 4, 4)))

    def test_degenerate_rect_rejected(self):
        with self.assertRaises(ValueError):
            Rect(0, 0, 0, 1)
        with self.assertRaises(ValueError):
            Rect(0, 1, 1, 1)

    def test_non_integer_coords_rejected(self):
        with self.assertRaises(TypeError):
            Rect(0.0, 0, 1, 1)
        with self.assertRaises(TypeError):
            Rect(True, 0, 1, 1)
        with self.assertRaises(TypeError):
            Rect("0", 0, 1, 1)

    def test_translation(self):
        self.assertEqual(Rect(0, 0, 2, 2).translated(3, -1).as_tuple(), (3, -1, 5, 1))

    def test_cells_are_row_major(self):
        self.assertEqual(
            list(Rect(0, 0, 2, 2).cells()), [(0, 0), (1, 0), (0, 1), (1, 1)]
        )


class ProblemValidationTests(unittest.TestCase):
    def test_too_many_patches_rejected(self):
        patches = [(i, (0, 0, 1, 1)) for i in range(17)]
        with self.assertRaises(ValueError):
            Problem([(0, 0, 1, 1)], [], patches)

    def test_sixteen_patches_accepted(self):
        patches = [(i, (0, 0, 1, 1)) for i in range(16)]
        problem = Problem([(0, 0, 1, 1)], [], patches)
        self.assertEqual(len(problem.patches), 16)

    def test_inverted_range_rejected(self):
        with self.assertRaises(ValueError):
            Problem([(0, 0, 1, 1)], [], [], dx_range=(3, 1))

    def test_bad_range_type_rejected(self):
        with self.assertRaises(TypeError):
            Problem([(0, 0, 1, 1)], [], [], dx_range=(0, 1, 2))

    def test_single_int_range_is_exact_shift(self):
        problem = Problem([(0, 0, 1, 1)], [], [(1, (-2, -2, 3, 3))], dx_range=0, dy_range=0)
        self.assertEqual(problem.dx_range, (0, 0))
        self.assertTrue(solve(problem).feasible)

    def test_bad_patch_shape_rejected(self):
        with self.assertRaises(TypeError):
            Problem([(0, 0, 1, 1)], [], [(1,)])

    def test_solve_requires_problem(self):
        with self.assertRaises(TypeError):
            solve("not a problem")


class SolutionShapeTests(unittest.TestCase):
    def test_as_dict_feasible(self):
        result = select_patches([(0, 0, 1, 1)], [], [(1, (0, 0, 1, 1))])
        data = result.as_dict()
        self.assertEqual(data["feasible"], True)
        self.assertEqual(data["selected"], [1])
        self.assertEqual(data["count"], 1)
        self.assertIsNone(data["witness"])

    def test_as_dict_infeasible_serialisable(self):
        result = select_patches([(0, 0, 2, 1)], [], [(1, (0, 0, 1, 1))])
        data = result.as_dict()
        json.dumps(data)  # must not raise
        self.assertFalse(data["feasible"])
        self.assertEqual(data["witness"]["shift"], [0, 0])
        self.assertEqual(data["witness"]["exposed_count"], 1)

    def test_evaluate_subset_unknown_id(self):
        problem = Problem([(0, 0, 1, 1)], [], [(1, (0, 0, 1, 1))])
        with self.assertRaises(KeyError):
            evaluate_subset(problem, [99])

    def test_evaluate_subset_duplicate_id(self):
        problem = Problem([(0, 0, 1, 1)], [], [(1, (0, 0, 1, 1))])
        with self.assertRaises(ValueError):
            evaluate_subset(problem, [1, 1])

    def test_evaluate_subset_empty_selection(self):
        problem = Problem([(0, 0, 2, 1)], [], [(1, (0, 0, 1, 1))])
        report = evaluate_subset(problem, [])
        self.assertFalse(report["valid"])
        self.assertEqual(report["first_violation"]["exposed_count"], 2)


class OverlapTests(unittest.TestCase):
    def test_overlapping_sensitive_rects_not_double_counted(self):
        # Two overlapping sensitive rects; one patch covers them both.
        result = select_patches(
            [(0, 0, 3, 2), (1, 0, 4, 2)], [], [(1, (0, 0, 4, 2))]
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))

    def test_overlapping_sensitive_exposed_cells_stay_disjoint(self):
        result = select_patches(
            [(0, 0, 3, 1), (2, 0, 5, 1)], [], [(1, (0, 0, 1, 1))]
        )
        self.assertFalse(result.feasible)
        self.assertEqual(result.witness_exposed_count, 4)
        regions = [r.as_tuple() for r in result.witness_exposed_regions]
        # [1,3) and [3,5) were merged because they touch; either way no overlap.
        covered = set()
        for x0, y0, x1, y1 in regions:
            for x in range(x0, x1):
                for y in range(y0, y1):
                    self.assertNotIn((x, y), covered)
                    covered.add((x, y))
        self.assertEqual(covered, {(x, 0) for x in (1, 2, 3, 4)})

    def test_overlapping_sensitive_infeasible_counts_union_once(self):
        result = select_patches(
            [(0, 0, 2, 1), (0, 0, 2, 1)], [], [(1, (0, 0, 1, 1))]
        )
        self.assertFalse(result.feasible)
        self.assertEqual(result.witness_exposed_count, 1)
        self.assertEqual(
            [r.as_tuple() for r in result.witness_exposed_regions], [(1, 0, 2, 1)]
        )

    def test_overlapping_markers(self):
        result = select_patches(
            [(0, 0, 1, 1)],
            [(2, 0, 4, 1), (3, 0, 5, 1)],
            [(1, (0, 0, 1, 1))],
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))

    def test_duplicate_sensitive_rects_do_not_double_area(self):
        # 4 distinct cells, duplicated; one 4-cell patch covers them.
        result = select_patches(
            [(0, 0, 2, 2), (0, 0, 2, 2)], [], [(1, (0, 0, 2, 2))]
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.selected, (1,))


class WitnessCapTests(unittest.TestCase):
    def test_exposed_cells_are_capped_but_count_is_exact(self):
        with mock.patch.object(ms, "MAX_WITNESS_CELLS", 4):
            result = select_patches([(0, 0, 10, 10)], [], [])
        self.assertFalse(result.feasible)
        self.assertTrue(result.witness_exposed_truncated)
        self.assertEqual(len(result.witness_exposed_cells), 4)
        self.assertEqual(result.witness_exposed_count, 100)
        self.assertEqual(
            result.witness_exposed_regions[0].as_tuple(), (0, 0, 10, 10)
        )


class SixteenPatchTests(unittest.TestCase):
    def test_eight_by_two_grid_needs_sixteen(self):
        # A 16-cell ring of sensitive cells, each patch exactly one cell, plus
        # one 16-cell patch that would be ideal but is blocked by a marker.
        sensitive = [(x, y, x + 1, y + 1) for y in range(2) for x in range(8)]
        marker = [(100, 100, 101, 101)]
        patches = [(i + 1, (i % 8, i // 8, i % 8 + 1, i // 8 + 1)) for i in range(16)]
        result = select_patches(sensitive, marker, patches)
        self.assertTrue(result.feasible)
        self.assertEqual(result.count, 16)

    def test_exhaustive_choice_beats_greedy(self):
        # Greedy "largest patch first" takes patch 1 = [0,4) and is then stuck:
        # no remaining patch covers [4,6).  The optimum still exists with two.
        patches = [
            (1, (0, 0, 4, 1)),
            (2, (0, 0, 3, 1)),
            (3, (3, 0, 6, 1)),
        ]
        result = select_patches([(0, 0, 6, 1)], [], patches)
        self.assertTrue(result.feasible)
        self.assertEqual(result.count, 2)
        self.assertEqual(result.selected, (1, 3))
        self.assertTrue(evaluate_subset(Problem([(0, 0, 6, 1)], [], patches), result.selected)["valid"])


class CliTests(unittest.TestCase):
    def _run(self, payload):
        proc = subprocess.run(
            [sys.executable, os.path.join(WORKSPACE, "mask_selector.py"), "--input", "-"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            cwd=WORKSPACE,
            check=False,
        )
        return proc

    def test_cli_feasible(self):
        proc = self._run(
            {
                "sensitive": [[0, 0, 2, 2]],
                "markers": [],
                "patches": [[1, [0, 0, 2, 2]]],
                "dx_range": [0, 0],
                "dy_range": [0, 0],
            }
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["feasible"])
        self.assertEqual(data["selected"], [1])

    def test_cli_infeasible_reports_witness(self):
        proc = self._run(
            {
                "sensitive": [[0, 0, 2, 1]],
                "patches": [{"id": 1, "rect": [0, 0, 1, 1]}],
            }
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertFalse(data["feasible"])
        self.assertEqual(data["witness"]["exposed_regions"], [[1, 0, 2, 1]])

    def test_cli_reads_file(self):
        payload = {
            "sensitive": [[0, 0, 2, 2]],
            "patches": [[5, [0, 0, 2, 2]]],
            "dx_range": 0,
            "dy_range": 0,
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(payload, handle)
            path = handle.name
        try:
            proc = subprocess.run(
                [sys.executable, os.path.join(WORKSPACE, "mask_selector.py"), "-i", path],
                capture_output=True,
                text=True,
                cwd=WORKSPACE,
                check=False,
            )
        finally:
            os.unlink(path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["selected"], [5])


if __name__ == "__main__":
    unittest.main()
