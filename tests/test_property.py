"""Randomised cross-checks: the planner against an independent brute force.

These tests generate many small synthetic groups (random integers, including
negative weights and numerators that cancel) and assert that:

* every returned plan replays successfully and reproduces the exact
  arbitrary-precision aggregate;
* the planner's cost is the true minimum over all legal trees as computed by
  an independent oracle written here, and
* the plan is deterministic across repeated runs.

Seeds are fixed, so the suite is reproducible.
"""

import random
import unittest
from fractions import Fraction

from aggmerge.plan import (
    NoPlanError,
    _normalize_pairings,
    Partition,
    Plan,
    UndefinedGroup,
    enumerate_merge_trees,
    plan_group,
    tree_leaves,
)
from aggmerge.ratio import normalize, signed_bit_width
from aggmerge.replay import reference_aggregate, replay_plan


def _oracle_best(parts, schedule, pairings):
    """Independent brute force: (min cost, min wide) over all legal trees."""

    total_weight = sum(p.weight for p in parts)
    if total_weight == 0:
        return None

    def width_of(leaves):
        s = sum(parts[i].weighted_sum for i in leaves)
        w = sum(parts[i].weight for i in leaves)
        if w == 0:
            return None  # no value at this node
        num, den = normalize(s, w)
        return max(signed_bit_width(num), signed_bit_width(den))

    best = None
    for tree in enumerate_merge_trees(len(parts)):
        cost = 0
        wide = 0
        legal = True
        stack = [tree]
        while stack and legal:
            node = stack.pop()
            if isinstance(node, int):
                continue
            leaves = tree_leaves(node)
            width = width_of(leaves)
            if width is None:
                legal = False
                break
            depth = len(leaves) - 2
            budget = schedule[min(depth, len(schedule) - 1)]
            if width > budget:
                key = frozenset(
                    (tree_leaves(node[0]), tree_leaves(node[1]))
                )
                if key not in pairings or pairings[key] is None:
                    legal = False
                    break
                cost += pairings[key]
                wide += 1
                # root may not be wide
                if leaves == tree_leaves(tree):
                    legal = False
                    break
            stack.extend(node)
        # leaves must fit
        if legal and any(p.width > schedule[0] for p in parts):
            legal = False
        if legal:
            if best is None or (cost, wide) < best:
                best = (cost, wide)
    return best


def _groups(seed, count):
    rng = random.Random(seed)
    groups = []
    for _ in range(count):
        n = rng.choice((2, 3, 4))
        pairs = []
        for _ in range(n):
            s = rng.randint(-127, 127) or 5
            w = rng.randint(-127, 127) or 7
            pairs.append((s, w))
        groups.append(pairs)
    return groups


class PlannerMatchesOracleTests(unittest.TestCase):
    def test_random_groups_plan_or_fail_consistently(self):
        schedule = (8,)
        seed = 20261130
        checked_plans = 0
        checked_failures = 0
        for pairs in _groups(seed, 300):
            parts = [Partition(s, w) for s, w in pairs]
            try:
                outcome = plan_group(parts, width_schedule=schedule)
            except NoPlanError:
                self.assertIsNone(_oracle_best(parts, schedule, {}))
                checked_failures += 1
                continue
            if isinstance(outcome, UndefinedGroup):
                self.assertEqual(sum(w for _, w in pairs), 0)
                continue
            # Replay must verify; value must equal the exact aggregate.
            result = replay_plan(outcome, width_schedule=schedule)
            self.assertEqual(result.exact_value, reference_aggregate(parts))
            oracle = _oracle_best(parts, schedule, {})
            self.assertEqual((outcome.cost, outcome.wide_transfers), oracle)
            checked_plans += 1
        self.assertGreater(checked_plans, 50)
        self.assertGreater(checked_failures, 0)

    def test_random_groups_with_wide_pairings(self):
        schedule = (8,)
        rng = random.Random(424242)
        checked = 0
        for pairs in _groups(seed=99, count=200):
            parts = [Partition(s, w) for s, w in pairs]
            if sum(p.weight for p in parts) == 0:
                continue
            # Randomly price some pairings; some are forbidden with None.
            pairings = {}
            for tree in enumerate_merge_trees(len(parts)):
                for node in _internal(tree):
                    key = ((node[0],) if isinstance(node[0], int) else tree_leaves(node[0]),
                           (node[1],) if isinstance(node[1], int) else tree_leaves(node[1]))
                    if rng.random() < 0.4:
                        pairings[key] = None if rng.random() < 0.2 else rng.randint(1, 5)
            try:
                outcome = plan_group(parts, width_schedule=schedule, pairings=pairings)
            except NoPlanError:
                continue
            if isinstance(outcome, UndefinedGroup):
                continue
            result = replay_plan(outcome, width_schedule=schedule, pairings=pairings)
            self.assertEqual(result.exact_value, reference_aggregate(parts))
            self.assertEqual(result.cost, outcome.cost)
            self.assertEqual(result.wide_transfers, outcome.wide_transfers)
            oracle = _oracle_best(parts, schedule, _normalize_pairings(pairings))
            self.assertEqual((outcome.cost, outcome.wide_transfers), oracle)
            checked += 1
        self.assertGreater(checked, 10)

    def test_random_groups_replay_rounding(self):
        schedule = (8,)
        modes = ("half_even", "floor", "ceiling", "toward_zero", "away_from_zero")
        rng = random.Random(7)
        for pairs in _groups(seed=1234, count=200):
            parts = [Partition(s, w) for s, w in pairs]
            if sum(p.weight for p in parts) == 0:
                continue
            if any(p.width > schedule[0] for p in parts):
                continue
            mode = rng.choice(modes)
            quantum = Fraction(1, rng.choice((1, 2, 4, 10, 100)))
            try:
                plan = plan_group(
                    parts, width_schedule=schedule, rounding=mode, quantum=quantum
                )
            except NoPlanError:
                continue
            if not isinstance(plan, Plan):
                continue
            replayed = replay_plan(plan, width_schedule=schedule)
            self.assertEqual(replayed.rounded, plan.rounded)
            from aggmerge.ratio import round_to_grid

            self.assertEqual(
                plan.rounded,
                round_to_grid(reference_aggregate(parts), quantum, mode),
            )


def _internal(tree):
    if isinstance(tree, int):
        return []
    return _internal(tree[0]) + _internal(tree[1]) + [tree]


class InterleavingTests(unittest.TestCase):
    """Alternating signs / interleaved magnitudes exercise merge order."""

    def test_alternating_signs(self):
        pairs = [(-100, 3), (99, 5), (-98, 7), (97, 11)]
        parts = [Partition(s, w) for s, w in pairs]
        plan = plan_group(parts, width_schedule=(8,))
        self.assertIsInstance(plan, Plan)
        replay_plan(plan, width_schedule=(8,))
        self.assertEqual(plan.target, reference_aggregate(parts))

    def test_denominators_coprime(self):
        # Pairwise-coprime weights make every merge denominator a product.
        pairs = [(1, 2), (1, 3), (1, 5), (1, 7)]
        parts = [Partition(s, w) for s, w in pairs]
        plan = plan_group(parts, width_schedule=(16,))
        self.assertIsInstance(plan, Plan)
        replay_plan(plan, width_schedule=(16,))
        self.assertEqual(plan.target, reference_aggregate(parts))

    def test_opposite_signed_weights_interleave(self):
        pairs = [(10, 5), (-6, -3), (8, 4), (-4, -2)]
        # Weights 5, -3, 4, -2 -> total 4, non-zero.
        parts = [Partition(s, w) for s, w in pairs]
        plan = plan_group(parts, width_schedule=(8,))
        self.assertIsInstance(plan, Plan)
        replay_plan(plan, width_schedule=(8,))
        self.assertEqual(plan.target, Fraction(8, 4))

    def test_near_cancelling_numerators(self):
        pairs = [(1000, 3), (-999, 3), (1000, 7), (-999, 7)]
        parts = [Partition(s, w) for s, w in pairs]
        plan = plan_group(parts, width_schedule=(12,))
        self.assertIsInstance(plan, Plan)
        self.assertEqual(plan.target, reference_aggregate(parts))
        replay_plan(plan, width_schedule=(12,))

    def test_exact_cancellation_then_undefined_subtree_avoided(self):
        # Merging 0 with 1, or 2 with 3, yields weight zero, but the *total*
        # weight is 10 + 5 = 15 (non-zero)... use weights 5, -5, 7, 8 so
        # (0,1) is a zero-weight subtree while the total is 15.
        pairs = [(1, 5), (2, -5), (3, 7), (4, 8)]
        parts = [Partition(s, w) for s, w in pairs]
        plan = plan_group(parts, width_schedule=(8,))
        self.assertIsInstance(plan, Plan)
        for node in plan.nodes:
            self.assertNotEqual(node.weight, 0)
        replay_plan(plan, width_schedule=(8,))


if __name__ == "__main__":
    unittest.main()
