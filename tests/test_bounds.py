"""End-to-end tests: replay volumes, exact bounds, attaining tables."""
import unittest
from fractions import Fraction

from capacity_bounds import (
    MAX_SCENARIOS,
    Observation,
    Request,
    Route,
    Scenario,
    analyze,
)

F = Fraction

# Domains "dc-power" / "net"; backends "alpha" / "beta".
# Routes: r1 -> alpha, r2 -> beta, r3 -> beta (r2/r3 share a backend).
BASELINE = Scenario(
    name="baseline",
    failed_domains=frozenset(),
    routes=(Route("r1", "alpha"), Route("r2", "beta")),
    capacities={"alpha": 10, "beta": 6},
)
S1 = Scenario(  # dc-power down: only r2 remains
    name="s1",
    failed_domains=frozenset({"dc-power"}),
    routes=(Route("r2", "beta"),),
    capacities={"beta": 6},
)
S2 = Scenario(  # net down: r1 preferred, r3 as overflow
    name="s2",
    failed_domains=frozenset({"net"}),
    routes=(Route("r1", "alpha"), Route("r3", "beta")),
    capacities={"alpha": 10, "beta": 4},
)
S3 = Scenario(  # both down: only r3, but with more headroom
    name="s3",
    failed_domains=frozenset({"dc-power", "net"}),
    routes=(Route("r3", "beta"),),
    capacities={"beta": 8},
)
SCENARIOS = [S1, S2, S3]
REQUESTS = [
    Request("q1", priority=3, demand=4),
    Request("q2", priority=2, demand=4),
    Request("q3", priority=1, demand=4),
]
MARGINALS = [
    Observation(("dc-power",), F(1, 4), F(1, 4)),
    Observation(("net",), F(1, 4), F(1, 4)),
]
JOINT_WIDE = Observation(("dc-power", "net"), F(0), F(1, 8))


def assert_table_valid(testcase, cert, observations, weights):
    table = cert.as_dict()
    testcase.assertEqual(set(table), {"baseline", "s1", "s2", "s3"})
    probs = [table["baseline"], table["s1"], table["s2"], table["s3"]]
    testcase.assertTrue(all(p >= 0 for p in probs))
    testcase.assertEqual(sum(probs), F(1))
    for obs in observations:
        doms = set(obs.domains)
        rate = sum(
            p
            for p, s in zip(probs, [BASELINE, *SCENARIOS])
            if doms <= s.failed_domains
        )
        testcase.assertLessEqual(obs.lower, rate, obs.describe())
        testcase.assertLessEqual(rate, obs.upper, obs.describe())
    # the table must actually attain the certified success rate
    attained = sum(w * p for w, p in zip(weights, probs))
    testcase.assertEqual(attained, cert.success_rate)


class TestReplayStage(unittest.TestCase):
    def test_replay_volumes(self):
        result = analyze(BASELINE, SCENARIOS, REQUESTS, MARGINALS + [JOINT_WIDE])
        volumes = {rep.scenario: rep.served_volume for rep in result.replay}
        self.assertEqual(
            volumes, {"baseline": F(12), "s1": F(4), "s2": F(12), "s3": F(8)}
        )
        ratios = {rep.scenario: rep.success_ratio for rep in result.replay}
        self.assertEqual(
            ratios,
            {"baseline": F(1), "s1": F(1, 3), "s2": F(1), "s3": F(2, 3)},
        )


class TestExactBounds(unittest.TestCase):
    def test_bounds_and_attaining_tables(self):
        obs = MARGINALS + [JOINT_WIDE]
        result = analyze(BASELINE, SCENARIOS, REQUESTS, obs)
        self.assertTrue(result.feasible)
        # rate = 5/6 + p3/3 with p3 in [0, 1/8]  ->  [5/6, 7/8]
        self.assertEqual(result.lower.success_rate, F(5, 6))
        self.assertEqual(result.upper.success_rate, F(7, 8))
        self.assertEqual(
            result.lower.as_dict(),
            {"baseline": F(1, 2), "s1": F(1, 4), "s2": F(1, 4), "s3": F(0)},
        )
        self.assertEqual(
            result.upper.as_dict(),
            {"baseline": F(5, 8), "s1": F(1, 8), "s2": F(1, 8), "s3": F(1, 8)},
        )
        weights = [F(1), F(1, 3), F(1), F(2, 3)]
        assert_table_valid(self, result.lower, obs, weights)
        assert_table_valid(self, result.upper, obs, weights)

    def test_same_marginals_different_provable_guarantees(self):
        # Identical marginal observations; only the joint observation moves.
        low_joint = analyze(
            BASELINE, SCENARIOS, REQUESTS,
            MARGINALS + [Observation(("dc-power", "net"), F(0), F(0))],
        )
        high_joint = analyze(
            BASELINE, SCENARIOS, REQUESTS,
            MARGINALS + [Observation(("dc-power", "net"), F(1, 8), F(1, 8))],
        )
        self.assertEqual(low_joint.lower.success_rate, F(5, 6))
        self.assertEqual(low_joint.upper.success_rate, F(5, 6))
        self.assertEqual(high_joint.lower.success_rate, F(7, 8))
        self.assertEqual(high_joint.upper.success_rate, F(7, 8))
        # The provable guarantee genuinely differs under identical marginals.
        self.assertLess(
            low_joint.lower.success_rate, high_joint.lower.success_rate
        )

    def test_tighter_joint_interval_nests_bounds(self):
        wide = analyze(BASELINE, SCENARIOS, REQUESTS, MARGINALS + [JOINT_WIDE])
        tight = analyze(
            BASELINE, SCENARIOS, REQUESTS,
            MARGINALS + [Observation(("dc-power", "net"), F(1, 16), F(1, 16))],
        )
        # rate pinned at 5/6 + (1/16)/3 = 41/48 on both ends
        self.assertEqual(tight.lower.success_rate, F(41, 48))
        self.assertEqual(tight.upper.success_rate, F(41, 48))
        self.assertLess(wide.lower.success_rate, tight.lower.success_rate)
        self.assertLess(tight.upper.success_rate, wide.upper.success_rate)

    def test_no_observations_span_full_range(self):
        result = analyze(BASELINE, SCENARIOS, REQUESTS, [])
        self.assertTrue(result.feasible)
        self.assertEqual(result.lower.success_rate, F(1, 3))  # worst scenario
        self.assertEqual(result.upper.success_rate, F(1))     # best scenario
        weights = [F(1), F(1, 3), F(1), F(2, 3)]
        assert_table_valid(self, result.lower, [], weights)
        assert_table_valid(self, result.upper, [], weights)

    def test_zero_scenarios_degenerate(self):
        result = analyze(BASELINE, [], REQUESTS, [])
        self.assertTrue(result.feasible)
        self.assertEqual(result.lower.success_rate, F(1))
        self.assertEqual(result.upper.success_rate, F(1))
        self.assertEqual(result.lower.as_dict(), {"baseline": F(1)})

    def test_string_fraction_inputs(self):
        obs = [
            Observation(("dc-power",), "1/4", "1/4"),
            Observation(("net",), "0.25", "0.25"),
            Observation(("dc-power", "net"), "0", "1/8"),
        ]
        result = analyze(BASELINE, SCENARIOS, REQUESTS, obs)
        self.assertEqual(result.lower.success_rate, F(5, 6))
        self.assertEqual(result.upper.success_rate, F(7, 8))

    def test_eight_scenarios_accepted_nine_rejected(self):
        extra = [
            Scenario(
                name=f"extra{i}",
                failed_domains=frozenset({f"d{i}"}),
                routes=(Route("r1", "alpha"),),
                capacities={"alpha": 10},
            )
            for i in range(8)
        ]
        ok = analyze(BASELINE, extra[:8], REQUESTS, [])
        self.assertTrue(ok.feasible)
        with self.assertRaises(ValueError):
            analyze(BASELINE, extra[:8] + [S1], REQUESTS, [])
        self.assertEqual(MAX_SCENARIOS, 8)

    def test_baseline_must_be_failure_free(self):
        bad = Scenario(
            name="bad",
            failed_domains=frozenset({"dc-power"}),
            routes=(Route("r1", "alpha"),),
            capacities={"alpha": 1},
        )
        with self.assertRaises(ValueError):
            analyze(bad, SCENARIOS, REQUESTS, [])

    def test_empty_requests_rejected(self):
        with self.assertRaises(ValueError):
            analyze(BASELINE, SCENARIOS, [], [])


if __name__ == "__main__":
    unittest.main()
