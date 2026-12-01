"""Optimality cross-checks against an independent path-history minimax oracle.

The production solver compresses history into a belief state
``(belief, rounds_used, last_images, loss_used)`` and memoises on that.  The
oracle below is written independently: it memoises on the *full* sequence of
``(batch, observation)`` history, recomputes the consistent scenario set by
replaying the matrix against every truthful observed bit, and enumerates the
same minimax recurrence over all batches and all legal loss histories.

For small instances (where the exhaustive oracle is cheap) the production
solver's reported optimum must equal the oracle's exhaustive minimum.  We also
assert the produced tree itself replays cleanly.
"""

import math
import random
import unittest
from itertools import product

from pipeorch.cost import time_round
from pipeorch.matrix import build_outcome_matrix, equivalence_classes
from pipeorch.model import BuildConfig, BuildStatus, FaultCondition, ImageStartTime, Instance, Observation
from pipeorch.solver import solve
from pipeorch.verify import replay
from pipeorch.synthetic import tiny_two_config_instance


def reference_optimum(instance: Instance) -> float:
    """Exhaustive minimax over explicit observation-path histories."""
    matrix = build_outcome_matrix(instance)
    classes = equivalence_classes(matrix)
    scenario_class = {}
    for cls in classes:
        for sid in cls.scenario_ids:
            scenario_class[sid] = cls

    ids = list(instance.config_ids)
    # Independent batch enumeration (explicit product, idle included).
    raw_batches = [
        b for b in product((None, *ids), repeat=instance.slots)
        if any(c is not None for c in b)
    ]

    def belief_from_path(path):
        candidates = set(instance.scenario_ids)
        for batch, obs in path:
            for j, cid in enumerate(batch):
                if cid is None:
                    continue
                status = obs[j]
                if status is None or status is BuildStatus.LOST:
                    continue  # erased / idle: no information
                want_fail = status is BuildStatus.FAILURE
                candidates = {
                    s for s in candidates if matrix.fails(s, cid) == want_fail
                }
        return frozenset(candidates)

    memo = {}

    def value(path, last_images, loss_used):
        key = (path, tuple(last_images), loss_used)
        if key in memo:
            return memo[key]
        belief = belief_from_path(path)
        if not belief:
            memo[key] = math.inf
            return math.inf
        cls = scenario_class[next(iter(belief))]
        if all(s in cls.scenario_ids for s in belief):
            memo[key] = 0.0
            return 0.0
        rounds_used = len(path)
        if rounds_used >= instance.max_rounds:
            memo[key] = math.inf
            return math.inf

        best = math.inf
        for batch in raw_batches:
            timing = time_round(instance, batch, last_images)
            obs_keys = set()
            for sid in belief:
                truth = Observation(
                    [
                        None
                        if cid is None
                        else (BuildStatus.FAILURE if matrix.fails(sid, cid) else BuildStatus.SUCCESS)
                        for cid in batch
                    ]
                )
                obs_keys.add(truth)
                if not loss_used:
                    for j, cid in enumerate(batch):
                        if cid is None:
                            continue
                        entries = list(truth)
                        entries[j] = BuildStatus.LOST
                        obs_keys.add(Observation(entries))

            worst_child = 0.0
            for obs in obs_keys:
                child_loss = loss_used or bool(obs.lost_positions)
                child_value = value(
                    path + ((batch, obs),),
                    timing.last_images,
                    child_loss,
                )
                if math.isinf(child_value):
                    worst_child = math.inf
                    break
                worst_child = max(worst_child, child_value)
            if math.isinf(worst_child):
                continue
            best = min(best, timing.duration + worst_child)

        memo[key] = best
        return best

    return value((), (None,) * instance.slots, False)


def make_random_instance(seed: int, n_configs: int, n_conditions: int, max_rounds: int) -> Instance:
    rng = random.Random(seed)
    switch_values = {
        "os": ["linux", "windows"],
        "cc": ["gcc", "clang"],
    }
    image_ids = ["imgA", "imgB", "imgC"]
    times = {
        img: ImageStartTime(
            cold=float(rng.choice([40, 60, 80, 100])),
            hot=float(rng.choice([4, 8, 10, 12])),
        )
        for img in image_ids
    }
    configs = []
    seen_assignments = set()
    attempts = 0
    while len(configs) < n_configs and attempts < 200:
        attempts += 1
        assignment = {sw: rng.choice(vals) for sw, vals in switch_values.items()}
        key = tuple(sorted(assignment.items()))
        if key in seen_assignments:
            continue
        seen_assignments.add(key)
        cid = f"c{len(configs)}"
        configs.append(
            BuildConfig(
                cid,
                assignment,
                image=rng.choice(image_ids),
                build_time=float(rng.choice([0, 0, 1, 2])),
            )
        )
    conditions = []
    literal_pool = [
        (sw, val) for sw, vals in switch_values.items() for val in vals
    ]
    used_cond = set()
    for i in range(n_conditions):
        for _ in range(50):
            k = rng.choice([1, 2])
            lits = dict(rng.sample(literal_pool, k))
            key = tuple(sorted(lits.items()))
            if key in used_cond:
                continue
            used_cond.add(key)
            conditions.append(FaultCondition(f"f{i}", lits))
            break
    return Instance(
        configs=configs,
        conditions=conditions,
        image_times=times,
        max_rounds=max_rounds,
        slots=2,
        name=f"random-seed{seed}",
    )


class TestOracleOptimality(unittest.TestCase):
    def test_tiny_instance_matches_hand_computed_optimum(self):
        inst = tiny_two_config_instance()
        result = solve(inst)
        oracle = reference_optimum(inst)
        self.assertTrue(result.feasible)
        self.assertAlmostEqual(result.optimal_worst_time, oracle, places=9)
        # Hand calculation: duplicate x0 in both cold slots costs 10 and
        # survives any single loss in one round.
        self.assertAlmostEqual(result.optimal_worst_time, 10.0, places=9)
        root = result.tree
        self.assertEqual(root.kind, "decision")
        self.assertEqual(root.batch, ("x0", "x0"))
        report = replay(result)
        self.assertTrue(report.ok, msg=report.mismatches)

    def test_oracle_agrees_on_fixed_small_suite(self):
        seeds = [1, 2, 3, 7, 11]
        for seed in seeds:
            with self.subTest(seed=seed):
                inst = make_random_instance(
                    seed, n_configs=3, n_conditions=2, max_rounds=2
                )
                result = solve(inst)
                oracle = reference_optimum(inst)
                self.assertEqual(result.feasible, not math.isinf(oracle))
                if result.feasible:
                    self.assertAlmostEqual(
                        result.optimal_worst_time, oracle, places=8,
                        msg=f"seed {seed}: solver {result.optimal_worst_time} vs oracle {oracle}",
                    )
                    report = replay(result)
                    self.assertTrue(report.ok, msg=(seed, report.mismatches))
                    self.assertTrue(report.time_matches)

    def test_oracle_agrees_on_depth_three_two_config(self):
        # Exercises the 3-round horizon in the independent oracle.
        inst = make_random_instance(42, n_configs=2, n_conditions=2, max_rounds=3)
        result = solve(inst)
        oracle = reference_optimum(inst)
        self.assertEqual(result.feasible, not math.isinf(oracle))
        if result.feasible:
            self.assertAlmostEqual(result.optimal_worst_time, oracle, places=8)
            report = replay(result)
            self.assertTrue(report.ok, msg=report.mismatches)

    def test_distinct_only_mode_is_no_better_than_duplicates(self):
        # Allowing duplicate slot cases is a superset of distinct-only
        # schedules, so its optimum can only be <= the restricted mode.
        inst = tiny_two_config_instance()
        result_dup = solve(inst, allow_duplicate_configs=True)
        result_distinct = solve(inst, allow_duplicate_configs=False)
        self.assertTrue(result_distinct.feasible)
        self.assertAlmostEqual(result_dup.optimal_worst_time, 10.0)
        self.assertGreaterEqual(
            result_distinct.optimal_worst_time, result_dup.optimal_worst_time
        )
        # The restricted root cannot use the (x0, x0) redundancy batch.
        root = result_distinct.tree
        self.assertEqual(root.kind, "decision")
        self.assertNotEqual(root.batch, ("x0", "x0"))
        report = replay(result_distinct)
        self.assertTrue(report.ok, msg=report.mismatches)


if __name__ == "__main__":
    unittest.main()
