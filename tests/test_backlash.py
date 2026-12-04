"""Tests for the persistent-gap backlash integrator and timeline replay."""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from focus_review.backlash import (  # noqa: E402
    hand_check,
    recompute_lens_trajectory,
    replay_timeline,
)
from focus_review.model import (  # noqa: E402
    ReviewError,
    ShutterRecord,
    StepRecord,
)
from focus_review.scenarios import DOUBLE_SHORT_TRUTH, build_master_roll  # noqa: E402


def _trace_rows(trajectory):
    return [
        (p.motor_position, p.lens_position, p.gap_phase)
        for p in trajectory.points
    ]


class BacklashMechanicsTests(unittest.TestCase):
    def test_zero_width_is_direct_one_to_one(self):
        trace = hand_check([1, 1, -1], width=0, start_position=0, initial_gap=0)
        self.assertEqual(
            trace,
            [(0, 0, 0), (1, 1, 0), (2, 2, 0), (1, 1, 0)],
        )

    def test_full_reversal_costs_exactly_width_dead_steps(self):
        # w=4, contact on the backward flank (g0=0), x0=10.
        pulses = [1] * 5 + [-1] * 5
        trace = hand_check(pulses, width=4, start_position=10, initial_gap=0)
        expected = [
            (0, 10, 0),
            (1, 10, 1),
            (2, 10, 2),
            (3, 10, 3),
            (4, 10, 4),   # 4th forward pulse only finishes taking up the gap
            (5, 11, 4),   # 5th forward pulse drives the lens
            (4, 11, 3),
            (3, 11, 2),
            (2, 11, 1),
            (1, 11, 0),   # 4th backward pulse closes the full gap
            (0, 10, 0),   # 5th backward pulse drives back home
        ]
        self.assertEqual(trace, expected)

    def test_two_consecutive_short_reversals_reuse_partial_gap(self):
        """The required boundary case: F+3 then B-4 with w=5.

        Both runs are shorter than a full fresh gap stroke; the second run
        first closes the 3-step partial gap opened by the first run, so its
        4th pulse already drives the lens to 99.  A reset-per-reversal model
        would wrongly keep the lens at 100.
        """
        trace = hand_check([1] * 3 + [-1] * 4, width=5, start_position=100, initial_gap=0)
        self.assertEqual(trace, DOUBLE_SHORT_TRUTH["pulse_trace"])
        self.assertEqual(trace[-1], (-1, 99, 0))

        # Explicit contrast with the naive per-reversal full-gap reset model
        # used only as a test oracle to document the regression being fixed.
        def naive_reset_per_run(runs, width, x0):
            x = x0
            for direction, count in runs:
                dead = min(count, width)  # every reversal charges a fresh w
                x += direction * max(0, count - dead)
            return x

        naive_x = naive_reset_per_run([(+1, 3), (-1, 4)], width=5, x0=100)
        self.assertEqual(naive_x, 100)  # naive model misses the one drive step
        self.assertNotEqual(naive_x, trace[-1][1])

    def test_partial_phase_persists_across_three_short_runs(self):
        # w=4: F+3 (g 0->3), B-2 (g 3->1), F+2 (g 1->3), then F+1 finishes
        # take-up (g=4, x still 100) and the next F+1 drives to 101.
        trace = hand_check(
            [1, 1, 1, -1, -1, 1, 1, 1, 1],
            width=4,
            start_position=100,
            initial_gap=0,
        )
        expected = [
            (0, 100, 0),
            (1, 100, 1),
            (2, 100, 2),
            (3, 100, 3),
            (2, 100, 2),
            (1, 100, 1),
            (2, 100, 2),
            (3, 100, 3),
            (4, 100, 4),
            (5, 101, 4),
        ]
        self.assertEqual(trace, expected)

    def test_invariant_and_phase_labels_on_decider_trace(self):
        steps = (
            StepRecord(time=1.0, direction=+1, steps=3),
            StepRecord(time=2.0, direction=-1, steps=4),
        )
        shutters = (
            ShutterRecord("S_A", time=1.5),
            ShutterRecord("S_B", time=2.5),
        )
        traj = replay_timeline(steps, width=5, start_position=100, initial_gap=0,
                               shutters=shutters)
        # Initial point plus 7 pulses.
        self.assertEqual(len(traj.points), 8)
        for p in traj.points:
            self.assertEqual(
                p.lens_position,
                100 + p.motor_position - p.gap_phase + 0,
                msg=f"invariant broken at seq {p.seq}",
            )
        by_seq = {p.seq: p for p in traj.points}
        # R2's first three pulses close the partial gap (take-up); the fourth
        # is genuine backward drive.
        self.assertEqual(by_seq[4].phase, "backward_takeup")
        self.assertEqual(by_seq[5].phase, "backward_takeup")
        self.assertEqual(by_seq[6].phase, "backward_takeup")
        self.assertTrue(by_seq[7].lens_moved)
        self.assertEqual(by_seq[7].phase, "backward_drive")
        self.assertEqual(by_seq[7].lens_position, 99)
        self.assertEqual(traj.shutter_position("S_A"), 100)
        self.assertEqual(traj.shutter_position("S_B"), 99)

    def test_recompute_is_exact_and_serializable(self):
        inp = build_master_roll()
        first = replay_timeline(inp.steps, 5, 100, 0, inp.shutters)
        second = recompute_lens_trajectory(inp.steps, 5, 100, 0, inp.shutters)
        self.assertEqual(first, second)
        # The attached trace must survive a JSON round trip through to_dict.
        payload = json.dumps(first.to_dict())
        self.assertIn("backward_drive", payload)

    def test_shutter_interleaving_and_equal_time_tie_rule(self):
        steps = (StepRecord(time=2.0, direction=+1, steps=10),)
        shutters = (
            ShutterRecord("early", time=1.0),
            ShutterRecord("tie_before", time=2.0, order=-1),
            ShutterRecord("tie_after", time=2.0, order=0),
            ShutterRecord("late", time=3.0),
        )
        traj = replay_timeline(steps, width=2, start_position=0, initial_gap=0,
                               shutters=shutters)
        positions = {s.shutter_id: s.lens_position for s in traj.shutter_states}
        # Before the run: x=0.  At equal timestamp, shutter with order=-1 is
        # evaluated before the step record (x=0); default order puts the step
        # node before the shutter node, so tie_after sees F+10 with w=2:
        # 2 take-up + 8 drive => x=8.  The later shutter also sees x=8.
        self.assertEqual(positions, {
            "early": 0,
            "tie_before": 0,
            "tie_after": 8,
            "late": 8,
        })

    def test_invalid_arguments_raise(self):
        with self.assertRaises(ValueError):
            hand_check([1], width=-1, start_position=0)
        with self.assertRaises(ValueError):
            replay_timeline((), width=2, start_position=0, initial_gap=3)
        with self.assertRaises(ReviewError):
            StepRecord(time=1.0, direction=0, steps=1)
        with self.assertRaises(ReviewError):
            StepRecord(time=1.0, direction=1, steps=0)
        with self.assertRaises(ReviewError):
            ShutterRecord("x", time="now")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main(verbosity=2)
