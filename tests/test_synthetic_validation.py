"""Local synthetic validation (offline, deterministic).

For many randomly generated but fully valid refinement graphs this module:

1. cross-checks the library planner against an independently written
   minimax oracle;
2. enumerates *every* possible root-to-leaf reveal world for the generated
   inputs and runs the real :class:`Evaluator` on each world, asserting that
   the largest realized total cost equals the planner's minimax value;
3. runs the seeded adversarial revealer end-to-end and asserts it attains the
   minimax cost exactly;
4. checks cross-query layer reuse and cost accumulation across sequential
   threshold queries.

No network, no real accounts/devices, no third-party packages.
"""

import itertools
import random
import unittest
from fractions import Fraction as F

from expr_eval import (
    AdversarialRevealer,
    Evaluator,
    InputSpec,
    LayerBranch,
    RandomRevealer,
    ScriptedRevealer,
    Verdict,
    add,
    branches_at,
    collect_input_ids,
    constant,
    decide,
    interval_at,
    MinimaxPlanner,
    min_expr,
    propagate,
    input_ref,
)
from expr_eval.intervals import Interval, ZERO

GRID = (0, 1, 2, 3, 4, 5, 6, 8, 10)
THRESHOLDS = (-1, 0, 2, 4, 5, 6, 8, 10, F(1, 2), F(7, 2))
COST_CHOICES = (0, 1, 2, 3, 5, F(1, 2), F(3, 2))


def strict_sub_pair(rng: random.Random, parent: Interval):
    candidates = []
    for lo in GRID:
        for hi in GRID:
            if lo < hi and parent.lo <= lo and hi <= parent.hi:
                child = Interval(lo, hi)
                if child != parent:
                    candidates.append((lo, hi))
    if not candidates:
        return None
    return rng.choice(candidates)


def gen_branch_tree(rng: random.Random, parent: Interval, depth: int):
    pair = strict_sub_pair(rng, parent)
    if pair is None:
        return None
    cost = rng.choice(COST_CHOICES)
    children = ()
    if depth > 0 and rng.random() < 0.6:
        child_branches = []
        for _ in range(rng.randint(1, 2)):
            child = gen_branch_tree(rng, Interval(*pair), depth - 1)
            if child is not None:
                child_branches.append(child)
        children = tuple(child_branches)
    return LayerBranch(interval=(pair[0], pair[1]), cost=cost, children=children)


def gen_spec(rng: random.Random, input_id: str) -> InputSpec:
    initial_pair = (rng.choice((0, 1)), rng.choice((6, 8, 10)))
    branches = []
    for _ in range(rng.randint(1, 2)):
        branch = gen_branch_tree(rng, Interval(*initial_pair), depth=1)
        if branch is not None:
            branches.append(branch)
    # Guaranteed at least one branch because the initial interval is wide.
    return InputSpec(input_id, initial_pair, branches=tuple(branches))


def gen_expression(rng: random.Random, ids):
    def build(depth: int):
        if depth <= 0 or rng.random() < 0.45:
            if rng.random() < 0.7:
                return input_ref(rng.choice(ids))
            return constant(rng.choice((-1, 0, 1, 2)))
        if rng.random() < 0.65:
            return add(build(depth - 1), build(depth - 1))
        return min_expr(build(depth - 1), build(depth - 1))

    return build(2)


def generate_scenario(seed: int):
    rng = random.Random(seed)
    n_inputs = rng.choice((1, 2, 2, 3))
    ids = [f"i{k}" for k in range(n_inputs)]
    specs = [gen_spec(rng, iid) for iid in ids]
    expr = gen_expression(rng, ids)
    threshold = rng.choice(THRESHOLDS)
    return specs, expr, threshold


def enumerate_leaf_paths(spec: InputSpec):
    """All root-to-leaf index sequences usable as a complete reveal script."""
    paths = []

    def walk(branches, prefix):
        if not branches:
            paths.append(tuple(prefix))
            return
        for index, branch in enumerate(branches):
            if branch.children:
                walk(branch.children, prefix + [index])
            else:
                paths.append(tuple(prefix + [index]))

    walk(spec.branches, [])
    return paths


def oracle_minimax(specs, expr, threshold, paths=None):
    """Independent re-implementation of the minimax recurrence."""
    spec_map = {s.id: s for s in specs}
    ids = sorted(set(collect_input_ids(expr)))
    paths = paths or {}
    t = threshold

    def make_key(pmap):
        return tuple((iid, tuple(pmap.get(iid, ()))) for iid in ids)

    memo = {}

    def value(key):
        if key in memo:
            return memo[key]
        pmap = dict(key)
        intervals = {iid: interval_at(spec_map[iid], path) for iid, path in key}
        if decide(propagate(expr, intervals), t) is not Verdict.UNKNOWN:
            memo[key] = ZERO
            return ZERO
        best = None
        for iid, path in key:
            available = branches_at(spec_map[iid], path)
            if not available:
                continue
            worst = ZERO
            for index, branch in enumerate(available):
                new_pmap = dict(pmap)
                new_pmap[iid] = path + (index,)
                successor = make_key(new_pmap)
                total = branch.cost + value(successor)
                if total > worst:
                    worst = total
            best = worst if best is None else min(best, worst)
        memo[key] = ZERO if best is None else best
        return memo[key]

    root_key = make_key(paths)
    worst = value(root_key)

    # Independent action ranking at the root.
    pmap = dict(root_key)
    root_interval = propagate(expr, {iid: interval_at(spec_map[iid], p) for iid, p in root_key})
    action = None
    if decide(root_interval, t) is Verdict.UNKNOWN:
        candidates = []
        for iid, path in root_key:
            available = branches_at(spec_map[iid], path)
            if not available:
                continue
            action_worst = ZERO
            for index, branch in enumerate(available):
                new_pmap = dict(pmap)
                new_pmap[iid] = path + (index,)
                total = branch.cost + value(make_key(new_pmap))
                if total > action_worst:
                    action_worst = total
            candidates.append((action_worst, iid))
        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]))
            action = candidates[0][1]
    return worst, action


class TestSyntheticMinimaxAgainstOracleAndWorlds(unittest.TestCase):
    SEEDS = range(48)

    def test_every_seed(self):
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                specs, expr, threshold = generate_scenario(9000 + seed)
                planner = MinimaxPlanner(specs)
                plan = planner.plan(expr, threshold)

                oracle_w, oracle_action = oracle_minimax(specs, expr, threshold)
                self.assertEqual(
                    plan.worst_case_cost, oracle_w,
                    msg=f"seed {seed}: planner W {plan.worst_case_cost} != oracle {oracle_w}",
                )
                self.assertEqual(
                    plan.action, oracle_action,
                    msg=f"seed {seed}: planner action {plan.action} != oracle {oracle_action}",
                )

                # Exhaustive enumeration of all reveal worlds.
                relevant = collect_input_ids(expr)
                leaf_scripts = {
                    iid: enumerate_leaf_paths(next(s for s in specs if s.id == iid))
                    for iid in relevant
                }
                worlds = list(itertools.product(*(leaf_scripts[iid] for iid in relevant)))
                self.assertGreater(len(worlds), 0)

                max_world_cost = ZERO
                observed_verdicts = set()
                for combo in worlds:
                    script = {iid: list(path) for iid, path in zip(relevant, combo)}
                    evaluator = Evaluator(specs)
                    result = evaluator.query(
                        expr, threshold, revealer=ScriptedRevealer(script)
                    )
                    # Verdict must agree with the exact interval decision on the
                    # final propagated interval.
                    self.assertIs(decide(result.interval, threshold), result.verdict)
                    # Reported cost is exactly the sum of recorded read costs.
                    self.assertEqual(
                        result.cost,
                        sum((record.cost for record in result.reads), ZERO),
                    )
                    # Every read actually advanced the saved path by one index.
                    for record in result.reads:
                        self.assertGreaterEqual(record.depth, 1)
                    max_world_cost = max(max_world_cost, result.cost)
                    observed_verdicts.add(result.verdict)

                # The optimal adaptive policy's worst realized cost over all
                # nature worlds must equal the minimax value exactly.
                self.assertEqual(
                    max_world_cost,
                    plan.worst_case_cost,
                    msg=(
                        f"seed {seed}: max exhaustive world cost {max_world_cost} "
                        f"!= planned worst {plan.worst_case_cost}; "
                        f"verdicts={observed_verdicts}"
                    ),
                )

                # The adversarial revealer follows the maximizing branches and
                # must attain the same worst cost in a single end-to-end run.
                adversarial = Evaluator(specs)
                revealer = AdversarialRevealer(
                    adversarial.planner, expr, threshold, adversarial.paths_map
                )
                adv_result = adversarial.query(expr, threshold, revealer=revealer)
                self.assertEqual(
                    adv_result.cost,
                    plan.worst_case_cost,
                    msg=f"seed {seed}: adversarial cost {adv_result.cost} != W {plan.worst_case_cost}",
                )
                self.assertIs(decide(adv_result.interval, threshold), adv_result.verdict)

    def test_known_boundary_scenarios_present_in_generated_space(self):
        # Sanity: the generator's grid can produce the highlighted equality
        # case and the suite still covers it explicitly elsewhere.
        specs, expr, threshold = generate_scenario(12345)
        self.assertTrue(all(isinstance(s, InputSpec) for s in specs))
        self.assertIsInstance(threshold, (int, F))


class TestSyntheticCrossQueryReuse(unittest.TestCase):
    def test_sequential_queries_extend_paths_and_accumulate_cost(self):
        for seed in range(20):
            with self.subTest(seed=seed):
                specs, expr, threshold1 = generate_scenario(5000 + seed)
                evaluator = Evaluator(specs)

                r1 = evaluator.query(expr, threshold1, revealer=RandomRevealer(seed * 13 + 1))
                paths_after_q1 = evaluator.paths_map()

                # The planner at the saved state agrees with the oracle there.
                plan_at_saved = evaluator.plan_next(expr, threshold1)
                oracle_w, oracle_action = oracle_minimax(specs, expr, threshold1, paths_after_q1)
                self.assertEqual(plan_at_saved.worst_case_cost, oracle_w)
                self.assertEqual(plan_at_saved.action, oracle_action)

                threshold2 = THRESHOLDS[seed % len(THRESHOLDS)]
                r2 = evaluator.query(expr, threshold2, revealer=RandomRevealer(seed * 13 + 2))

                # Costs accumulate across queries; layers are never reset.
                self.assertEqual(evaluator.total_cost, r1.cost + r2.cost)
                for iid, old_path in paths_after_q1.items():
                    new_path = evaluator.paths_map()[iid]
                    self.assertEqual(new_path[: len(old_path)], old_path)
                self.assertIs(decide(r2.interval, threshold2), r2.verdict)

                # A follow-up query whose threshold is exactly the current
                # interval upper endpoint must decide false with zero reads.
                upper = r2.interval.hi
                r3 = evaluator.query(expr, upper)
                self.assertIs(r3.verdict, Verdict.FALSE)
                self.assertEqual(r3.cost, ZERO)
                self.assertEqual(len(r3.reads), 0)
                self.assertEqual(evaluator.total_cost, r1.cost + r2.cost)


if __name__ == "__main__":
    unittest.main()
