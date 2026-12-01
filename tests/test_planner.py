"""Planner behaviour: legality, optimality, infeasibility, and limits."""

import random
import unittest

from tape_merge import (
    NO_EMPTY_TAPE,
    NO_PLAN,
    OK,
    PlanError,
    Record,
    Segment,
    plan_merge,
    plan_tapes,
)
from tape_merge.verify import brute_force_best, validate_plan


def seg(tape, position, pairs, size=None):
    records = tuple(Record(k, s) for k, s in pairs)
    return Segment(tape, position, len(records) if size is None else size, records)


def random_case(seed, n_runs=None, tape_options=(2, 3, 4), allow_read_only=True):
    rng = random.Random(seed)
    tapes = rng.choice(tape_options)
    n_runs = n_runs if n_runs is not None else rng.randint(2, 8)
    read_only = []
    if allow_read_only and rng.random() < 0.45:
        count = rng.randint(1, tapes - 1) if tapes > 1 else 0
        read_only = sorted(rng.sample(range(tapes), count))
    segs = []
    per_tape = [0] * tapes
    seq = 0
    for _ in range(n_runs):
        tape = rng.randrange(tapes)
        count = rng.randint(1, 3)
        keys = sorted(rng.sample(range(1, 80), count))
        pairs = [(key, seq + i) for i, key in enumerate(keys)]
        seq += count
        size = rng.choice([count, count + 3, 2 * count])
        segs.append(seg(tape, per_tape[tape], pairs, size))
        per_tape[tape] += 1
    return segs, tapes, read_only


class SingleRunTests(unittest.TestCase):
    def test_single_run_is_its_own_result(self):
        segs = [seg(0, 0, [(1, 1), (2, 2), (3, 3)])]
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, OK)
        self.assertEqual(plan.copy_bytes, 0)
        self.assertEqual(plan.load_count, 0)
        self.assertEqual(plan.step_count, 0)
        self.assertEqual(plan.result_tape, 0)
        self.assertEqual([r.seq for r in plan.result_records], [1, 2, 3])
        self.assertEqual(plan.final_segment_count, 1)
        validate_plan(plan)

    def test_single_run_on_read_only_tape_still_succeeds(self):
        segs = [seg(1, 0, [(1, 1), (2, 2)])]
        plan = plan_merge(segs, tape_count=3, read_only=[1])
        self.assertEqual(plan.result, OK)
        self.assertEqual(plan.result_tape, 1)
        self.assertEqual(plan.copy_bytes, 0)


class InfeasibilityTests(unittest.TestCase):
    def test_no_empty_tape(self):
        # 4 tapes, all hold runs.
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)]),
                seg(2, 0, [(3, 3)]), seg(3, 0, [(4, 4)])]
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, NO_EMPTY_TAPE)
        self.assertIsNotNone(plan.infeasibility)
        self.assertEqual(plan.infeasibility.kind, NO_EMPTY_TAPE)
        self.assertEqual(plan.infeasibility.empty_tape, ())
        self.assertEqual(plan.steps, ())
        self.assertIsNone(plan.result_tape)
        validate_plan(plan)

    def test_no_empty_tape_beats_other_reasons(self):
        # Every tape loaded, even if all were read-only: "no empty tape" wins.
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)]),
                seg(2, 0, [(3, 3)]), seg(3, 0, [(4, 4)])]
        plan = plan_merge(segs, tape_count=4, read_only=[0, 1, 2, 3])
        self.assertEqual(plan.result, NO_EMPTY_TAPE)

    def test_empty_tape_but_all_empty_tapes_read_only(self):
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)])]
        plan = plan_merge(segs, tape_count=4, read_only=[2, 3])
        self.assertEqual(plan.result, NO_PLAN)
        self.assertEqual(plan.infeasibility.kind, NO_PLAN)
        self.assertEqual(plan.infeasibility.empty_tape, (2, 3))
        self.assertEqual(plan.infeasibility.empty_writable, ())
        validate_plan(plan)

    def test_empty_tape_but_runs_on_one_tape_only(self):
        segs = [seg(0, 0, [(1, 1)]), seg(0, 1, [(3, 2)])]
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, NO_PLAN)
        self.assertIn("two readable tapes", plan.infeasibility.detail)
        validate_plan(plan)

    def test_two_runs_left_on_one_tape_cannot_merge(self):
        # Each step reads one head run per input tape, so two runs that end up
        # on the *same* tape can never be merged with each other.  With three
        # tapes this makes 2+2 runs unreachable; a fourth tape rescues it.
        segs = [
            seg(0, 0, [(1, 1)]), seg(0, 1, [(3, 2)]),
            seg(1, 0, [(2, 3)]), seg(1, 1, [(4, 4)]),
        ]
        three = plan_merge(segs, tape_count=3)
        self.assertEqual(three.result, NO_PLAN)
        self.assertEqual(three.infeasibility.empty_tape, (2,))
        validate_plan(three)

        four = plan_merge(segs, tape_count=4)
        self.assertEqual(four.result, OK)
        self.assertEqual([r.seq for r in four.result_records], [1, 3, 2, 4])
        validate_plan(four)
        for step in four.steps:
            # Never two heads from the same tape in one step.
            tapes = [t for t, _p, _u in step.inputs]
            self.assertEqual(len(tapes), len(set(tapes)))

    def test_empty_tape_but_only_one_writable_output_and_too_many_runs(self):
        # Three read-only tapes with two runs each; the only writable tape is
        # empty.  A single writable output cannot consume both runs of two
        # read-only tapes while also being reloaded: after the first merge the
        # output tape is no longer empty, and no other tape may become output.
        segs = [
            seg(0, 0, [(1, 1)]), seg(0, 1, [(4, 2)]),
            seg(1, 0, [(2, 3)]), seg(1, 1, [(5, 4)]),
            seg(2, 0, [(3, 5)]), seg(2, 1, [(6, 6)]),
        ]
        plan = plan_merge(segs, tape_count=4, read_only=[0, 1, 2])
        self.assertEqual(plan.result, NO_PLAN)
        self.assertEqual(plan.infeasibility.empty_tape, (3,))
        self.assertEqual(plan.infeasibility.empty_writable, (3,))
        validate_plan(plan)


class SimpleMergeTests(unittest.TestCase):
    def test_two_runs_two_tapes(self):
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)])]
        plan = plan_merge(segs, tape_count=3)
        self.assertEqual(plan.result, OK)
        self.assertEqual(plan.copy_bytes, 2)
        self.assertEqual(plan.load_count, 1)
        self.assertEqual([r.seq for r in plan.result_records], [1, 2])
        validate_plan(plan)

    def test_three_way_merge_single_pass(self):
        segs = [seg(0, 0, [(1, 1), (4, 2)]),
                seg(1, 0, [(2, 3), (5, 4)]),
                seg(2, 0, [(3, 5), (6, 6)])]
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, OK)
        self.assertEqual(plan.step_count, 1)
        self.assertEqual(plan.load_count, 1)
        self.assertEqual(plan.copy_bytes, 6)
        self.assertEqual([r.seq for r in plan.result_records],
                         [1, 3, 5, 2, 4, 6])
        validate_plan(plan)

    def test_stable_tie_break_by_original_seq(self):
        segs = [seg(0, 0, [(5, 9), (7, 10)]),
                seg(1, 0, [(5, 1), (6, 2)])]
        plan = plan_merge(segs, tape_count=3)
        self.assertEqual([r.seq for r in plan.result_records], [1, 9, 2, 10])
        validate_plan(plan)

    def test_input_tape_is_not_reused_as_output(self):
        # Tape 0 holds two runs: after the first merge it still holds one run,
        # so it may not be loaded as output during the same pass.
        segs = [seg(0, 0, [(1, 1)]), seg(0, 1, [(9, 2)]),
                seg(1, 0, [(2, 3)])]
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, OK)
        validate_plan(plan)
        for step in plan.steps:
            self.assertNotIn(step.output_tape, [t for t, _p, _u in step.inputs])

    def test_output_tape_receives_multiple_groups(self):
        # seed 10: three passes, the first two each receive two groups on the
        # same loaded output tape before it is reloaded elsewhere.
        segs, tapes, read_only = random_case(10, n_runs=7, tape_options=(3,),
                                             allow_read_only=False)
        plan = plan_merge(segs, tapes, read_only=read_only)
        self.assertEqual(plan.result, OK)
        multi = [p for p in plan.passes if len(p.steps) > 1]
        self.assertTrue(multi, "expected a pass with several merge groups")
        for p in multi:
            self.assertEqual({plan.steps[i].output_tape for i in p.steps},
                             {p.output_tape})
            self.assertGreaterEqual(len(p.groups), 2)
        validate_plan(plan)


class OptimalityTests(unittest.TestCase):
    def test_random_cases_match_brute_force(self):
        checked = 0
        for seed in range(180):
            segs, tapes, read_only = random_case(seed)
            plan = plan_merge(segs, tapes, read_only=read_only)
            best = brute_force_best(segs, tapes, read_only)
            if plan.result == OK:
                validate_plan(plan)
                self.assertEqual(plan.evaluation.as_tuple(), best,
                                 "seed %d: plan %r vs brute force %r"
                                 % (seed, plan.evaluation.as_tuple(), best))
            else:
                self.assertIsNone(best, "seed %d: solver said %s but a plan exists"
                                  % (seed, plan.result))
            checked += 1
        self.assertEqual(checked, 180)

    def test_bytes_dominate_loads(self):
        # This layout has a 3-load plan copying 43 bytes and a 4-load plan
        # copying 39 bytes.  Minimising bytes first must pick (39, 4).
        segs = [
            seg(3, 0, [(18, 0), (60, 1)], size=6),
            seg(0, 0, [(68, 2)], size=2),
            seg(2, 0, [(19, 3), (71, 4)], size=6),
            seg(2, 1, [(14, 5)], size=2),
            seg(2, 2, [(18, 6)], size=1),
            seg(2, 3, [(25, 7)], size=1),
        ]
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, OK)
        self.assertEqual(plan.evaluation.as_tuple(), (39, 4))
        self.assertEqual(brute_force_best(segs, 4), (39, 4))
        validate_plan(plan)

    def test_no_final_consolidation_copy(self):
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)])]
        plan = plan_merge(segs, tape_count=4)
        # Total input bytes = 2; a final copy would make 4.
        self.assertEqual(plan.copy_bytes, 2)


class LimitsTests(unittest.TestCase):
    def test_more_than_eight_runs_rejected(self):
        segs = [seg(i % 2, i // 2, [(i + 1, i + 1)]) for i in range(9)]
        with self.assertRaises(PlanError):
            plan_merge(segs, tape_count=4)

    def test_five_tapes_rejected(self):
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)])]
        with self.assertRaises(PlanError):
            plan_merge(segs, tape_count=5)

    def test_bad_read_only_tape(self):
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)])]
        with self.assertRaises(PlanError):
            plan_merge(segs, tape_count=3, read_only=[9])

    def test_eight_runs_over_three_tapes_is_feasible(self):
        # 8 runs spread 3/3/2 over tapes 0..2 with tape 3 empty: forces at
        # least two passes and exercises the full search at the stated limit.
        segs = []
        positions = [0, 0, 0]
        seq = 0
        for tape, key in [(0, 1), (0, 4), (0, 7),
                          (1, 2), (1, 5), (1, 8),
                          (2, 3), (2, 6)]:
            segs.append(seg(tape, positions[tape], [(key, seq)], size=key))
            positions[tape] += 1
            seq += 1
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, OK)
        self.assertEqual(plan.initial_segment_count, 8)
        self.assertGreaterEqual(plan.load_count, 2)
        validate_plan(plan)
        self.assertEqual(brute_force_best(segs, 4), plan.evaluation.as_tuple())


class PlanShapeTests(unittest.TestCase):
    def test_all_initial_runs_accounted_for(self):
        segs, tapes, read_only = random_case(5)
        plan = plan_merge(segs, tapes, read_only=read_only)
        self.assertEqual(plan.result, OK)
        produced = {uid for step in plan.steps for _, _, uid in step.inputs}
        for s in plan.input_segments:
            self.assertIn(s.uid, produced)
        self.assertEqual(plan.initial_segment_count, len(segs))
        validate_plan(plan)

    def test_every_step_reads_head_of_each_input_tape(self):
        segs, tapes, read_only = random_case(11, n_runs=8, tape_options=(3, 4))
        plan = plan_merge(segs, tapes, read_only=read_only)
        if plan.result != OK:
            self.skipTest("case is infeasible")
        validate_plan(plan)


class PlanTapesTests(unittest.TestCase):
    def test_convenience_wrapper(self):
        plan = plan_tapes([
            [[(1, 1), (4, 2)]],
            [[(2, 3), (3, 4)]],
            [],
            [],
        ])
        self.assertEqual(plan.result, OK)
        self.assertEqual([r.seq for r in plan.result_records], [1, 3, 4, 2])


if __name__ == "__main__":
    unittest.main()
