"""Brute-force cross-checks on small random instances.

The reference implementation below is deliberately naive: it enumerates every
subset and every displacement and works on individual cells.  It shares no
solver code with :mod:`mask_selector`.
"""

import itertools
import random
import unittest

import mask_selector as ms


def cells_of(rect):
    x0, y0, x1, y1 = rect
    return {(x, y) for y in range(y0, y1) for x in range(x0, x1)}


def union_cells(rects):
    out = set()
    for rect in rects:
        out |= cells_of(rect)
    return out


def brute_force(problem):
    """Return ``(feasible, selected_ids, best_candidate_ids, covered_area)``."""
    patches = sorted(problem.patches, key=lambda p: p.patch_id)
    sensitive_cells = union_cells([r.as_tuple() for r in problem.sensitive])
    marker_cells = union_cells([r.as_tuple() for r in problem.markers])
    dxs = range(problem.dx_range[0], problem.dx_range[1] + 1)
    dys = range(problem.dy_range[0], problem.dy_range[1] + 1)

    expanded_sensitive = set()
    for (x, y) in sensitive_cells:
        for dx in dxs:
            for dy in dys:
                expanded_sensitive.add((x - dx, y - dy))

    usable = []
    excluded = []
    for patch in patches:
        patch_cells = cells_of(patch.rect.as_tuple())
        forbidden = False
        for (x, y) in marker_cells:
            for dx in dxs:
                for dy in dys:
                    if (x - dx, y - dy) in patch_cells:
                        forbidden = True
                        break
                if forbidden:
                    break
            if forbidden:
                break
        if forbidden:
            excluded.append(patch.patch_id)
        else:
            usable.append(patch)

    def covers_all(selected):
        covered = set()
        for patch in selected:
            covered |= cells_of(patch.rect.as_tuple())
        return expanded_sensitive <= covered

    best = None
    for size in range(len(usable) + 1):
        for combo in itertools.combinations(usable, size):
            if covers_all(combo):
                best = combo
                break
        if best is not None:
            break

    if best is not None:
        return True, tuple(p.patch_id for p in best), (), 0, tuple(excluded)

    best_key = None
    best_candidate = ()
    for size in range(len(usable) + 1):
        for combo in itertools.combinations(usable, size):
            covered = set()
            for patch in combo:
                covered |= cells_of(patch.rect.as_tuple())
            area = len(expanded_sensitive & covered)
            ids = tuple(p.patch_id for p in combo)
            key = (-area, len(combo), ids)
            if best_key is None or key < best_key:
                best_key = key
                best_candidate = ids
    return False, (), best_candidate, -best_key[0], tuple(excluded)


def random_rect(rng, size=6):
    x0 = rng.randint(-3, size)
    y0 = rng.randint(-3, size)
    w = rng.randint(1, 3)
    h = rng.randint(1, 3)
    return (x0, y0, x0 + w, y0 + h)


def random_problem(rng, max_patches=7):
    sensitive = [random_rect(rng) for _ in range(rng.randint(0, 3))]
    markers = [random_rect(rng) for _ in range(rng.randint(0, 2))]
    patches = [(i, random_rect(rng)) for i in range(1, rng.randint(1, max_patches) + 1)]
    dx = (rng.randint(-2, 0), rng.randint(0, 2))
    dy = (rng.randint(-2, 0), rng.randint(0, 2))
    return ms.Problem(sensitive, markers, patches, dx, dy)


class RandomCrossCheckTests(unittest.TestCase):
    def test_random_instances_match_brute_force(self):
        rng = random.Random(2026112901)
        feasible_seen = 0
        infeasible_seen = 0
        for _ in range(220):
            problem = random_problem(rng)
            expected = brute_force(problem)
            result = ms.solve(problem)
            feasible, selected, candidate, _area, excluded = expected
            self.assertEqual(result.feasible, feasible, msg=str(problem))
            self.assertEqual(result.excluded_patches, excluded, msg=str(problem))
            if feasible:
                feasible_seen += 1
                self.assertEqual(result.selected, selected, msg=str(problem))
                report = ms.evaluate_subset(problem, result.selected)
                self.assertTrue(report["valid"], msg=f"{problem} {result}")
            else:
                infeasible_seen += 1
                self.assertEqual(result.candidate, candidate, msg=str(problem))
                self.assertIn(result.witness_shift, self._shifts(problem))
                self._check_witness(problem, result)
        self.assertGreater(feasible_seen, 20)
        self.assertGreater(infeasible_seen, 20)

    def _shifts(self, problem):
        return [
            (dx, dy)
            for dy in range(problem.dy_range[0], problem.dy_range[1] + 1)
            for dx in range(problem.dx_range[0], problem.dx_range[1] + 1)
        ]

    def _check_witness(self, problem, result):
        dx, dy = result.witness_shift
        by_id = {p.patch_id: p for p in problem.patches}
        shifted = []
        for patch_id in result.candidate:
            x0, y0, x1, y1 = by_id[patch_id].rect.as_tuple()
            shifted.append((x0 + dx, y0 + dy, x1 + dx, y1 + dy))
        covered = union_cells(shifted)

        sensitive = union_cells([r.as_tuple() for r in problem.sensitive])
        exposed = sensitive - covered
        self.assertEqual(set(result.witness_exposed_cells), exposed)
        self.assertEqual(result.witness_exposed_count, len(exposed))
        self.assertEqual(result.witness_exposed_truncated, False)
        self.assertEqual(union_cells([r.as_tuple() for r in result.witness_exposed_regions]), exposed)

        markers = union_cells([r.as_tuple() for r in problem.markers])
        self.assertEqual(markers & covered, set())
        self.assertEqual(result.witness_marker_count, 0)

    def test_solver_beats_every_smaller_subset_when_feasible(self):
        rng = random.Random(2026112902)
        for _ in range(60):
            problem = random_problem(rng)
            result = ms.solve(problem)
            if not result.feasible:
                continue
            for size in range(result.count):
                for combo in itertools.combinations(problem.patches, size):
                    ids = tuple(p.patch_id for p in combo)
                    report = ms.evaluate_subset(problem, ids)
                    self.assertFalse(report["valid"], msg=f"{problem} {ids}")

    def test_tie_break_matches_brute_force_on_duplicates(self):
        # Many identical patches; the lexicographically smallest pair must win.
        rng = random.Random(2026112903)
        for _ in range(30):
            ids = rng.sample(range(0, 40), 8)
            patches = [(i, (0, 0, 2, 2)) for i in ids]
            result = ms.select_patches([(0, 0, 2, 2)], [], patches)
            self.assertTrue(result.feasible)
            self.assertEqual(result.selected, (min(ids),))


class WitnessEdgeCaseTests(unittest.TestCase):
    def test_infeasible_witness_points_at_uncoverable_gap(self):
        result = ms.select_patches(
            [(0, 0, 4, 1)], [], [(1, (0, 0, 1, 1)), (2, (3, 0, 4, 1))]
        )
        self.assertFalse(result.feasible)
        self.assertEqual(result.candidate, (1, 2))
        self.assertEqual(result.witness_shift, (0, 0))
        self.assertEqual(
            set(result.witness_exposed_cells), {(1, 0), (2, 0)}
        )
        self.assertEqual(result.witness_exposed_regions[0].as_tuple(), (1, 0, 3, 1))

    def test_infeasible_with_only_marker_blocked_patches(self):
        result = ms.select_patches([(0, 0, 2, 2)], [(0, 0, 1, 1)], [(7, (0, 0, 2, 2))])
        self.assertFalse(result.feasible)
        self.assertEqual(result.candidate, ())
        self.assertEqual(result.excluded_patches, (7,))
        self.assertGreater(result.witness_exposed_count, 0)

    def test_witness_shift_in_range_when_ranges_are_offset(self):
        result = ms.select_patches(
            [(10, 10, 12, 12)], [], [(1, (10, 10, 11, 11))], dx_range=(5, 7), dy_range=(-3, -2)
        )
        self.assertFalse(result.feasible)
        dx, dy = result.witness_shift
        self.assertTrue(5 <= dx <= 7)
        self.assertTrue(-3 <= dy <= -2)

    def test_evaluate_subset_reports_marker_violation(self):
        problem = ms.Problem(
            sensitive=[(0, 0, 2, 2)],
            markers=[(5, 5, 6, 6)],
            patches=[(1, (0, 0, 2, 2)), (2, (5, 5, 6, 6))],
            dx_range=(0, 1),
            dy_range=(0, 1),
        )
        report = ms.evaluate_subset(problem, [1, 2])
        self.assertFalse(report["valid"])
        self.assertGreater(report["first_violation"]["marker_count"], 0)


if __name__ == "__main__":
    unittest.main()
