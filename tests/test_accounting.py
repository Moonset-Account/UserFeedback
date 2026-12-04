"""Tests for the exclusive-CPU accounting module.

Run with::

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cpu_accounting as ca
from _oracle import oracle_bounds


def P(start, end, threads, collectors=(), a="A", b="B"):
    return ca.Problem(start, end, a, b, tuple(collectors), tuple(threads))


def T(tid, initial, events=(), samples=(), cid=None):
    return ca.Thread(tid, cid, initial, tuple(events), tuple(samples))


def E(stack, lo, hi):
    return ca.Event(stack, lo, hi)


def S(k, mode, frames):
    return ca.Sample(k, mode, frames)


class ExclusiveTimeTests(unittest.TestCase):
    def test_whole_window_on_one_stack(self):
        problem = P(0, 10, [T("t", ("A",))])
        result = ca.account(problem)
        self.assertEqual((result.lower, result.upper), (10, 10))
        self.assertEqual(result.min_witness.total_a, 10)
        self.assertEqual(result.min_witness.total_b, 0)

    def test_recursive_frames_credit_only_top(self):
        # Stack A -> A -> B: only the top A executes; the inner frames do not.
        problem = P(0, 6, [T("t", ("A", "A", "B"))])
        self.assertEqual(ca.difference_bounds(problem), (6, 6))

    def test_recursive_below_top_never_credited(self):
        # A -> B -> A: A is on top, B sits between two recursive A frames, so
        # B never runs: A=6, B=0.
        problem = P(0, 6, [T("t", ("A", "B", "A"))])
        self.assertEqual(ca.difference_bounds(problem), (6, 6))

    def test_sleep_interval_not_credited(self):
        problem = P(0, 10, [T("t", ("A",), [E((), 0, 9)])])
        # A runs until the (uncertain) sleep switch, at most the whole window.
        self.assertEqual(ca.difference_bounds(problem), (0, 9))

    def test_sleep_at_start_yields_zero(self):
        problem = P(0, 10, [T("t", ("A",), [E((), 0, 0)])])
        self.assertEqual(ca.difference_bounds(problem), (0, 0))

    def test_alternating_a_and_b_intervals(self):
        # A [0,2) then B [2,5) then A [5,8): A=5, B=3, diff=2.
        problem = P(
            0, 8, [T("t", ("A",), [E(("B",), 2, 2), E(("A",), 5, 5)])]
        )
        self.assertEqual(ca.difference_bounds(problem), (2, 2))

    def test_zero_length_when_two_events_adjacent(self):
        # B occupies exactly [2,3): A=2 (0-2) + 5 (3-8) = 7, B=1.
        problem = P(
            0, 8, [T("t", ("A",), [E(("B",), 2, 2), E(("A",), 3, 3)])]
        )
        self.assertEqual(ca.difference_bounds(problem), (6, 6))

    def test_event_at_last_instant_has_zero_duration(self):
        problem = P(0, 5, [T("t", ("A",), [E(("B",), 4, 4)])])
        # B only owns [4,5) => 1; A owns 4.
        self.assertEqual(ca.difference_bounds(problem), (3, 3))

    def test_multiple_threads_sum_independently(self):
        problem = P(
            0, 10,
            [T("t1", ("A",)), T("t2", ("B",))],
        )
        self.assertEqual(ca.difference_bounds(problem), (0, 0))

    def test_two_threads_different_functions(self):
        problem = P(
            0, 10,
            [T("t1", ("A",), [E(("B",), 4, 4)]), T("t2", ("A",))],
        )
        # t1: A=4, B=6 -> -2; t2: A=10 -> +10; total diff = 8.
        self.assertEqual(ca.difference_bounds(problem), (8, 8))


class OrderingAndRangeTests(unittest.TestCase):
    def test_strict_ordering_within_ranges(self):
        # Both events must be placed in [0,1]; they must differ.
        problem = P(
            0, 6,
            [T("t", ("A",), [E(("B",), 0, 1), E(("A",), 0, 1)])],
        )
        # Only legal assignments: (0,1) or (1,? impossible since second must be >1
        # within [0,1]) => (0,1). A=[0,1), B=[1,2), A=[2,6): A=5, B=1, diff=4.
        self.assertEqual(ca.difference_bounds(problem), (4, 4))

    def test_unsatisfiable_order_is_infeasible(self):
        problem = P(
            0, 4,
            [T("t", ("A",), [E(("B",), 3, 3), E(("A",), 0, 0)])],
        )
        with self.assertRaises(ca.InfeasibleProblemError):
            ca.account(problem)

    def test_event_out_of_window_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            ca.Event(("A",), 0, 6) and P(0, 5, [T("t", ("A",), [E(("B",), 0, 6)])])

    def test_event_lo_gt_hi_rejected(self):
        with self.assertRaises(ValueError):
            ca.Event(("A",), 5, 2)

    def test_wide_range_span_of_bounds(self):
        # Switch to B happens once, at any instant in [0,7]: A runs for
        # [0,x), B for [x,8), so diff = 2*x - 8 over x in 0..7 => [-8, 6].
        problem = P(0, 8, [T("t", ("A",), [E(("B",), 0, 7)])])
        lower, upper = ca.difference_bounds(problem)
        self.assertEqual(lower, -8)
        self.assertEqual(upper, 6)
        self.assertLess(lower, upper)


class SamplingTests(unittest.TestCase):
    def test_top_sample_orders_switch_after_tick(self):
        # Switch A -> (B,A) happens in [0,3]; a top sample at instant 2 sees
        # B, so the switch occurs at x in {0,1,2}.  A=[0,x), B=[x,6):
        # diff = 2*x - 6 over x in 0..2 => [-6, -2].  Sampling narrows but
        # does not pin the exact instant.
        problem = P(
            0, 6,
            [T("t", ("A",), [E(("B", "A"), 0, 3)],
              [S(2, "top", ("B",))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        self.assertEqual(ca.difference_bounds(problem), (-6, -2))

    def test_full_sample_requires_whole_stack(self):
        # Same switch, but the full-stack sample at 2 requires (B,A) exactly,
        # so x in {0,1,2} -> diff in [-6, -2].
        problem = P(
            0, 6,
            [T("t", ("A",), [E(("B", "A"), 0, 4)],
              [S(2, "full", ("B", "A"))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        self.assertEqual(ca.difference_bounds(problem), (-6, -2))

    def test_full_sample_mismatch_is_infeasible(self):
        problem = P(
            0, 6,
            [T("t", ("A",), [E(("B", "A"), 0, 4)],
              [S(2, "full", ("B",))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        with self.assertRaises(ca.InfeasibleProblemError):
            ca.account(problem)

    def test_sleep_at_tick_is_infeasible(self):
        problem = P(
            0, 6,
            [T("t", ("A",), [E((), 2, 2)], [S(3, "top", ("A",))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        with self.assertRaises(ca.InfeasibleProblemError):
            ca.account(problem)

    def test_tick_off_window_is_infeasible(self):
        problem = P(
            0, 6,
            [T("t", ("A",), (), [S(6, "top", ("A",))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        with self.assertRaises(ca.InfeasibleProblemError):
            ca.account(problem)

    def test_tick_coinciding_with_event_sees_new_stack(self):
        # Left-closed: a stack switched at instant 2 is already in force at 2.
        # Sample at 2 requires top B, so the switch x is in {0,1,2} -> [-6,-2].
        problem = P(
            0, 6,
            [T("t", ("A",), [E(("B",), 0, 4)], [S(2, "top", ("B",))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        self.assertEqual(ca.difference_bounds(problem), (-6, -2))
        # An event pinned exactly at 2 would make instant 2 already B; verify
        # that such a sample is accepted (left-closed) and the value is fixed.
        pinned = P(0, 6, [T("t", ("A",), [E(("B",), 2, 2)])])
        self.assertEqual(ca.difference_bounds(pinned), (-2, -2))

    def test_period_greater_than_one(self):
        # Period 2, phase 0 -> ticks 0,2,4,6. Sample at k=1 (instant 2) top B;
        # switch in [1,3] so x in {1,2}: diff = 2*x - 8 over x in 1..2 -> [-6,-4].
        problem = P(
            0, 8,
            [T("t", ("A",), [E(("B",), 1, 3)], [S(1, "top", ("B",))], cid="c")],
            [ca.Collector("c", 2, (0,))],
        )
        self.assertEqual(ca.difference_bounds(problem), (-6, -4))

    def test_two_samples_share_the_same_tick_instant(self):
        # k=0 and k=3 with period 1 hit instants 0 and 3 independently.
        problem = P(
            0, 6,
            [T("t", ("A",), [E(("B",), 3, 3)],
              [S(0, "top", ("A",)), S(3, "full", ("B",))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        self.assertEqual(ca.difference_bounds(problem), (0, 0))

    def test_sleep_and_wake_are_sampled(self):
        # A [0,2), sleep [2,4), A [4,7); ticks at 1 (top A) and 5 (top A).
        problem = P(
            0, 7,
            [T("t", ("A",), [E((), 2, 2), E(("A",), 4, 4)],
              [S(1, "top", ("A",)), S(5, "top", ("A",))], cid="c")],
            [ca.Collector("c", 1, (0,))],
        )
        self.assertEqual(ca.difference_bounds(problem), (5, 5))

    def test_negative_window_coordinates(self):
        problem = P(-5, 1, [T("t", ("A",), [E(("B",), -3, 0)])])
        self.assertEqual(ca.difference_bounds(problem), (-2, 4))

    def test_sleep_then_wake_bounds(self):
        # Starts asleep; wakes to A at some x in [2,4]: diff = 6 - x -> [2,4].
        problem = P(0, 6, [T("t", (), [E(("A",), 2, 4)])])
        self.assertEqual(ca.difference_bounds(problem), (2, 4))


class PhaseSharingTests(unittest.TestCase):
    def test_threads_share_collector_phase(self):
        # One collector, phases {0,1}.  t1 switches A -> B exactly at 1, so a
        # top sample at tick 0 must land at/after instant 1, forcing phase 1;
        # t2 must therefore share phase 1.  Phase 0 would sample instant 0,
        # where t1's top is still A, so the sample would be violated.
        problem = P(
            0, 4,
            [
                T("t1", ("A",), [E(("B",), 1, 1)], [S(0, "top", ("B",))], cid="c"),
                T("t2", ("C",), (), [S(0, "top", ("C",))], cid="c"),
            ],
            [ca.Collector("c", 2, (0, 1))],
        )
        result = ca.account(problem)
        # t1: A=[0,1), B=[1,4) -> A 1, B 3, diff -2; t2 all C -> 0.
        self.assertEqual((result.lower, result.upper), (-2, -2))
        self.assertEqual(result.min_witness.phases, {"c": 1})
        self.assertEqual(result.max_witness.phases, {"c": 1})

    def test_phase_shared_but_no_common_feasible_phase(self):
        problem = P(
            0, 4,
            [
                T("t1", ("A",), (), [S(0, "top", ("B",))], cid="c"),
                T("t2", ("B",), (), [S(0, "full", ("A",))], cid="c"),
            ],
            [ca.Collector("c", 2, (0, 1))],
        )
        # t1 needs tick 0 with top B but is A the whole time -> infeasible.
        with self.assertRaises(ca.InfeasibleProblemError):
            ca.account(problem)

    def test_phase_affects_window_membership(self):
        # Phase 5 with period 1 puts every tick at 5+ -> outside [0,4).
        problem = P(
            0, 4,
            [T("t", ("A",), (), [S(0, "top", ("A",))], cid="c")],
            [ca.Collector("c", 1, (0, 5))],
        )
        result = ca.account(problem)
        self.assertEqual(result.min_witness.phases, {"c": 0})

    def test_independent_collectors(self):
        problem = P(
            0, 4,
            [
                T("t1", ("A",), (), [S(0, "top", ("A",))], cid="c1"),
                T("t2", ("B",), (), [S(0, "top", ("B",))], cid="c2"),
            ],
            [ca.Collector("c1", 1, (0,)), ca.Collector("c2", 1, (0,))],
        )
        result = ca.account(problem)
        self.assertEqual(result.min_witness.phases, {"c1": 0, "c2": 0})

    def test_collector_without_threads_is_kept(self):
        problem = P(
            0, 4,
            [T("t", ("A",))],
            [ca.Collector("unused", 2, (0, 1))],
        )
        result = ca.account(problem)
        self.assertEqual(set(result.min_witness.phases), {"unused"})


class WitnessAndFormatTests(unittest.TestCase):
    def test_witnesses_replay_consistently(self):
        problem = P(0, 8, [T("t", ("A",), [E(("B",), 0, 7)])])
        result = ca.account(problem)
        self.assertTrue(ca.verify_witness(problem, result.min_witness))
        self.assertTrue(ca.verify_witness(problem, result.max_witness))

    def test_format_witness_contains_segments(self):
        problem = P(0, 8, [T("t", ("A",), [E((), 2, 2)])])
        text = ca.format_witness(ca.account(problem).max_witness)
        self.assertIn("[0, 2)", text)
        self.assertIn("(sleep)", text)
        self.assertIn("difference =", text)

    def test_tampered_witness_is_rejected(self):
        problem = P(0, 8, [T("t", ("A",), [E(("B",), 4, 4)])])
        result = ca.account(problem)
        bad = ca.Witness(
            phases=result.min_witness.phases,
            threads=tuple(
                ca.ThreadSolution(
                    thread_id=s.thread_id,
                    collector_id=s.collector_id,
                    phase=s.phase,
                    event_instants=(5,),
                    segments=s.segments,
                    function_times=s.function_times,
                    time_a=s.time_a,
                    time_b=s.time_b,
                    difference=s.difference,
                )
                for s in result.min_witness.threads
            ),
            total_a=result.min_witness.total_a,
            total_b=result.min_witness.total_b,
            difference=result.min_witness.difference,
        )
        self.assertFalse(ca.verify_witness(problem, bad))


class ValidationTests(unittest.TestCase):
    def test_bad_window(self):
        with self.assertRaises(ValueError):
            P(5, 5, [])

    def test_duplicate_thread_ids(self):
        with self.assertRaises(ValueError):
            P(0, 4, [T("t", ("A",)), T("t", ("B",))])

    def test_unknown_collector_reference(self):
        with self.assertRaises(ValueError):
            P(0, 4, [T("t", ("A",), (), [S(0, "top", ("A",))], cid="missing")])

    def test_duplicate_collector_ids(self):
        with self.assertRaises(ValueError):
            P(0, 4, [], [ca.Collector("c", 1, (0,)), ca.Collector("c", 1, (1,))])

    def test_bad_sample_mode(self):
        with self.assertRaises(ValueError):
            ca.Sample(0, "side", ("A",))

    def test_top_sample_must_have_one_frame(self):
        with self.assertRaises(ValueError):
            ca.Sample(0, "top", ("A", "B"))

    def test_sampled_thread_needs_collector(self):
        with self.assertRaises(ValueError):
            T("t", ("A",), (), [S(0, "top", ("A",))])

    def test_non_problem_type(self):
        with self.assertRaises(TypeError):
            ca.account(None)


class OracleCrossCheckTests(unittest.TestCase):
    """Random small instances checked against the independent brute force."""

    def _random(self, rng):
        stacks = [
            (), ("A",), ("B",), ("C",), ("A", "B"), ("A", "A"), ("B", "A"),
            ("C", "A", "B"), ("C", "B"),
        ]
        start = rng.choice([0, 1])
        end = start + rng.randint(2, 4)
        collectors = []
        for i in range(rng.randint(0, 2)):
            collectors.append(
                ca.Collector(
                    f"c{i}",
                    rng.randint(1, 3),
                    tuple(rng.sample(range(-2, 4), rng.randint(1, 2))),
                )
            )
        threads = []
        for ti in range(rng.randint(1, 2)):
            cid = rng.choice(collectors).collector_id if collectors and rng.random() < 0.6 else None
            initial = rng.choice(stacks)
            events = []
            for _ in range(rng.randint(0, 2)):
                lo = rng.randint(start, end - 1)
                hi = rng.randint(lo, end - 1)
                events.append(ca.Event(rng.choice(stacks), lo, hi))
            samples = []
            if cid is not None:
                collector = next(c for c in collectors if c.collector_id == cid)
                for _ in range(rng.randint(0, 2)):
                    mode = rng.choice(["top", "full"])
                    frames = ("A",) if mode == "top" else rng.choice(stacks)
                    if not frames:
                        frames = ("A",)
                    samples.append(ca.Sample(rng.randint(0, 3), mode, frames))
            threads.append(ca.Thread(f"t{ti}", cid, initial, tuple(events), tuple(samples)))
        return ca.Problem(start, end, "A", "B", tuple(collectors), tuple(threads))

    def test_matches_bruteforce(self):
        import random

        rng = random.Random(20261205)
        feasible = 0
        for _ in range(120):
            problem = self._random(rng)
            expected = oracle_bounds(problem)
            if expected is None:
                with self.assertRaises(ca.InfeasibleProblemError):
                    ca.account(problem)
                continue
            result = ca.account(problem)
            self.assertEqual((result.lower, result.upper), expected)
            self.assertTrue(ca.verify_witness(problem, result.min_witness))
            self.assertTrue(ca.verify_witness(problem, result.max_witness))
            feasible += 1
        self.assertGreater(feasible, 40)


if __name__ == "__main__":
    unittest.main()
