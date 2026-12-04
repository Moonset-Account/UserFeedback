"""Focused unit tests for the exact bitmask solver core."""

import unittest

from recovery_drill.solver import (
    max_fill_assignment,
    min_cost_full_assignment,
)


def masks_for(n, capable):
    """capable: list of slot -> iterable of guardian indices."""
    return [sum(1 << g for g in gs) for gs in capable]


def conflict_masks(n, edges):
    masks = [0] * n
    for a, b in edges:
        masks[a] |= 1 << b
        masks[b] |= 1 << a
    return masks


def assignment_pairs(result_assignment):
    return {slot: g for slot, g in enumerate(result_assignment) if g >= 0}


class MaxFillTests(unittest.TestCase):
    def test_full_matching_without_conflicts(self):
        # 2 slots, 2 guardians, each slot can take either.
        caps = masks_for(2, [[0, 1], [0, 1]])
        result = max_fill_assignment(caps, [0, 0], 2)
        self.assertEqual(result.max_filled, 2)
        self.assertEqual(sorted(result.assignment), [0, 1])

    def test_capability_restriction(self):
        # slot 0 only guardian 0; slot 1 only guardian 1.
        caps = masks_for(2, [[0], [1]])
        result = max_fill_assignment(caps, [0, 0], 2)
        self.assertEqual(result.max_filled, 2)
        self.assertEqual(assignment_pairs(result.assignment), {0: 0, 1: 1})

    def test_one_guardian_cannot_fill_two_slots(self):
        caps = masks_for(1, [[0], [0]])
        result = max_fill_assignment(caps, [0], 1)
        self.assertEqual(result.max_filled, 1)
        self.assertEqual(sum(g >= 0 for g in result.assignment), 1)

    def test_conflict_triangle_limits_to_one(self):
        # Three guardians pairwise conflicting; two identical slots all-capable.
        n = 3
        caps = masks_for(n, [[0, 1, 2], [0, 1, 2]])
        conflicts = conflict_masks(n, [(0, 1), (0, 2), (1, 2)])
        result = max_fill_assignment(caps, conflicts, n)
        self.assertEqual(result.max_filled, 1)
        filled = [g for g in result.assignment if g >= 0]
        self.assertEqual(len(filled), 1)

    def test_conflict_pair_blocks_both_together_but_each_usable_alone(self):
        n = 2
        caps = masks_for(n, [[0, 1]])  # single slot
        conflicts = conflict_masks(n, [(0, 1)])
        result = max_fill_assignment(caps, conflicts, n)
        self.assertEqual(result.max_filled, 1)
        self.assertIn(result.assignment[0], (0, 1))

    def test_more_slots_than_capable_guardians(self):
        n = 2
        caps = masks_for(n, [[0], [0], [1], [1]])
        result = max_fill_assignment(caps, [0, 0], n)
        # guardian 0 can take one of the first two, guardian 1 one of last two.
        self.assertEqual(result.max_filled, 2)

    def test_empty_slots_and_empty_guardians(self):
        result = max_fill_assignment([], [], 0)
        self.assertEqual(result.max_filled, 0)
        self.assertEqual(result.assignment, ())

    def test_no_eligible_guardian(self):
        caps = [0]
        result = max_fill_assignment(caps, [0], 1)
        self.assertEqual(result.max_filled, 0)
        self.assertEqual(result.assignment, (-1,))

    def test_result_is_deterministic_across_calls(self):
        n = 4
        caps = masks_for(n, [[0, 1, 2], [1, 2, 3], [0, 3]])
        conflicts = conflict_masks(n, [(0, 2), (1, 3)])
        r1 = max_fill_assignment(caps, conflicts, n)
        r2 = max_fill_assignment(caps, conflicts, n)
        self.assertEqual(r1, r2)


class MinCostFullTests(unittest.TestCase):
    def test_picks_cheapest_feasible_assignment(self):
        # slot0: g0 cost10 / g1 cost5 ; slot1: g0 cost10 / g2 cost5
        caps = masks_for(3, [[0, 1], [0, 2]])
        costs = [10, 5, 5]
        result = min_cost_full_assignment(caps, [0, 0, 0], costs)
        self.assertTrue(result.feasible)
        self.assertEqual(result.total_cost, 10)  # g1 + g2
        self.assertEqual(assignment_pairs(result.assignment), {0: 1, 1: 2})

    def test_conflict_forces_expensive_roster(self):
        # Same shape as the planner tie fixture: cheap pair conflicts.
        n = 3
        caps = masks_for(n, [[0, 1], [0, 2]])
        conflicts = conflict_masks(n, [(1, 2)])  # cheap g1 and g2 conflict
        costs = [10, 5, 5]
        result = min_cost_full_assignment(caps, conflicts, costs)
        self.assertTrue(result.feasible)
        # Either (slot0=g0, slot1=g2) cost15 or (slot0=g1, slot1=g0) cost15.
        self.assertEqual(result.total_cost, 15)
        # Deterministic tie break: earliest slot takes smallest guardian index
        # among optimal transitions -> slot0 = g0 (index 0).
        self.assertEqual(result.assignment, (0, 2))

    def test_infeasible_when_capability_short(self):
        caps = masks_for(2, [[0], [0]])  # two slots, only g0 eligible
        result = min_cost_full_assignment(caps, [0, 0], [1, 2])
        self.assertFalse(result.feasible)
        self.assertIsNone(result.total_cost)
        self.assertEqual(result.assignment, ())

    def test_infeasible_when_conflict_makes_full_cover_impossible(self):
        n = 2
        caps = masks_for(n, [[0, 1], [0, 1]])
        conflicts = conflict_masks(n, [(0, 1)])
        result = min_cost_full_assignment(caps, conflicts, [1, 1])
        self.assertFalse(result.feasible)

    def test_zero_slots_costs_zero(self):
        result = min_cost_full_assignment([], [], [1, 2])
        self.assertTrue(result.feasible)
        self.assertEqual(result.total_cost, 0)
        self.assertEqual(result.assignment, ())

    def test_zero_cost_guardians(self):
        caps = masks_for(1, [[0], [0]])
        # One guardian cannot fill two slots -> infeasible despite zero cost.
        result = min_cost_full_assignment(caps, [0], [0])
        self.assertFalse(result.feasible)

    def test_float_costs_accepted(self):
        caps = masks_for(2, [[0, 1], [0, 1]])
        result = min_cost_full_assignment(caps, [0, 0], [0.1, 0.2])
        self.assertTrue(result.feasible)
        self.assertAlmostEqual(result.total_cost, 0.3, places=9)


if __name__ == "__main__":
    unittest.main()
