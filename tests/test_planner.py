"""Hand-computed and randomized tests for the hybrid-memory placement planner."""

from __future__ import annotations

import random
import time
import unittest

from hmplanner import (
    AccessRound,
    NoFeasiblePlanError,
    PlannerInputError,
    PlannerInstance,
    solve,
)

from tests.helpers import brute_force_min_cost, validate_plan


def _rnd(reads, writes):
    return AccessRound(tuple(reads), tuple(writes))


def _make(accesses, capacity, bandwidth, initial_fast, initial_dirty, **costs):
    defaults = dict(
        fast_read_cost=1,
        fast_write_cost=1,
        slow_read_cost=10,
        slow_write_cost=10,
        migrate_cost=1,
        writeback_cost=5,
    )
    defaults.update(costs)
    return PlannerInstance(
        accesses=tuple(accesses),
        fast_capacity=capacity,
        bandwidth_limit=bandwidth,
        initial_fast=frozenset(initial_fast),
        initial_dirty=frozenset(initial_dirty),
        **defaults,
    )


class HandComputedScenarios(unittest.TestCase):
    def test_clean_swap_promotion_pays_off(self):
        # Scenario 1: page 2 becomes hot; swapping it in for page 0 within one
        # phase costs two clean-move bandwidth units (B=2) and wins overall.
        inst = _make(
            [
                _rnd([1, 1, 0], [0, 0, 0]),
                _rnd([1, 2, 2], [0, 1, 0]),
            ],
            capacity=2,
            bandwidth=2,
            initial_fast={0, 1},
            initial_dirty=set(),
            fast_read_cost=1,
            fast_write_cost=2,
            slow_read_cost=10,
            slow_write_cost=20,
            migrate_cost=3,
            writeback_cost=5,
        )
        plan = solve(inst)
        validate_plan(inst, plan)

        self.assertEqual(plan.rounds[0].access_cost, 2)  # 1 + 1 on fast tier
        self.assertEqual(plan.rounds[1].fast_pages, (1, 2))
        self.assertEqual(plan.rounds[1].access_cost, 16)  # 10 + 4 + 2

        phase = plan.phases[0]
        self.assertEqual(phase.kind, "migration")
        self.assertEqual(phase.promotions, (2,))
        self.assertEqual(phase.clean_demotions, (0,))
        self.assertEqual(phase.dirty_demotions, ())
        self.assertEqual(phase.writebacks, ())
        self.assertEqual(phase.bandwidth_used, 2)
        self.assertEqual(phase.migration_cost, 6)

        flush = plan.phases[-1]
        self.assertEqual(flush.kind, "flush")
        self.assertEqual(flush.writebacks, (1,))  # p1 written during round 1
        self.assertEqual(flush.bandwidth_used, 1)
        self.assertEqual(flush.migration_cost, 5)

        self.assertEqual(plan.total_access_cost, 18)
        self.assertEqual(plan.total_migration_cost, 11)
        self.assertEqual(plan.total_bandwidth, 3)
        self.assertEqual(plan.total_cost, 29)
        self.assertEqual(brute_force_min_cost(inst), 29)

    def test_dirty_demotion_consumes_two_bandwidth_units(self):
        # Scenario 2a: one round only; the dirty resident page must be flushed.
        inst = _make(
            [_rnd([2, 2], [1, 0])],
            capacity=1,
            bandwidth=2,
            initial_fast={0},
            initial_dirty={0},
            migrate_cost=4,
            writeback_cost=7,
        )
        plan = solve(inst)
        validate_plan(inst, plan)
        self.assertEqual(plan.rounds[0].access_cost, 23)  # 3 fast + 20 slow
        self.assertEqual(len(plan.phases), 1)
        self.assertEqual(plan.phases[0].kind, "flush")
        self.assertEqual(plan.phases[0].writebacks, (0,))
        self.assertEqual(plan.phases[0].bandwidth_used, 1)
        self.assertEqual(plan.phases[0].migration_cost, 7)
        self.assertEqual(plan.total_cost, 30)

        # Scenario 2b: with B=2 the dirty demote (2 units) leaves no room for
        # the promotion (1 unit), so the swap must be abandoned.
        blocked = _make(
            [_rnd([2, 2], [1, 0]), _rnd([0, 2], [0, 0])],
            capacity=1,
            bandwidth=2,
            initial_fast={0},
            initial_dirty={0},
            migrate_cost=4,
            writeback_cost=7,
        )
        plan_b = solve(blocked)
        validate_plan(blocked, plan_b)
        self.assertEqual(plan_b.rounds[1].fast_pages, (0,))
        self.assertEqual(plan_b.phases[0].bandwidth_used, 0)
        # 23 + 20 (p1 served slow) + 7 (flush of still-dirty p0) = 50.
        self.assertEqual(plan_b.total_cost, 50)
        self.assertEqual(brute_force_min_cost(blocked), 50)

        # Scenario 2c: B=3 allows dirty demote + promotion in the same phase.
        allowed = _make(
            [_rnd([2, 2], [1, 0]), _rnd([0, 2], [0, 0])],
            capacity=1,
            bandwidth=3,
            initial_fast={0},
            initial_dirty={0},
            migrate_cost=4,
            writeback_cost=7,
        )
        plan_c = solve(allowed)
        validate_plan(allowed, plan_c)
        self.assertEqual(plan_c.rounds[1].fast_pages, (1,))
        phase = plan_c.phases[0]
        self.assertEqual(phase.promotions, (1,))
        self.assertEqual(phase.dirty_demotions, (0,))
        self.assertEqual(phase.writebacks, (0,))
        self.assertEqual(phase.bandwidth_used, 3)  # 2 for dirty demote + 1
        self.assertEqual(phase.migration_cost, 15)  # 2 migrations + writeback
        # 23 + 15 + 2 (p1 fast) + 0 flush (p1 never written) = 40.
        self.assertEqual(plan_c.total_cost, 40)
        self.assertEqual(brute_force_min_cost(allowed), 40)

    def test_bandwidth_one_forces_giving_up_promotion(self):
        # Scenario 3: evicting a dirty page alone already costs 2 units, so
        # with B=1 no demotion (and hence no promotion) is possible.
        inst = _make(
            [_rnd([1, 1], [1, 0]), _rnd([0, 3], [0, 0])],
            capacity=1,
            bandwidth=1,
            initial_fast={0},
            initial_dirty={0},
            migrate_cost=1,
            writeback_cost=1,
        )
        plan = solve(inst)
        validate_plan(inst, plan)
        self.assertEqual(plan.rounds[0].fast_pages, (0,))
        self.assertEqual(plan.rounds[1].fast_pages, (0,))
        phase = plan.phases[0]
        self.assertEqual(phase.promotions, ())
        self.assertEqual(phase.dirty_demotions, ())
        self.assertEqual(phase.bandwidth_used, 0)
        self.assertEqual(plan.phases[-1].writebacks, (0,))
        # 12 (round 0) + 30 (p1 served slow in round 1) + 1 flush = 43.
        self.assertEqual(plan.total_cost, 43)
        self.assertEqual(brute_force_min_cost(inst), 43)

    def test_lookahead_early_adjustment_becomes_feasible(self):
        # Scenario 4: page 2 is hottest in the last round, but evicting dirty
        # page 0 and promoting page 2 together needs 3 units > B=2.  The
        # optimum demotes page 0 one phase early and promotes page 2 later.
        inst = _make(
            [
                _rnd([0, 0, 0], [1, 0, 0]),
                _rnd([0, 0, 0], [0, 0, 0]),
                _rnd([0, 0, 4], [0, 0, 0]),
            ],
            capacity=1,
            bandwidth=2,
            initial_fast={0},
            initial_dirty={0},
            migrate_cost=1,
            writeback_cost=5,
        )
        plan = solve(inst)
        validate_plan(inst, plan)
        self.assertEqual([r.fast_pages for r in plan.rounds], [(0,), (), (2,)])

        phase0, phase1, flush = plan.phases
        self.assertEqual(phase0.dirty_demotions, (0,))
        self.assertEqual(phase0.writebacks, (0,))
        self.assertEqual(phase0.bandwidth_used, 2)
        self.assertEqual(phase0.migration_cost, 6)  # migration 1 + writeback 5
        self.assertEqual(phase1.promotions, (2,))
        self.assertEqual(phase1.bandwidth_used, 1)
        self.assertEqual(phase1.migration_cost, 1)
        self.assertEqual(flush.writebacks, ())
        self.assertEqual(plan.total_access_cost, 5)  # 1 + 0 + 4
        self.assertEqual(plan.total_migration_cost, 7)
        self.assertEqual(plan.total_bandwidth, 3)
        self.assertEqual(plan.total_cost, 12)
        self.assertEqual(brute_force_min_cost(inst), 12)

    def test_single_round_flush_is_always_accounted(self):
        # Scenario 5: no migration phases, but the dirty resident page still
        # has to be written back and its cost/bandwidth counted.
        inst = _make(
            [_rnd([1, 1], [0, 1])],
            capacity=1,
            bandwidth=1,
            initial_fast={1},
            initial_dirty=set(),
            slow_read_cost=5,
            slow_write_cost=5,
            migrate_cost=100,
            writeback_cost=2,
        )
        plan = solve(inst)
        validate_plan(inst, plan)
        self.assertEqual(len(plan.phases), 1)
        self.assertEqual(plan.phases[0].kind, "flush")
        self.assertEqual(plan.phases[0].writebacks, (1,))
        self.assertEqual(plan.total_cost, 9)  # 7 access + 2 flush
        self.assertEqual(brute_force_min_cost(inst), 9)

    def test_infeasible_final_flush_raises(self):
        # Scenario 6: two dirty pages remain and B=0 cannot flush them.
        inst = _make(
            [_rnd([0, 0], [0, 0])],
            capacity=2,
            bandwidth=0,
            initial_fast={0, 1},
            initial_dirty={0, 1},
        )
        with self.assertRaises(NoFeasiblePlanError):
            solve(inst)
        self.assertIsNone(brute_force_min_cost(inst))

    def test_zero_bandwidth_freezes_layout_but_plan_exists(self):
        inst = _make(
            [_rnd([1, 1], [0, 0]), _rnd([0, 3], [0, 0])],
            capacity=1,
            bandwidth=0,
            initial_fast={0},
            initial_dirty=set(),
        )
        plan = solve(inst)
        validate_plan(inst, plan)
        self.assertTrue(all(r.fast_pages == (0,) for r in plan.rounds))
        migration = plan.phases[0]
        self.assertEqual(migration.bandwidth_used, 0)
        self.assertEqual(plan.phases[-1].writebacks, ())
        self.assertEqual(brute_force_min_cost(inst), plan.total_cost)

    def test_deterministic_tie_break_uses_smallest_masks(self):
        # Scenario 7: every layout has identical cost; the planner must still
        # return one deterministic plan.  The documented tie break prefers the
        # numerically smallest masks, i.e. the most conservative layout.
        inst = _make(
            [_rnd([0, 0], [0, 0]), _rnd([0, 0], [0, 0])],
            capacity=2,
            bandwidth=4,
            initial_fast={0},
            initial_dirty=set(),
            fast_read_cost=1,
            fast_write_cost=1,
            slow_read_cost=1,
            slow_write_cost=1,
            migrate_cost=0,
            writeback_cost=0,
        )
        first = solve(inst)
        second = solve(inst)
        validate_plan(inst, first)
        self.assertEqual(
            [r.fast_pages for r in first.rounds],
            [r.fast_pages for r in second.rounds],
        )
        # Round 0 is fixed to the initial layout; the zero-cost round-1 choice
        # is the smallest admissible mask (empty fast tier).
        self.assertEqual(first.rounds[0].fast_pages, (0,))
        self.assertEqual(first.rounds[1].fast_pages, ())
        self.assertEqual(first.total_cost, 0)


class InputValidation(unittest.TestCase):
    def _base_kwargs(self, **overrides):
        kwargs = dict(
            accesses=(_rnd([1, 1], [0, 0]),),
            fast_capacity=1,
            bandwidth_limit=1,
            fast_read_cost=1,
            fast_write_cost=1,
            slow_read_cost=2,
            slow_write_cost=2,
            migrate_cost=1,
            writeback_cost=1,
            initial_fast=frozenset({0}),
            initial_dirty=frozenset(),
        )
        kwargs.update(overrides)
        return kwargs

    def test_malformed_inputs_are_rejected(self):
        bad_cases = [
            dict(accesses=()),
            dict(fast_capacity=3),
            dict(fast_capacity=0),
            dict(bandwidth_limit=-1),
            dict(fast_read_cost=-1),
            dict(initial_fast=frozenset({2})),
            dict(initial_dirty=frozenset({1})),
            dict(initial_fast=frozenset({0, 1})),
        ]
        for overrides in bad_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(PlannerInputError):
                    PlannerInstance(**self._base_kwargs(**overrides))

    def test_dirty_page_must_reside_in_fast_tier(self):
        with self.assertRaises(PlannerInputError):
            PlannerInstance(**self._base_kwargs(initial_dirty=frozenset({1})))

    def test_round_vectors_must_match_page_count(self):
        with self.assertRaises(PlannerInputError):
            PlannerInstance(
                **self._base_kwargs(
                    accesses=(AccessRound((1, 1, 1), (0, 0)),)
                )
            )

    def test_limits_on_pages_and_rounds(self):
        many_pages = (AccessRound((0,) * 9, (0,) * 9),)
        with self.assertRaises(PlannerInputError):
            PlannerInstance(**self._base_kwargs(accesses=many_pages, fast_capacity=1))
        many_rounds = tuple(_rnd([0, 0], [0, 0]) for _ in range(11))
        with self.assertRaises(PlannerInputError):
            PlannerInstance(**self._base_kwargs(accesses=many_rounds))

    def test_negative_access_counts_rejected(self):
        with self.assertRaises(PlannerInputError):
            AccessRound((1,), (-1,))


class RandomizedExhaustiveComparison(unittest.TestCase):
    def test_small_instances_match_brute_force(self):
        rng = random.Random(20261204)
        checked = 0
        for _ in range(40):
            n_pages = rng.randint(2, 4)
            n_rounds = rng.randint(1, 3)
            capacity = rng.randint(1, n_pages)
            accesses = tuple(
                AccessRound(
                    tuple(rng.randint(0, 3) for _ in range(n_pages)),
                    tuple(rng.randint(0, 3) for _ in range(n_pages)),
                )
                for _ in range(n_rounds)
            )
            fast_size = rng.randint(0, capacity)
            fast_pages = frozenset(rng.sample(range(n_pages), fast_size))
            dirty_pages = frozenset(
                rng.sample(tuple(fast_pages), rng.randint(0, fast_size))
                if fast_pages
                else ()
            )
            inst = PlannerInstance(
                accesses=accesses,
                fast_capacity=capacity,
                bandwidth_limit=rng.randint(0, 4),
                fast_read_cost=rng.randint(0, 5),
                fast_write_cost=rng.randint(0, 5),
                slow_read_cost=rng.randint(0, 5),
                slow_write_cost=rng.randint(0, 5),
                migrate_cost=rng.randint(0, 5),
                writeback_cost=rng.randint(0, 5),
                initial_fast=fast_pages,
                initial_dirty=dirty_pages,
            )

            expected = brute_force_min_cost(inst)
            if expected is None:
                with self.assertRaises(NoFeasiblePlanError):
                    solve(inst)
            else:
                plan = solve(inst)
                validate_plan(inst, plan)
                self.assertEqual(plan.total_cost, expected)
                for phase in plan.phases:
                    self.assertLessEqual(
                        phase.bandwidth_used, phase.bandwidth_limit
                    )
                checked += 1
        self.assertGreaterEqual(checked, 20)


class MaximumSizeSmokeTest(unittest.TestCase):
    def test_eight_pages_ten_rounds(self):
        rng = random.Random(777)
        n_pages, n_rounds, capacity = 8, 10, 4
        accesses = tuple(
            AccessRound(
                tuple(rng.randint(0, 5) for _ in range(n_pages)),
                tuple(rng.randint(0, 5) for _ in range(n_pages)),
            )
            for _ in range(n_rounds)
        )
        inst = PlannerInstance(
            accesses=accesses,
            fast_capacity=capacity,
            bandwidth_limit=3,
            fast_read_cost=1,
            fast_write_cost=2,
            slow_read_cost=8,
            slow_write_cost=16,
            migrate_cost=3,
            writeback_cost=6,
            initial_fast=frozenset({0, 2, 4, 6}),
            initial_dirty=frozenset({0, 4}),
        )
        start = time.perf_counter()
        plan = solve(inst)
        elapsed = time.perf_counter() - start
        validate_plan(inst, plan)
        self.assertEqual(len(plan.rounds), 10)
        self.assertEqual(len(plan.phases), 10)
        for layout in plan.rounds:
            self.assertLessEqual(len(layout.fast_pages), capacity)
        self.assertLess(elapsed, 30.0)


if __name__ == "__main__":
    unittest.main()
