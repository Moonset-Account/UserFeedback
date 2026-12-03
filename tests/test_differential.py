"""Differential test: planner vs exhaustive reference on random graphs.

This is the strongest check in the suite.  The reference recomputes the
hypothesis space and minimax depth from first principles, so any planner
bug (a missed probe, a wrong tie-break, a mishandled re-test, a bad terminal
condition) shows up as a disagreement.
"""

import random
import unittest

import reference

from regression_localizer import FAIL, MAX_COMMITS, PASS, CommitGraph, plan_next


def random_graph(rng, n):
    names = [f"c{i}" for i in range(n)]
    mapping = {}
    for i, name in enumerate(names):
        if i == 0:
            mapping[name] = []
            continue
        # Bias towards merges so diamond/multi-parent shapes are exercised.
        choice = rng.random()
        if choice < 0.35:
            mapping[name] = []
        elif choice < 0.75:
            mapping[name] = [names[i - 1]]
        else:
            parents = rng.sample(names[:i], min(2, i))
            mapping[name] = parents
    return CommitGraph.from_mapping(mapping), names


def reference_plan(graph, probes, records):
    base = reference.blame(graph, records)
    if not base:
        return "inconsistent", None, None
    if len(base) == 1:
        return "identified", 0, None
    if not reference.separable(graph, probes, sorted(base)):
        return "ambiguous", None, None
    best, picks = None, []
    for probe in sorted(probes):
        worst, usable = 0, True
        for answer in (FAIL, PASS):
            child = reference.blame(graph, records + [(probe, answer)])
            if not child:
                continue
            if child == base:
                usable = False
                break
            worst = max(
                worst,
                reference.brute_depth(graph, probes, records + [(probe, answer)]),
            )
        if not usable:
            continue
        cost = 1 + worst
        if best is None or cost < best:
            best, picks = cost, [probe]
        elif cost == best:
            picks.append(probe)
    return "planned", best, tuple(sorted(picks))


class DifferentialTests(unittest.TestCase):
    def test_random_graphs_of_at_most_four_commits(self):
        rng = random.Random(20261203)
        for _ in range(300):
            n = rng.randint(1, 4)
            graph, names = random_graph(rng, n)
            probes = rng.sample(names, rng.randint(1, n))
            records = [
                (rng.choice(probes), rng.choice([FAIL, PASS]))
                for _ in range(rng.randint(0, 2))
            ]
            plan = plan_next(graph, probes, records)
            status, cost, ties = reference_plan(graph, probes, records)
            message = f"{names} probes={probes} records={records}"
            self.assertEqual(plan.status, status, message)
            if status == "planned":
                self.assertEqual(plan.worst_case_runs, cost, message)
                self.assertEqual(plan.tied_probes, ties, message)
                self.assertEqual(plan.next_probe, ties[0], message)

    def test_random_graphs_with_five_commits(self):
        rng = random.Random(7)
        for _ in range(60):
            graph, names = random_graph(rng, 5)
            probes = names
            records = [(names[-1], FAIL)]
            plan = plan_next(graph, probes, records)
            status, cost, ties = reference_plan(graph, probes, records)
            self.assertEqual(plan.status, status, names)
            if status == "planned":
                self.assertEqual(plan.worst_case_runs, cost, names)
                self.assertEqual(plan.tied_probes, ties, names)


class CapTests(unittest.TestCase):
    def test_twelve_commit_graph_plans_quickly(self):
        names = [f"c{i}" for i in range(MAX_COMMITS)]
        mapping = {names[0]: []} | {
            names[i]: [names[i - 1]] for i in range(1, MAX_COMMITS)
        }
        graph = CommitGraph.from_mapping(mapping)
        plan = plan_next(graph, names, [(names[-1], FAIL)])
        self.assertEqual(plan.status, "planned")
        self.assertGreaterEqual(plan.worst_case_runs, 1)
        self.assertIn(plan.next_probe, names)

    def test_twelve_commit_merge_graph_plans_quickly(self):
        names = [f"c{i}" for i in range(MAX_COMMITS)]
        mapping = {names[0]: []}
        for i in range(1, MAX_COMMITS - 1):
            mapping[names[i]] = [names[i - 1]]
        # Final commit merges the tip with an earlier side commit.
        mapping[names[-1]] = [names[-2], names[3]]
        graph = CommitGraph.from_mapping(mapping)
        plan = plan_next(graph, names, [(names[-1], FAIL)])
        self.assertEqual(plan.status, "planned")
        self.assertIn(plan.next_probe, names)

    def test_thirteen_commits_are_rejected(self):
        names = [f"c{i}" for i in range(MAX_COMMITS + 1)]
        mapping = {names[0]: []} | {
            names[i]: [names[i - 1]] for i in range(1, len(names))
        }
        graph = CommitGraph.from_mapping(mapping)
        with self.assertRaises(ValueError):
            plan_next(graph, names, [])

    def test_probes_must_belong_to_the_graph(self):
        graph, names = random_graph(random.Random(1), 3)
        with self.assertRaises(ValueError):
            plan_next(graph, names + ["ghost"], [])


if __name__ == "__main__":
    unittest.main()
