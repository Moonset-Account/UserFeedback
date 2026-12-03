"""Unit tests for fiber_match.

Run with:  python3 -m unittest discover -s tests -v
"""

import itertools
import math
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fiber_match import (  # noqa: E402
    MatchConfig,
    MatchStatus,
    Placement,
    Point,
    Rect,
    Scan,
    Transform,
    compare,
    compare_scans,
    orientations,
)


def transformed(points, transform):
    """Apply a Transform to raw (x, y, kind) triples."""

    result = []
    for x, y, kind in points:
        u, v = transform.apply_xy(x, y)
        result.append((u, v, kind))
    return result


BASE = [
    (0, 0, "knot"),
    (11, 4, "loop"),
    (3, 17, "knot"),
    (21, 9, "loop"),
    (7, 25, "knot"),
    (30, 14, "loop"),
    (2, 33, "knot"),
    (41, 6, "loop"),
]


def pair_set(placement):
    return {(pair.a_index, pair.b_index) for pair in placement.pairs}


def brute_force_best(points_a, points_b, tolerance=0, metric="euclidean"):
    """Independent reference implementation for tiny inputs."""

    a = [Point(*p) for p in points_a]
    b = [Point(*p) for p in points_b]

    def distance(dx, dy):
        if metric == "euclidean":
            return math.sqrt(dx * dx + dy * dy)
        return max(abs(dx), abs(dy))

    offsets = [
        (ox, oy)
        for ox in range(-tolerance, tolerance + 1)
        for oy in range(-tolerance, tolerance + 1)
        if distance(ox, oy) <= tolerance
    ]

    def maximum_matching(edges):
        adjacency = [
            [j for j in range(len(b)) if (i, j) in edges] for i in range(len(a))
        ]
        matched_right = [-1] * len(b)

        def augment(u, seen):
            for v in adjacency[u]:
                if v in seen:
                    continue
                seen.add(v)
                if matched_right[v] == -1 or augment(matched_right[v], seen):
                    matched_right[v] = u
                    return True
            return False

        count = 0
        for u in range(len(a)):
            if augment(u, set()):
                count += 1
        return count

    best = 0
    for mirrored in (False, True):
        for turns in range(4):
            linear = Transform(mirrored, turns)
            oriented = [(*linear.linear(p.x, p.y), p.kind) for p in a]
            candidates = set()
            for ax, ay, akind in oriented:
                for bp in b:
                    if bp.kind != akind:
                        continue
                    for ox, oy in offsets:
                        candidates.add((bp.x - ax + ox, bp.y - ay + oy))
            for dx, dy in candidates:
                edges = {
                    (i, j)
                    for i, (ax, ay, akind) in enumerate(oriented)
                    for j, bp in enumerate(b)
                    if bp.kind == akind
                    and distance(bp.x - (ax + dx), bp.y - (ay + dy)) <= tolerance
                }
                best = max(best, maximum_matching(edges))
    return best


class TransformTests(unittest.TestCase):
    def test_inverse_round_trip_all_orientations(self):
        for mirrored in (False, True):
            for turns in range(4):
                transform = Transform(mirrored, turns, 13, -7)
                for x in range(-4, 5):
                    for y in range(-4, 5):
                        u, v = transform.apply_xy(x, y)
                        self.assertEqual(transform.inverse_xy(u, v), (x, y))

    def test_eight_distinct_orientations(self):
        seen = set()
        for transform in orientations():
            seen.add((transform.mirrored, transform.quarter_turns))
        self.assertEqual(len(seen), 8)

    def test_quarter_turn_is_counter_clockwise(self):
        self.assertEqual(Transform(False, 1).apply_xy(1, 0), (0, -1))
        self.assertEqual(Transform(False, 2).apply_xy(1, 1), (-1, -1))
        self.assertEqual(Transform(False, 3).apply_xy(1, 0), (0, 1))

    def test_mirror_is_about_the_y_axis_before_turning(self):
        self.assertEqual(Transform(True, 0).apply_xy(2, 3), (-2, 3))

    def test_quarter_turns_normalised(self):
        self.assertEqual(Transform(False, -1).quarter_turns, 3)
        self.assertEqual(Transform(False, 8).quarter_turns, 0)


class RectAndVisibilityTests(unittest.TestCase):
    def test_rect_is_closed(self):
        rect = Rect(0, 0, 5, 5)
        self.assertTrue(rect.contains(0, 0))
        self.assertTrue(rect.contains(5, 5))
        self.assertFalse(rect.contains(6, 5))
        self.assertFalse(rect.contains(5, 6))

    def test_negative_coordinates_are_valid(self):
        rect = Rect(-10, -10, -1, -1)
        self.assertTrue(rect.contains(-5, -5))
        self.assertFalse(rect.contains(0, 0))

    def test_empty_rect_is_a_point(self):
        rect = Rect.from_xywh(3, 4, 0, 0)
        self.assertEqual((rect.x_min, rect.y_min, rect.x_max, rect.y_max), (3, 4, 3, 4))

    def test_no_window_means_whole_plane(self):
        scan = Scan([(0, 0, "k")], windows=())
        self.assertTrue(scan.is_visible(100, -100))

    def test_window_restricts_visibility(self):
        scan = Scan([(0, 0, "k"), (50, 0, "k")], windows=[Rect.from_xywh(0, 0, 10, 10)])
        self.assertEqual(scan.visible_indices(), (0,))

    def test_multiple_windows_union(self):
        scan = Scan(
            [(0, 0, "k"), (20, 0, "k"), (40, 0, "k")],
            windows=[Rect.from_xywh(0, 0, 5, 5), Rect(15, 0, 25, 5)],
        )
        self.assertEqual(scan.visible_indices(), (0, 1))

    def test_occlusion_beats_window(self):
        scan = Scan(
            [(2, 2, "k")],
            windows=[Rect.from_xywh(0, 0, 10, 10)],
            blocked=[Rect.from_xywh(1, 1, 3, 3)],
        )
        self.assertFalse(scan.is_visible(2, 2))

    def test_rect_validation(self):
        with self.assertRaises(ValueError):
            Rect(5, 0, 4, 1)
        with self.assertRaises(ValueError):
            Rect.from_xywh(0, 0, -1, 2)
        with self.assertRaises(TypeError):
            Rect(0.0, 0, 1, 1)


class ExactMatchTests(unittest.TestCase):
    def test_pure_translation(self):
        transform = Transform(False, 0, 40, -15)
        b = transformed(BASE, transform)
        result = compare_scans(Scan(BASE), Scan(b))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, len(BASE))
        self.assertEqual(len(result.placements), 1)
        self.assertEqual(result.placements[0].transform, transform)
        self.assertEqual(pair_set(result.placements[0]), set(enumerate(range(len(BASE)))))
        self.assertTrue(result.is_certain)

    def test_every_orientation_is_recovered(self):
        for mirrored in (False, True):
            for turns in range(4):
                transform = Transform(mirrored, turns, 123, -211)
                b = transformed(BASE, transform)
                result = compare_scans(Scan(BASE), Scan(b), MatchConfig(tolerance=0))
                self.assertIs(result.status, MatchStatus.CERTAIN)
                self.assertEqual(result.best_count, len(BASE))
                self.assertEqual(result.placements[0].transform, transform)
                for pair in result.placements[0].pairs:
                    self.assertEqual(pair.distance, 0.0)

    def test_pairs_reference_original_indices(self):
        b = transformed(BASE, Transform(False, 0, 5, 5))
        result = compare_scans(Scan(BASE), Scan(b), MatchConfig(tolerance=0))
        for pair in result.placements[0].pairs:
            self.assertEqual((pair.a.x, pair.a.y, pair.a.kind), BASE[pair.a_index])
            self.assertEqual((pair.b.x, pair.b.y, pair.b.kind), b[pair.b_index])

    def test_type_must_agree(self):
        a = [(0, 0, "knot"), (5, 5, "knot"), (9, 1, "knot")]
        b = [(0, 0, "loop"), (5, 5, "loop"), (9, 1, "loop")]
        result = compare_scans(Scan(a), Scan(b), MatchConfig(evidence_threshold=2))
        self.assertIs(result.status, MatchStatus.NO_MATCH)
        self.assertEqual(result.best_count, 0)

    def test_mixed_types_register_per_type(self):
        a = [(0, 0, "knot"), (5, 0, "knot"), (2, 4, "loop")]
        b = [(10, 0, "knot"), (15, 0, "knot"), (12, 4, "loop")]
        result = compare_scans(Scan(a), Scan(b), MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, 3)

    def test_one_to_one_never_reuses_a_point(self):
        a = [(0, 0, "k"), (5, 0, "k"), (10, 0, "k")]
        b = [(0, 0, "k")]
        result = compare_scans(Scan(a), Scan(b), MatchConfig(tolerance=0))
        self.assertEqual(result.best_count, 1)
        self.assertEqual(len(result.placements[0].pairs), 1)

    def test_duplicate_points_are_counted_once_each(self):
        a = [(0, 0, "k"), (0, 0, "k")]
        b = [(0, 0, "k"), (0, 0, "k")]
        result = compare_scans(Scan(a), Scan(b), MatchConfig(tolerance=0, evidence_threshold=2))
        self.assertEqual(result.best_count, 2)
        indices = {(p.a_index, p.b_index) for p in result.placements[0].pairs}
        self.assertEqual(len({i for i, _ in indices}), 2)
        self.assertEqual(len({j for _, j in indices}), 2)

    def test_empty_inputs(self):
        self.assertIs(
            compare_scans(Scan([]), Scan([])).status, MatchStatus.NO_MATCH
        )
        self.assertIs(
            compare_scans(Scan(BASE), Scan([])).status, MatchStatus.NO_MATCH
        )

    def test_all_points_hidden(self):
        scan = Scan([(1, 1, "k")], blocked=[Rect(0, 0, 2, 2)])
        result = compare_scans(scan, Scan([(1, 1, "k")]), MatchConfig(evidence_threshold=1))
        self.assertIs(result.status, MatchStatus.NO_MATCH)
        self.assertEqual(result.best_count, 0)


class ToleranceTests(unittest.TestCase):
    def test_exact_tolerance_boundary_is_inclusive(self):
        # With the transform pinned to the identity, every matched pair has a
        # residual error of (3, 4), Euclidean distance exactly 5.  Distinct
        # types force the intended pairing, isolating the tolerance boundary.
        a = [(0, 0, "a"), (12, 1, "b"), (3, 20, "c")]
        b = [(3, 4, "a"), (15, 5, "b"), (6, 24, "c")]
        pinned = Rect(0, 0, 0, 0)
        result = compare_scans(
            Scan(a), Scan(b), MatchConfig(tolerance=5, translation_box=pinned)
        )
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, 3)
        measured = sorted(pair.distance for pair in result.placements[0].pairs)
        self.assertEqual(measured, [5.0, 5.0, 5.0])
        just_under = compare_scans(
            Scan(a), Scan(b), MatchConfig(tolerance=4.999, translation_box=pinned)
        )
        self.assertIs(just_under.status, MatchStatus.NO_MATCH)
        self.assertEqual(just_under.best_count, 0)

    def test_tolerance_absorbs_small_jitter(self):
        a = [(0, 0, "k"), (8, 3, "k"), (4, 11, "k"), (17, 6, "k")]
        b = [(1, 0, "k"), (9, 3, "k"), (4, 12, "k"), (18, 6, "k")]
        result = compare_scans(Scan(a), Scan(b), MatchConfig(tolerance=1))
        self.assertIs(result.status, MatchStatus.AMBIGUOUS if len(result.placements) > 1 else result.status)
        self.assertEqual(result.best_count, 4)
        for pair in result.placements[0].pairs:
            self.assertLessEqual(pair.distance, 1.0)

    def test_euclidean_and_chebyshev_differ_diagonally(self):
        # Every pair is offset by (3, 3): Euclidean distance ~4.243, Chebyshev
        # distance 3.  Pinning the transform also keeps the test about the
        # metric rather than about coincidental other placements.
        a = [(0, 0, "k"), (20, 4, "k"), (7, 30, "k")]
        b = [(3, 3, "k"), (23, 7, "k"), (10, 33, "k")]
        pinned = Rect(0, 0, 0, 0)
        euclidean = compare_scans(
            Scan(a),
            Scan(b),
            MatchConfig(tolerance=4, translation_box=pinned),
        )
        self.assertIs(euclidean.status, MatchStatus.NO_MATCH)
        self.assertEqual(euclidean.best_count, 0)
        chebyshev = compare_scans(
            Scan(a),
            Scan(b),
            MatchConfig(tolerance=3, metric="chebyshev", translation_box=pinned),
        )
        self.assertIs(chebyshev.status, MatchStatus.CERTAIN)
        self.assertEqual(chebyshev.best_count, 3)
        self.assertEqual(chebyshev.placements[0].pairs[0].distance, 3.0)

    def test_tolerance_zero_requires_exact_coordinates(self):
        a = [(0, 0, "k"), (5, 1, "k"), (2, 7, "k")]
        b = [(1, 0, "k"), (6, 1, "k"), (3, 7, "k")]  # shifted by one
        result = compare_scans(
            Scan(a),
            Scan(b),
            MatchConfig(tolerance=0, evidence_threshold=1, translation_box=Rect(0, 0, 0, 0)),
        )
        self.assertEqual(result.best_count, 0)

    def test_missing_evidence_below_threshold(self):
        result = compare_scans(
            Scan(BASE),
            Scan(transformed(BASE[:2], Transform(False, 0, 9, 9))),
            MatchConfig(tolerance=0, evidence_threshold=5),
        )
        self.assertIs(result.status, MatchStatus.NO_MATCH)
        self.assertEqual(result.best_count, 2)


class TranslationBoundTests(unittest.TestCase):
    def test_max_translation_excludes_large_shifts(self):
        b = transformed(BASE, Transform(False, 0, 500, 0))
        result = compare_scans(
            Scan(BASE), Scan(b), MatchConfig(tolerance=0, max_translation=50)
        )
        self.assertIs(result.status, MatchStatus.NO_MATCH)
        self.assertEqual(result.best_count, 0)

    def test_max_translation_inclusive(self):
        b = transformed(BASE, Transform(False, 0, 50, -50))
        result = compare_scans(
            Scan(BASE), Scan(b), MatchConfig(tolerance=0, max_translation=50)
        )
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, len(BASE))

    def test_translation_box(self):
        b = transformed(BASE, Transform(False, 0, 30, 30))
        inside = Rect(0, 0, 40, 40)
        result = compare_scans(
            Scan(BASE), Scan(b), MatchConfig(tolerance=0, translation_box=inside)
        )
        self.assertIs(result.status, MatchStatus.CERTAIN)
        outside = Rect(0, 0, 29, 40)
        blocked = compare_scans(
            Scan(BASE), Scan(b), MatchConfig(tolerance=0, translation_box=outside)
        )
        self.assertIs(blocked.status, MatchStatus.NO_MATCH)

    def test_tolerance_still_applies_inside_the_box(self):
        b = transformed(BASE, Transform(False, 0, 30, 30))
        result = compare_scans(
            Scan(BASE),
            Scan(b),
            MatchConfig(tolerance=1, translation_box=Rect(29, 29, 31, 31)),
        )
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.placements[0].transform.dx, 30)


class WindowAndOcclusionTests(unittest.TestCase):
    def test_point_outside_window_is_not_matchable(self):
        # The only coordinate-compatible counterpart of A[0] sits outside B's
        # window, so it must not be paired.
        a = [(0, 0, "k"), (10, 10, "k")]
        b = [(100, 0, "k"), (110, 10, "k")]
        b_scan = Scan(b, windows=[Rect.from_xywh(105, 0, 20, 20)])
        self.assertFalse(b_scan.is_visible(b_scan.points[0].x, b_scan.points[0].y))
        result = compare_scans(Scan(a), b_scan, MatchConfig(tolerance=0, evidence_threshold=1))
        self.assertEqual(result.best_count, 1)
        self.assertEqual(pair_set(result.placements[0]), {(1, 1)})

    def test_point_inside_occlusion_is_not_matchable(self):
        a = [(0, 0, "k"), (5, 5, "k")]
        b = [(0, 0, "k"), (5, 5, "k")]
        b_scan = Scan(b, blocked=[Rect(4, 4, 6, 6)])
        result = compare_scans(
            Scan(a),
            b_scan,
            MatchConfig(tolerance=0, evidence_threshold=1, translation_box=Rect(0, 0, 0, 0)),
        )
        self.assertEqual(result.best_count, 1)
        self.assertEqual(pair_set(result.placements[0]), {(0, 0)})

    def test_hidden_counterpart_does_not_block_certainty(self):
        # A[1] projects into B's fold: its absence is excusable, not evidence.
        a = [(0, 0, "k"), (4, 1, "k"), (2, 6, "k"), (7, 5, "k"), (99, 99, "k")]
        b = [(0, 0, "k"), (4, 1, "k"), (2, 6, "k"), (7, 5, "k")]
        b_scan = Scan(b, blocked=[Rect(95, 95, 105, 105)])
        result = compare_scans(Scan(a), b_scan, MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, 4)
        self.assertEqual(result.placements[0].unexplained_a, ())

    def test_occluded_point_does_not_create_a_shadow_match(self):
        # A point hidden in B must not be silently "explained" away for a
        # transform that does not actually place it there.
        a = [(0, 0, "k"), (1, 0, "k"), (2, 1, "k"), (9, 9, "k")]
        b = [(0, 0, "k"), (1, 0, "k"), (2, 1, "k")]
        b_scan = Scan(b, blocked=[Rect(8, 8, 10, 10)])
        result = compare_scans(Scan(a), b_scan, MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, 3)

    def test_outside_windows_point_is_not_missing_evidence(self):
        a = [(0, 0, "k"), (5, 0, "k"), (9, 1, "k"), (200, 0, "k")]
        a_scan = Scan(a, windows=[Rect.from_xywh(0, 0, 20, 20)])
        b = [(0, 0, "k"), (5, 0, "k"), (9, 1, "k")]
        result = compare_scans(a_scan, Scan(b), MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, 3)

    def test_different_windows_make_a_point_absent_in_both_directions(self):
        a = [(0, 0, "k"), (5, 0, "k"), (2, 3, "k"), (500, 0, "k")]
        b = [(0, 0, "k"), (5, 0, "k"), (2, 3, "k")]
        a_scan = Scan(a)  # sees everything
        b_scan = Scan(b, windows=[Rect.from_xywh(-10, -10, 20, 20)])
        result = compare_scans(a_scan, b_scan, MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.placements[0].unexplained, ())


class AmbiguityTests(unittest.TestCase):
    def test_mirror_symmetric_page_is_ambiguous(self):
        points = [(-6, 0, "k"), (6, 0, "k"), (-3, 8, "k"), (3, 8, "k"), (-9, 4, "k"), (9, 4, "k")]
        result = compare_scans(Scan(points), Scan(points), MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.AMBIGUOUS)
        self.assertEqual(result.best_count, 6)
        signatures = [frozenset(pair_set(p)) for p in result.placements]
        self.assertGreater(len(set(signatures)), 1)
        for placement in result.placements:
            self.assertTrue(placement.globally_consistent)
        self.assertIsNone(result.best_pairings)

    def test_two_translations_tie_for_a_repeating_pattern(self):
        tile = [(0, 0, "k"), (4, 1, "k"), (1, 4, "k"), (7, 6, "k")]
        b = list(tile) + [(x + 40, y, k) for x, y, k in tile]
        result = compare_scans(Scan(tile), Scan(b), MatchConfig(tolerance=0, evidence_threshold=3))
        self.assertIs(result.status, MatchStatus.AMBIGUOUS)
        self.assertEqual(result.best_count, 4)
        shifts = {(p.transform.dx, p.transform.dy) for p in result.placements}
        self.assertIn((0, 0), shifts)
        self.assertIn((40, 0), shifts)

    def test_ambiguity_only_counts_the_highest_score(self):
        # Two placements at 4 explain different halves; a third at 3 exists.
        tile = [(0, 0, "k"), (3, 1, "k"), (1, 5, "k"), (6, 2, "k")]
        b = list(tile) + [(x + 60, y + 9, k) for x, y, k in tile]
        result = compare_scans(Scan(tile), Scan(b), MatchConfig(tolerance=0, evidence_threshold=3))
        self.assertEqual(result.best_count, 4)
        for placement in result.placements:
            self.assertEqual(placement.count, 4)

    def test_rotationally_symmetric_square_is_ambiguous(self):
        points = [(0, 0, "k"), (5, 0, "k"), (5, 5, "k"), (0, 5, "k"), (2, 3, "k")]
        result = compare_scans(Scan(points), Scan(points), MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.AMBIGUOUS)
        self.assertEqual(result.best_count, 5)

    def test_identical_sets_have_no_spurious_duplicates(self):
        # A generic asymmetric set has one winner, not multiple transforms that
        # happen to produce the same pair set.
        result = compare_scans(Scan(BASE), Scan(BASE), MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(len(result.placements), 1)
        self.assertEqual(result.placements[0].transform, Transform())


class LocalPatchTests(unittest.TestCase):
    def test_local_windows_agree_but_page_does_not(self):
        # Left patch identical, right patch offset by (3, 2); each patch alone
        # registers perfectly, but no single transform explains both.
        left = [(0, 0, "k"), (5, 1, "k"), (2, 7, "k"), (9, 4, "k"), (11, 9, "k")]
        right = [(200, 0, "k"), (204, 2, "k"), (201, 6, "k")]
        a = left + right
        b = list(left) + [(x + 3, y + 2, k) for x, y, k in right]
        result = compare_scans(
            Scan(a),
            Scan(b),
            MatchConfig(tolerance=0, evidence_threshold=3),
        )
        self.assertIsNot(result.status, MatchStatus.CERTAIN)
        self.assertIsNone(result.best_pairings)
        self.assertEqual(result.best_count, 5)
        for placement in result.placements:
            self.assertFalse(placement.globally_consistent)
            self.assertTrue(placement.unexplained)

    def test_unique_local_winner_is_partial_not_certain(self):
        # Five points must share one transform; three others are mirrored in B.
        shared = [(0, 0, "k"), (5, 1, "k"), (2, 7, "k"), (9, 3, "k"), (11, 8, "k")]
        extra = [(200, 0, "k"), (205, 1, "k"), (202, 7, "k")]
        a = shared + extra
        b = list(shared) + [(-x, y, "k") for x, y, _ in extra]
        result = compare_scans(
            Scan(a), Scan(b), MatchConfig(tolerance=0, evidence_threshold=3)
        )
        self.assertIs(result.status, MatchStatus.PARTIAL)
        self.assertTrue(result.placements[0].globally_consistent is False)
        self.assertEqual(result.best_count, len(shared))
        self.assertTrue(result.placements[0].unexplained_a)

    def test_global_consistency_can_be_waived_explicitly(self):
        shared = [(0, 0, "k"), (5, 1, "k"), (2, 7, "k"), (9, 3, "k"), (11, 8, "k")]
        extra = [(200, 0, "k"), (205, 1, "k"), (202, 7, "k")]
        a = shared + extra
        b = list(shared) + [(-x, y, "k") for x, y, _ in extra]
        result = compare_scans(
            Scan(a),
            Scan(b),
            MatchConfig(
                tolerance=0,
                evidence_threshold=3,
                require_global_consistency=False,
            ),
        )
        self.assertIs(result.status, MatchStatus.CERTAIN)

    def test_excused_points_do_not_turn_a_page_match_partial(self):
        # Genuine page match over six points.  B holds one extra point hidden
        # by A's fold occlusion; A holds one extra point lying outside B's
        # scan window.  Each absence is excusable, so the match stays certain.
        core = [
            (0, 0, "k"),
            (6, 1, "k"),
            (2, 9, "k"),
            (13, 5, "k"),
            (17, 2, "k"),
            (21, 11, "k"),
        ]
        a = core + [(400, 100, "k")]
        b = core + [(500, 500, "k")]
        a_scan = Scan(a, blocked=[Rect(495, 495, 505, 505)])
        b_scan = Scan(b, windows=[Rect.from_xywh(-20, -20, 60, 60)])
        # A's extra point projects outside B's window; B's extra point
        # projects into A's fold occlusion.
        self.assertFalse(b_scan.is_visible(400, 100))
        self.assertFalse(a_scan.is_visible(500, 500))
        result = compare_scans(
            a_scan, b_scan, MatchConfig(tolerance=0, evidence_threshold=3)
        )
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, len(core))
        self.assertEqual(result.placements[0].unexplained, ())


class DeterminismAndInputTests(unittest.TestCase):
    def test_repeated_runs_are_identical(self):
        a = [(0, 0, "k"), (3, 7, "l"), (9, 2, "k"), (11, 10, "l")]
        b = [(x + 100, y - 4, t) for x, y, t in a]
        first = compare_scans(Scan(a), Scan(b), MatchConfig(tolerance=0))
        second = compare_scans(Scan(a), Scan(b), MatchConfig(tolerance=0))
        self.assertEqual(first, second)

    def test_scan_accepts_plain_triples(self):
        self.assertEqual(Scan([(1, 2, "k")]).points[0], Point(1, 2, "k"))

    def test_compare_wrapper(self):
        b = transformed(BASE, Transform(False, 0, 4, 4))
        result = compare(BASE, b, config=MatchConfig(tolerance=0))
        self.assertIs(result.status, MatchStatus.CERTAIN)
        self.assertEqual(result.best_count, len(BASE))

    def test_bad_point_type(self):
        with self.assertRaises(TypeError):
            Point(1.5, 2, "k")
        with self.assertRaises(TypeError):
            Point(1, 2, ["unhashable"])

    def test_bad_config(self):
        with self.assertRaises(ValueError):
            MatchConfig(tolerance=-1)
        with self.assertRaises(ValueError):
            MatchConfig(tolerance=float("nan"))
        with self.assertRaises(ValueError):
            MatchConfig(metric="manhattan")
        with self.assertRaises(ValueError):
            MatchConfig(evidence_threshold=0)
        with self.assertRaises(ValueError):
            MatchConfig(max_translation=-3)

    def test_status_is_string_enum(self):
        self.assertEqual(MatchStatus.CERTAIN.value, "certain_match")
        self.assertEqual(str(MatchStatus.AMBIGUOUS.value), "ambiguous_match")


class AgreementWithBruteForceTests(unittest.TestCase):
    def _check(self, a, b, tolerance, metric):
        expected = brute_force_best(a, b, tolerance, metric)
        result = compare_scans(
            Scan(a),
            Scan(b),
            MatchConfig(tolerance=tolerance, metric=metric, evidence_threshold=1),
        )
        self.assertEqual(result.best_count, expected, (a, b, tolerance, metric))

    def test_randomised_exact(self):
        random.seed(101)
        for _ in range(40):
            n = random.randint(2, 4)
            a = [(random.randint(0, 4), random.randint(0, 4), random.choice("ab")) for _ in range(n)]
            b = [(random.randint(0, 4), random.randint(0, 4), random.choice("ab")) for _ in range(n)]
            self._check(a, b, 0, "euclidean")

    def test_randomised_tolerant_chebyshev(self):
        random.seed(202)
        for _ in range(30):
            n = random.randint(2, 4)
            a = [(random.randint(0, 4), random.randint(0, 4), random.choice("ab")) for _ in range(n)]
            b = [(random.randint(0, 5), random.randint(0, 5), random.choice("ab")) for _ in range(n)]
            self._check(a, b, 1, "chebyshev")

    def test_brute_force_agrees_on_constructed_sets(self):
        self._check(BASE, transformed(BASE, Transform(True, 1, 77, -9)), 0, "euclidean")
        self._check(BASE, transformed(BASE, Transform(False, 2, 5, 3)), 1, "euclidean")


if __name__ == "__main__":
    unittest.main()
