"""Normal / happy-path scenarios and minimax cost optimality."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from verification_strategy import (  # noqa: E402
    BranchWitness,
    Challenge,
    Strategy,
    UNAVAILABLE,
    VerificationProblem,
    execute,
    generate_strategy,
    solve,
    strategy_to_json,
    validate_strategy,
)


def two_candidate_problem(**kwargs):
    return VerificationProblem(
        candidates={
            "alice": {"q": {"A"}},
            "bob": {"q": {"B"}},
        },
        challenges={"q": kwargs.pop("cost", 3)},
        max_rounds=kwargs.pop("max_rounds", 1),
        **kwargs,
    )


class TestNormalScenarios(unittest.TestCase):
    def test_single_candidate_confirms_without_asking(self):
        problem = VerificationProblem(
            candidates={"only": {"q1": {"a"}, "q2": {"b"}}},
            challenges={"q1": 1, "q2": 2},
            max_rounds=0,
            unavailable_limit=1,
        )
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        self.assertTrue(result.root.is_confirmation)
        self.assertEqual(result.root.confirm, "only")
        self.assertIsNone(result.root.challenge)
        self.assertEqual(result.worst_case_cost, 0)
        self.assertEqual(result.worst_case_rounds, 0)
        transcripts = list(result.iter_transcripts())
        self.assertEqual(len(transcripts), 1)
        self.assertEqual(transcripts[0].steps, ())
        self.assertEqual(transcripts[0].confirmation, "only")
        report = validate_strategy(problem, result)
        report.assert_ok()
        self.assertEqual(report.transcript_count, 1)

    def test_one_challenge_two_candidates_structure_and_execution(self):
        problem = two_candidate_problem(cost=3, max_rounds=1, unavailable_limit=0)
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        self.assertEqual(result.root.challenge, "q")
        self.assertEqual(set(result.root.outcomes), {"A", "B"})
        self.assertEqual(result.worst_case_cost, 3)
        self.assertEqual(result.worst_case_rounds, 1)

        report = validate_strategy(problem, result)
        report.assert_ok()
        self.assertEqual(report.transcript_count, 2)
        self.assertEqual(report.max_cost, 3)

        ok_a = execute(result, ["A"])
        self.assertTrue(ok_a.ok)
        self.assertEqual(ok_a.confirmed_identity, "alice")
        ok_b = execute(result, ["B"])
        self.assertEqual(ok_b.confirmed_identity, "bob")

    def test_cheaper_fully_splitting_challenge_is_chosen(self):
        problem = VerificationProblem(
            candidates={
                "alice": {"q_cheap": {"A1"}, "q_expensive": {"E1"}},
                "bob": {"q_cheap": {"B1"}, "q_expensive": {"E2"}},
            },
            challenges={"q_cheap": 1, "q_expensive": 5},
            max_rounds=1,
            unavailable_limit=0,
        )
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        self.assertEqual(result.root.challenge, "q_cheap")
        self.assertEqual(result.worst_case_cost, 1)
        report = validate_strategy(problem, result)
        report.assert_ok()

    def test_cost_tie_is_deterministic_and_reproducible(self):
        problem = VerificationProblem(
            candidates={
                "alice": {"q_a": {"A"}, "q_b": {"a"}},
                "bob": {"q_a": {"B"}, "q_b": {"b"}},
            },
            challenges={"q_a": 2, "q_b": 2},
            max_rounds=1,
            unavailable_limit=0,
        )
        first = solve(problem)
        second = solve(problem)
        self.assertIsInstance(first, Strategy)
        self.assertEqual(first.root.challenge, "q_a")  # input-order tie break
        self.assertEqual(strategy_to_json(first), strategy_to_json(second))

    def test_zero_cost_challenges(self):
        problem = VerificationProblem(
            candidates={
                "c1": {"q": {"1"}},
                "c2": {"q": {"2"}},
                "c3": {"q": {"3"}},
            },
            challenges={"q": 0},
            max_rounds=1,
            unavailable_limit=0,
        )
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        self.assertEqual(result.worst_case_cost, 0)
        report = validate_strategy(problem, result)
        report.assert_ok()
        self.assertEqual(report.max_cost, 0)

    def test_challenge_dataclass_and_generate_alias(self):
        problem = VerificationProblem(
            candidates={
                "alice": {"q": {"A"}},
                "bob": {"q": {"B"}},
            },
            challenges={"q": Challenge(id="q", cost=2)},
            max_rounds=1,
            unavailable_limit=0,
        )
        result = generate_strategy(
            candidates=problem.candidates,
            challenges=problem.challenges,
            max_rounds=1,
            unavailable_limit=0,
        )
        self.assertIsInstance(result, Strategy)
        self.assertEqual(result.worst_case_cost, 2)
        validate_strategy(problem, result).assert_ok()

    def test_adaptive_grouping_minimax_cost(self):
        # q_split separates c3 from the {c1,c2} pair cheaply; q_pair splits
        # the pair (and overlaps c3 on answer "x"); q_all splits everyone
        # expensively.  With R=2 the optimal worst-case cost is 5:
        # q_split(1) then q_pair(4) on the ambiguous branch.
        candidates = {
            "c1": {"q_split": {"g1"}, "q_pair": {"x"}, "q_all": {"u1"}},
            "c2": {"q_split": {"g1"}, "q_pair": {"y"}, "q_all": {"u2"}},
            "c3": {"q_split": {"g2"}, "q_pair": {"x"}, "q_all": {"u3"}},
        }
        problem = VerificationProblem(
            candidates=candidates,
            challenges={"q_split": 1, "q_pair": 4, "q_all": 10},
            max_rounds=2,
            unavailable_limit=0,
        )
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        self.assertEqual(result.root.challenge, "q_split")
        self.assertEqual(result.worst_case_cost, 5)
        self.assertEqual(result.worst_case_rounds, 2)
        validate_strategy(problem, result).assert_ok()

        observed = {}
        for transcript in result.iter_transcripts():
            key = tuple((step.challenge, step.receipt) for step in transcript.steps)
            observed[key] = (transcript.confirmation, transcript.cost)

        self.assertEqual(
            observed[(("q_split", "g2"),)],
            ("c3", 1),
        )
        self.assertEqual(
            observed[(("q_split", "g1"), ("q_pair", "x"))],
            ("c1", 5),
        )
        self.assertEqual(
            observed[(("q_split", "g1"), ("q_pair", "y"))],
            ("c2", 5),
        )
        self.assertEqual(len(observed), 3)

        # The delivered tree is directly executable along each branch.
        self.assertEqual(execute(result, ["g2"]).confirmed_identity, "c3")
        self.assertEqual(execute(result, ["g1", "x"]).confirmed_identity, "c1")
        self.assertEqual(execute(result, ["g1", "y"]).confirmed_identity, "c2")


class TestFeasibilityFirst(unittest.TestCase):
    def test_robust_outage_default_makes_r1_splitter_infeasible(self):
        # A single round cannot survive the UNAVAILABLE receipt: the outage
        # branch keeps both candidates and has no rounds left.
        problem = two_candidate_problem(cost=1, max_rounds=1, unavailable_limit=1)
        result = solve(problem)
        self.assertIsInstance(result, BranchWitness)
        self.assertEqual(len(result.steps), 1)
        self.assertTrue(result.steps[0].unavailable)
        self.assertEqual(result.steps[0].receipt, UNAVAILABLE)
        self.assertEqual(set(result.candidates), {"alice", "bob"})
        self.assertEqual(result.rounds_remaining, 0)
        self.assertIn("max_rounds", result.reason)

    def test_outage_disabled_restores_feasibility(self):
        problem = two_candidate_problem(cost=1, max_rounds=1, unavailable_limit=0)
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        validate_strategy(problem, result).assert_ok()


if __name__ == "__main__":
    unittest.main(verbosity=2)
