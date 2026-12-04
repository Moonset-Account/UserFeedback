"""End-to-end tests for the global review solver on local synthetic rolls."""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from focus_review.backlash import recompute_lens_trajectory  # noqa: E402
from focus_review.model import (  # noqa: E402
    PhotoRecord,
    ReviewError,
    ReviewInput,
    ShutterRecord,
    StepRecord,
)
from focus_review.scenarios import (  # noqa: E402
    MASTER_TRUTH,
    build_ambiguous_roll,
    build_double_short_roll,
    build_master_roll,
)
from focus_review.solver import review, time_window_candidates  # noqa: E402


class DoubleShortRollTests(unittest.TestCase):
    def test_fixed_interpretation_gives_unique_correct_attribution(self):
        result = review(build_double_short_roll())
        self.assertTrue(result.feasible, msg=result.diagnostics)
        self.assertEqual(result.feasible_widths, (5,))
        self.assertEqual(result.solution_shape_count, 1)
        self.assertEqual(result.interpretation_count, 1)

        pa = result.attribution("P_A")
        pb = result.attribution("P_B")
        self.assertTrue(pa.unique)
        self.assertTrue(pb.unique)
        self.assertEqual(pa.possible_shutters, ("S_A",))
        self.assertEqual(pb.possible_shutters, ("S_B",))

        # Unique attribution must carry a recomputable trajectory.
        self.assertIsNotNone(pa.trajectory)
        traj = pa.trajectory
        self.assertEqual((traj.width, traj.start_position, traj.initial_gap), (5, 100, 0))
        self.assertEqual(traj.shutter_position("S_A"), 100)
        self.assertEqual(traj.shutter_position("S_B"), 99)

        recomputed = recompute_lens_trajectory(
            build_double_short_roll().steps,
            traj.width,
            traj.start_position,
            traj.initial_gap,
            build_double_short_roll().shutters,
        )
        self.assertEqual(recomputed, traj)
        # The same canonical trace backs the other unique photo.
        self.assertIs(pb.trajectory, pa.trajectory)

    def test_phase_enumeration_keeps_attribution_unique_but_width_ambiguous(self):
        result = review(build_double_short_roll(enumerate_phase=True))
        self.assertTrue(result.feasible)
        # Several (width, initial phase, start position) shapes reproduce the
        # two exact anchor positions; the shutter attribution is unchanged.
        self.assertEqual(result.feasible_widths, (3, 4, 5))
        self.assertEqual(result.solution_shape_count, 6)
        self.assertEqual(result.attribution("P_A").possible_shutters, ("S_A",))
        self.assertEqual(result.attribution("P_B").possible_shutters, ("S_B",))
        for attr in result.attributions:
            self.assertTrue(attr.unique)
            traj = attr.trajectory
            self.assertIsNotNone(traj)
            again = recompute_lens_trajectory(
                build_double_short_roll(enumerate_phase=True).steps,
                traj.width,
                traj.start_position,
                traj.initial_gap,
                build_double_short_roll(enumerate_phase=True).shutters,
            )
            self.assertEqual(again.points, traj.points)


class MasterRollTests(unittest.TestCase):
    def setUp(self):
        self.result = review(build_master_roll())

    def test_global_shared_width_is_unique(self):
        self.assertTrue(self.result.feasible, msg=self.result.diagnostics)
        # Candidates were (3,4,5,6); the joint anchors only admit w=5.
        self.assertEqual(self.result.feasible_widths, (5,))
        # Four shapes: the w=5,g0=0 truth plus independent swaps of the two
        # equal-position shutter pairs (S3/S4 at 100, S5/S6 at 96).
        self.assertEqual(self.result.solution_shape_count, 4)
        self.assertEqual(self.result.interpretation_count, 4)

    def test_anchored_photos_are_unique_with_truth_trajectory(self):
        for pid, sid in MASTER_TRUTH["assignment"].items():
            attr = self.result.attribution(pid)
            expected_unique = pid in ("P1", "P2", "P7")
            self.assertEqual(attr.unique, expected_unique, msg=pid)
            if expected_unique:
                self.assertEqual(attr.possible_shutters, (sid,))
                self.assertIsNotNone(attr.trajectory)
                self.assertEqual(
                    attr.trajectory.shutter_position(sid),
                    MASTER_TRUTH["shutter_positions"][sid],
                )

        # Hand-derived shutter positions across the whole interleaved roll.
        canon = self.result.canonical_trajectory
        self.assertIsNotNone(canon)
        for sid, pos in MASTER_TRUTH["shutter_positions"].items():
            self.assertEqual(canon.shutter_position(sid), pos, msg=sid)

        # Canonical witness is the ground-truth parameter triple.
        self.assertEqual(
            (canon.width, canon.start_position, canon.initial_gap), (5, 100, 0)
        )
        recomputed = recompute_lens_trajectory(
            build_master_roll().steps, 5, 100, 0, build_master_roll().shutters
        )
        self.assertEqual(recomputed, canon)

    def test_indistinguishable_equal_position_pairs_stay_ambiguous(self):
        # P3/P4 may be S3 or S4 (both lens=100); P5/P6 may be S5 or S6
        # (both lens=96).  Per the spec, ambiguous photos get no trajectory.
        self.assertEqual(self.result.attribution("P3").possible_shutters, ("S3", "S4"))
        self.assertEqual(self.result.attribution("P4").possible_shutters, ("S3", "S4"))
        self.assertEqual(self.result.attribution("P5").possible_shutters, ("S5", "S6"))
        self.assertEqual(self.result.attribution("P6").possible_shutters, ("S5", "S6"))
        for pid in ("P3", "P4", "P5", "P6"):
            attr = self.result.attribution(pid)
            self.assertFalse(attr.unique)
            self.assertIsNone(attr.trajectory)
            self.assertTrue(attr.elimination_reasons)  # decoy candidates explained

    def test_order_review_recovers_chronology(self):
        order = self.result.order_review
        self.assertIsNotNone(order)
        self.assertTrue(order.input_order_matches_canonical)
        self.assertTrue(order.input_order_compatible_with_any_legal)
        self.assertEqual(order.inversions, ())
        self.assertEqual(
            tuple(e.photo_id for e in order.canonical_sequence),
            ("P1", "P2", "P3", "P4", "P5", "P6", "P7"),
        )
        self.assertEqual(
            tuple(e.shutter_id for e in order.canonical_sequence),
            ("S1", "S2", "S3", "S4", "S5", "S6", "S7"),
        )

    def test_report_is_json_serializable(self):
        payload = json.dumps(self.result.to_dict())
        decoded = json.loads(payload)
        self.assertTrue(decoded["feasible"])
        self.assertEqual(decoded["feasible_widths"], [5])
        # possible_shutters are id strings, never record objects.
        self.assertEqual(decoded["possible_map"]["P1"], ["S1"])


class GlobalCalibrationSharingTests(unittest.TestCase):
    def test_per_photo_width_freedom_is_narrowed_by_joint_roll(self):
        """Independently picking a width per frame would admit wrong widths.

        For P1's exact S1 anchor several (width, phase) local explanations
        exist; only the whole roll's shared constraints leave w=5.
        """
        inp = build_master_roll()
        # Local oracle: widths for which P1 -> S1 alone has some legal x0.
        local_widths = set()
        for w in inp.gap_candidates:
            for g0 in range(0, w + 1):
                traj = recompute_lens_trajectory(inp.steps, w, 0, g0, inp.shutters)
                y = traj.shutter_position("S1")
                lo = max(inp.start_position_range[0], 100 - y)
                hi = min(inp.start_position_range[1], 100 - y)
                if lo <= hi:
                    local_widths.add(w)
        self.assertGreater(local_widths, {5})  # per-frame choice is under-constrained
        result = review(inp)
        self.assertEqual(set(result.feasible_widths), {5})

    def test_conflicting_scale_anchors_make_roll_infeasible(self):
        inp = build_double_short_roll()
        # Replace P_B's anchor with an interval unreachable under the given
        # start range and step history.
        photos = list(inp.photos)
        photos[1] = PhotoRecord(
            "P_B", candidate_shutters=("S_A", "S_B"), scale_interval=(200, 200)
        )
        bad = ReviewInput(
            steps=inp.steps,
            shutters=inp.shutters,
            photos=tuple(photos),
            gap_candidates=inp.gap_candidates,
            start_position_range=inp.start_position_range,
            initial_gap=inp.initial_gap,
        )
        result = review(bad)
        self.assertFalse(result.feasible)
        self.assertEqual(result.solution_shape_count, 0)
        self.assertTrue(any("P_B" in d for d in result.diagnostics))
        self.assertEqual(result.attribution("P_B").possible_shutters, ())
        self.assertIsNone(result.canonical_trajectory)

    def test_matching_contention_is_infeasible_under_one_shutter_one_photo(self):
        steps = (StepRecord(time=1.0, direction=+1, steps=2),)
        shutters = (ShutterRecord("S", time=1.5),)
        photos = (
            PhotoRecord("P1", candidate_shutters=("S",)),
            PhotoRecord("P2", candidate_shutters=("S",)),
        )
        inp = ReviewInput(
            steps=steps, shutters=shutters, photos=photos,
            gap_candidates=(1,), start_position_range=(0, 10), initial_gap=0,
        )
        result = review(inp)
        self.assertFalse(result.feasible)
        self.assertTrue(
            any("one-to-one" in d or "matching" in d for d in result.diagnostics),
            result.diagnostics,
        )

    def test_empty_candidate_list_is_reported(self):
        inp = ReviewInput(
            steps=(),
            shutters=(ShutterRecord("S", time=1.0),),
            photos=(PhotoRecord("P0", candidate_shutters=()),),
            gap_candidates=(1,),
            start_position_range=(0, 10),
        )
        result = review(inp)
        self.assertFalse(result.feasible)
        self.assertTrue(any("no candidate" in d for d in result.diagnostics))


class BoundaryAndOrderOptionTests(unittest.TestCase):
    def test_start_range_and_interval_boundaries_are_inclusive(self):
        # w=1: the single F pulse is exactly the gap stroke; lens stays at x0.
        steps = (StepRecord(time=1.0, direction=+1, steps=1),)
        shutters = (ShutterRecord("S", time=2.0),)

        # x0 pinned to the lower bound of the start range.
        inp = ReviewInput(
            steps=steps, shutters=shutters,
            photos=(PhotoRecord("P", ("S",), scale_interval=(5, 5)),),
            gap_candidates=(1,), start_position_range=(5, 5), initial_gap=0,
        )
        result = review(inp)
        self.assertTrue(result.feasible, result.diagnostics)
        self.assertEqual(result.attribution("P").possible_shutters, ("S",))
        self.assertEqual(result.canonical_trajectory.shutter_position("S"), 5)

        # Scale interval [5,6] with start range [0,10] gives two x0 values;
        # the canonical witness deterministically picks the lower bound.
        inp2 = ReviewInput(
            steps=steps, shutters=shutters,
            photos=(PhotoRecord("P", ("S",), scale_interval=(5, 6)),),
            gap_candidates=(1,), start_position_range=(0, 10), initial_gap=0,
        )
        r2 = review(inp2)
        self.assertTrue(r2.feasible)
        self.assertEqual(r2.solution_shape_count, 1)
        self.assertEqual(r2.interpretation_count, 2)
        self.assertEqual(r2.solutions[0].start_low, 5)
        self.assertEqual(r2.solutions[0].start_high, 6)
        self.assertEqual(r2.canonical_trajectory.start_position, 5)
        self.assertEqual(r2.canonical_trajectory.shutter_position("S"), 5)

        # The same anchor is incompatible with a start range above the interval.
        inp3 = ReviewInput(
            steps=steps, shutters=shutters,
            photos=(PhotoRecord("P", ("S",), scale_interval=(5, 5)),),
            gap_candidates=(1,), start_position_range=(6, 7), initial_gap=0,
        )
        self.assertFalse(review(inp3).feasible)

    def test_enforce_input_order_prunes_crossed_matchings(self):
        inp = build_ambiguous_roll()
        free = review(inp)
        self.assertEqual(free.solution_shape_count, 16)
        self.assertEqual(free.attribution("Q1").possible_shutters, ("A", "B"))

        ordered = review(
            ReviewInput(
                steps=inp.steps,
                shutters=inp.shutters,
                photos=inp.photos,
                gap_candidates=inp.gap_candidates,
                start_position_range=inp.start_position_range,
                enforce_input_order=True,
            )
        )
        self.assertTrue(ordered.feasible)
        # Only the Q1->A, Q2->B chronology survives for each (w, g0).
        self.assertEqual(ordered.solution_shape_count, 8)
        self.assertEqual(ordered.attribution("Q1").possible_shutters, ("A",))
        self.assertEqual(ordered.attribution("Q2").possible_shutters, ("B",))
        self.assertTrue(ordered.order_review.input_order_matches_canonical)

    def test_ambiguous_roll_attaches_no_trajectory_but_result_has_canonical(self):
        result = review(build_ambiguous_roll())
        self.assertTrue(result.feasible)
        for pid in ("Q1", "Q2"):
            attr = result.attribution(pid)
            self.assertFalse(attr.unique)
            self.assertIsNone(attr.trajectory)
        self.assertIsNotNone(result.canonical_trajectory)
        # Canonical (lexicographically first) matching is Q1->A at lens 0
        # (shutter A precedes the F+10 run at t=1.0) and Q2->B at lens 8.
        self.assertEqual(result.canonical_trajectory.shutter_position("A"), 0)
        self.assertEqual(result.canonical_trajectory.shutter_position("B"), 8)

    def test_time_window_candidates_helper(self):
        shutters = (
            ShutterRecord("S1", time=1.0),
            ShutterRecord("S2", time=2.0),
            ShutterRecord("S3", time=3.0),
        )
        self.assertEqual(
            time_window_candidates(2.1, shutters, 0.15), ("S2",)
        )
        self.assertEqual(
            time_window_candidates(2.1, shutters, 1.0), ("S2", "S3")
        )
        with self.assertRaises(ValueError):
            time_window_candidates(1.0, shutters, -0.1)


class InputValidationTests(unittest.TestCase):
    def test_unknown_candidate_shutter_raises(self):
        with self.assertRaises(ReviewError):
            ReviewInput(
                steps=(),
                shutters=(ShutterRecord("S", time=1.0),),
                photos=(PhotoRecord("P", ("NOPE",)),),
                gap_candidates=(1,),
                start_position_range=(0, 1),
            )

    def test_duplicate_shutter_ids_raise(self):
        with self.assertRaises(ReviewError):
            ReviewInput(
                steps=(),
                shutters=(ShutterRecord("S", time=1.0), ShutterRecord("S", time=2.0)),
                photos=(),
                gap_candidates=(1,),
                start_position_range=(0, 1),
            )

    def test_bad_ranges_and_widths_raise(self):
        base = dict(
            steps=(), shutters=(), photos=(), gap_candidates=(1,),
            start_position_range=(0, 1),
        )
        with self.assertRaises(ReviewError):
            ReviewInput(**{**base, "start_position_range": (5, 2)})
        with self.assertRaises(ReviewError):
            ReviewInput(**{**base, "gap_candidates": (-1,)})
        with self.assertRaises(ReviewError):
            ReviewInput(**{**base, "gap_candidates": ()})
        with self.assertRaises(ReviewError):
            ReviewInput(**{**base, "initial_gap": 5, "gap_candidates": (2,)})

    def test_from_dict_round_trip(self):
        inp = build_master_roll()
        restored = ReviewInput.from_dict(json.loads(json.dumps(inp.to_dict())))
        result_a = review(inp)
        result_b = review(restored)
        self.assertEqual(
            {k: v for k, v in result_a.possible_map.items()},
            {k: v for k, v in result_b.possible_map.items()},
        )
        self.assertEqual(result_b.feasible_widths, (5,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
