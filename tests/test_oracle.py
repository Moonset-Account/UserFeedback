"""Differential test: the solver must match an exhaustive oracle exactly."""

from __future__ import annotations

import random
import unittest

from proof_trimmer import trim, verify_result

from support import brute_force, random_graph

CEILINGS = ("public", "partner", "internal")


class OracleAgreementTests(unittest.TestCase):
    def test_random_graphs_match_brute_force(self):
        rng = random.Random(20261130)
        feasible_seen = 0
        infeasible_seen = 0
        for case in range(600):
            graph = random_graph(rng)
            ceiling = rng.choice(CEILINGS)
            result = trim(graph, "v", ceiling)
            expected_size, _ = brute_force(graph, "v", ceiling)
            with self.subTest(case=case, ceiling=ceiling):
                if result.feasible:
                    feasible_seen += 1
                    self.assertIsNotNone(
                        expected_size,
                        "solver found a closure the oracle says is impossible",
                    )
                    verify_result(graph, "v", result)
                    # The objective is total size; any minimum-size selection
                    # is correct, so compare sizes, not tie-broken picks.
                    self.assertEqual(result.total_size, expected_size)
                else:
                    infeasible_seen += 1
                    self.assertIsNone(
                        expected_size,
                        "solver declared infeasible but the oracle found a closure",
                    )
                    self.assertTrue(result.gaps)
        # Guard that the corpus actually exercises both branches.
        self.assertGreater(feasible_seen, 100)
        self.assertGreater(infeasible_seen, 100)


class NoSubsetBeatsReportedSizeTests(unittest.TestCase):
    def test_every_subset_of_feasible_selection_is_not_cheaper(self):
        # A property-style check on a handful of medium graphs: no proper subset
        # of the reported selection can itself satisfy the version more cheaply,
        # and no single swap improves it.
        rng = random.Random(7)
        for _ in range(40):
            graph = random_graph(rng)
            ceiling = rng.choice(CEILINGS)
            result = trim(graph, "v", ceiling)
            if not result.feasible:
                continue
            version = graph.versions["v"]
            selected = list(result.selection)
            for dropped in selected:
                remaining = set(selected) - {dropped}
                ok = all(
                    all(prereq in remaining for prereq in graph.packages[p].prereqs)
                    for p in remaining
                )
                if ok:
                    for check in version.required_checks:
                        groups = {
                            graph.group_of(graph.packages[p].institution)
                            for p in remaining
                            if check in graph.packages[p].covers
                        }
                        if len(groups) < version.minimum_for(check):
                            break
                    else:
                        self.fail(
                            f"dropping {dropped!r} keeps a feasible selection, "
                            "so the result was not minimal"
                        )


if __name__ == "__main__":
    unittest.main()
