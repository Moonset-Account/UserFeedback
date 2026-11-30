"""Tests for incompatible observations and the returned conflict sets."""
import unittest
from fractions import Fraction
from itertools import combinations

from capacity_bounds import Observation, Request, Route, Scenario, analyze

F = Fraction

BASELINE = Scenario(
    name="baseline",
    failed_domains=frozenset(),
    routes=(Route("r1", "b1"),),
    capacities={"b1": 10},
)
SA = Scenario(
    name="sA",
    failed_domains=frozenset({"A"}),
    routes=(Route("r1", "b1"),),
    capacities={"b1": 4},
)
SB = Scenario(
    name="sB",
    failed_domains=frozenset({"B"}),
    routes=(Route("r1", "b1"),),
    capacities={"b1": 4},
)
SAB = Scenario(
    name="sAB",
    failed_domains=frozenset({"A", "B"}),
    routes=(Route("r1", "b1"),),
    capacities={"b1": 2},
)
SCENARIOS = [SA, SB, SAB]
REQUESTS = [Request("q", priority=1, demand=4)]


def key(obs):
    return (obs.domains, obs.lower, obs.upper)


class TestThreeWayConflict(unittest.TestCase):
    """P(A)=4/5, P(B)=4/5, P(AB)<=1/10 force P(A or B) >= 3/2 > 1."""

    OBS = [
        Observation(("A",), F(4, 5), F(4, 5)),
        Observation(("B",), F(4, 5), F(4, 5)),
        Observation(("A", "B"), F(0), F(1, 10)),
    ]

    def test_conflict_reported(self):
        result = analyze(BASELINE, SCENARIOS, REQUESTS, self.OBS)
        self.assertFalse(result.feasible)
        self.assertIsNone(result.lower)
        self.assertIsNone(result.upper)
        # replay is still available for the capacity team
        self.assertEqual(len(result.replay), 4)
        self.assertEqual({key(o) for o in result.conflicts}, {key(o) for o in self.OBS})

    def test_conflict_is_minimal_and_recomputable(self):
        result = analyze(BASELINE, SCENARIOS, REQUESTS, self.OBS)
        conflicts = list(result.conflicts)
        # the returned set alone is already incompatible (independent recheck)
        recheck = analyze(BASELINE, SCENARIOS, REQUESTS, conflicts)
        self.assertFalse(recheck.feasible)
        # removing any single observation restores compatibility
        for i in range(len(conflicts)):
            subset = conflicts[:i] + conflicts[i + 1 :]
            sub = analyze(BASELINE, SCENARIOS, REQUESTS, subset)
            self.assertTrue(
                sub.feasible, f"subset without {subset!r} should be feasible"
            )

    def test_every_proper_subset_feasible(self):
        for r in (1, 2):
            for subset in combinations(self.OBS, r):
                sub = analyze(BASELINE, SCENARIOS, REQUESTS, list(subset))
                self.assertTrue(sub.feasible)


class TestPairwiseConflictWithBystander(unittest.TestCase):
    """Two contradictory marginals on A plus one unrelated observation."""

    OBS = [
        Observation(("A",), F(9, 10), F(1)),
        Observation(("A",), F(0), F(1, 10)),
        Observation(("B",), F(0), F(1, 2)),
    ]

    def test_only_the_contradicting_pair_is_returned(self):
        result = analyze(BASELINE, SCENARIOS, REQUESTS, self.OBS)
        self.assertFalse(result.feasible)
        self.assertEqual(
            {key(o) for o in result.conflicts},
            {key(self.OBS[0]), key(self.OBS[1])},
        )

    def test_conflict_subset_recheck(self):
        result = analyze(BASELINE, SCENARIOS, REQUESTS, self.OBS)
        conflicts = list(result.conflicts)
        self.assertFalse(analyze(BASELINE, SCENARIOS, REQUESTS, conflicts).feasible)
        for i in range(len(conflicts)):
            subset = conflicts[:i] + conflicts[i + 1 :]
            self.assertTrue(analyze(BASELINE, SCENARIOS, REQUESTS, subset).feasible)


class TestCompatibleObservationsYieldNoConflict(unittest.TestCase):
    def test_consistent_joint_and_marginals(self):
        obs = [
            Observation(("A",), F(1, 4), F(1, 2)),
            Observation(("B",), F(1, 4), F(1, 2)),
            Observation(("A", "B"), F(0), F(1, 4)),
        ]
        result = analyze(BASELINE, SCENARIOS, REQUESTS, obs)
        self.assertTrue(result.feasible)
        self.assertEqual(result.conflicts, ())
        self.assertLessEqual(
            result.lower.success_rate, result.upper.success_rate
        )


if __name__ == "__main__":
    unittest.main()
