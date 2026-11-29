import pathlib
import random
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from bruteforce import brute_force_min_cost
from weight_versions import plan_transfers, read, replay_plan, write


class TestKnownCases(unittest.TestCase):
    def test_everything_fits_means_zero_cost(self):
        events = [write(0), read(0), write(1), read(1), read(0), read(1)]
        plan = plan_transfers(events, {0: 2, 1: 3}, {0: 5, 1: 7}, capacity=5)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 0)
        self.assertEqual(plan.peak_resident_bytes, 5)

    def test_single_slot_alternation_pays_each_refetch(self):
        events = [write(0), read(0), write(1), read(1), read(0), read(1)]
        plan = plan_transfers(events, {0: 3, 1: 3}, {0: 4, 1: 9}, capacity=3)
        self.assertTrue(plan.feasible)
        # v0 must leave when v1 is written; each later read re-fetches.
        self.assertEqual(plan.total_cost, 4 + 9)
        self.assertEqual(plan.peak_resident_bytes, 3)

    def test_eviction_choice_picks_cheapest_refetch(self):
        events = [write(0), write(1), write(2), read(0), read(1), read(2)]
        sizes = {0: 1, 1: 1, 2: 1}
        costs = {0: 5, 1: 3, 2: 9}
        plan = plan_transfers(events, sizes, costs, capacity=2)
        self.assertTrue(plan.feasible)
        # Keep {v0, v2}: only v1 (cheapest) is ever fetched back.
        self.assertEqual(plan.total_cost, 3)
        third_write = plan.steps[2]
        self.assertEqual(third_write.kind, "write")
        self.assertEqual(third_write.version, 2)
        self.assertEqual(third_write.evicted, (1,))

    def test_write_and_evict_are_free_only_refetch_costs(self):
        events = [write(0), write(1), read(0)]
        plan = plan_transfers(events, {0: 1, 1: 1}, {0: 7, 1: 2}, capacity=1)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 7)

    def test_oversized_version_is_infeasible(self):
        plan = plan_transfers([write(0), read(0)], {0: 10}, {0: 1}, capacity=4)
        self.assertFalse(plan.feasible)
        self.assertIsNone(plan.total_cost)

    def test_invalid_traces_rejected(self):
        with self.assertRaises(ValueError):
            plan_transfers([read(0)], {0: 1}, {0: 1}, 4)  # read before write
        with self.assertRaises(ValueError):
            plan_transfers([write(0), write(0)], {0: 1}, {0: 1}, 4)  # rewritten
        with self.assertRaises(ValueError):
            plan_transfers([("flush", 0)], {0: 1}, {0: 1}, 4)  # unknown kind
        with self.assertRaises(KeyError):
            plan_transfers([write(0)], {}, {0: 1}, 4)  # missing size


def _random_trace(rng, n_versions, n_events):
    events = []
    written = []
    next_version = 0
    for _ in range(n_events):
        if next_version < n_versions and (not written or rng.random() < 0.35):
            events.append(write(next_version))
            written.append(next_version)
            next_version += 1
        else:
            events.append(read(rng.choice(written)))
    return events


class TestAgainstBruteForce(unittest.TestCase):
    def test_random_traces_match_exhaustive_optimum(self):
        rng = random.Random(20261130)
        trials = 0
        for _ in range(60):
            n_versions = rng.randint(2, 8)
            n_events = rng.randint(6, 16)
            events = _random_trace(rng, n_versions, n_events)
            versions = sorted({v for _, v in events})
            sizes = {v: rng.randint(1, 5) for v in versions}
            costs = {v: rng.randint(0, 9) for v in versions}
            capacity = rng.randint(max(sizes.values()), sum(sizes.values()))
            plan = plan_transfers(events, sizes, costs, capacity)
            expected = brute_force_min_cost(events, sizes, costs, capacity)
            self.assertTrue(plan.feasible)
            self.assertEqual(
                plan.total_cost,
                expected,
                msg=f"events={events} sizes={sizes} costs={costs} cap={capacity}",
            )
            # The plan must also survive a step-by-step replay audit.
            report = replay_plan(events, plan, sizes, costs)
            self.assertTrue(report.consistent)
            self.assertTrue(report.capacity_respected)
            self.assertEqual(report.total_transfer_cost, plan.total_cost)
            self.assertEqual(report.peak_resident_bytes, plan.peak_resident_bytes)
            trials += 1
        self.assertEqual(trials, 60)

    def test_twelve_version_trace_matches_exhaustive_optimum(self):
        # Upper end of the required scale: 12 versions, tight memory.
        rng = random.Random(7)
        events = []
        for v in range(12):
            events.append(write(v))
            if v > 0 and rng.random() < 0.6:
                events.append(read(rng.randrange(v)))
        while len(events) < 24:
            events.append(read(rng.randrange(12)))
        versions = sorted({v for _, v in events})
        self.assertEqual(len(versions), 12)
        sizes = {v: rng.randint(2, 6) for v in versions}
        costs = {v: rng.randint(1, 9) for v in versions}
        capacity = 12  # room for only a few versions at once
        plan = plan_transfers(events, sizes, costs, capacity)
        expected = brute_force_min_cost(events, sizes, costs, capacity)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, expected)
        report = replay_plan(events, plan, sizes, costs)
        self.assertTrue(report.consistent)
        self.assertTrue(report.capacity_respected)


if __name__ == "__main__":
    unittest.main()
