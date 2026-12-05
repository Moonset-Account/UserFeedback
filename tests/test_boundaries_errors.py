"""Boundary conditions, one-use constraint, input validation and errors."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from verification_strategy import (  # noqa: E402
    BranchWitness,
    Challenge,
    InfeasibleVerification,
    ProblemValidationError,
    Strategy,
    VerificationProblem,
    build_strategy,
    solve,
    validate_strategy,
)


class TestRoundBoundaries(unittest.TestCase):
    def test_zero_rounds_with_multiple_candidates_returns_empty_path_witness(self):
        problem = VerificationProblem(
            candidates={"a": {"q": {"A"}}, "b": {"q": {"B"}}},
            challenges={"q": 1},
            max_rounds=0,
            unavailable_limit=1,
        )
        result = solve(problem)
        self.assertIsInstance(result, BranchWitness)
        self.assertEqual(result.steps, ())
        self.assertEqual(set(result.candidates), {"a", "b"})
        self.assertEqual(result.rounds_remaining, 0)
        self.assertEqual(result.challenges_used, ())
        self.assertIn("max_rounds", result.reason)
        text = result.describe()
        self.assertIn("Review branch", text)
        self.assertIn("'a'", text)

    def test_exact_minimum_rounds_feasible_one_less_witness(self):
        # Chain-like discrimination (outage disabled to isolate rounds):
        # q1 peels off c3; q2 splits the {c1,c2} pair but overlaps c3, so
        # no single challenge resolves everyone.
        candidates = {
            "c1": {"q1": {"g1"}, "q2": {"p1"}},
            "c2": {"q1": {"g1"}, "q2": {"p2"}},
            "c3": {"q1": {"g2"}, "q2": {"p1"}},
        }
        challenges = {"q1": 1, "q2": 1}

        tight = VerificationProblem(
            candidates=candidates, challenges=challenges,
            max_rounds=1, unavailable_limit=0,
        )
        tight_result = solve(tight)
        self.assertIsInstance(tight_result, BranchWitness)
        # Deterministic first failing branch: q1 -> answer 'g1' leaves pair.
        self.assertEqual(len(tight_result.steps), 1)
        self.assertEqual(tight_result.steps[0].challenge, "q1")
        self.assertEqual(tight_result.steps[0].receipt, "g1")
        self.assertEqual(set(tight_result.candidates), {"c1", "c2"})
        self.assertEqual(tight_result.rounds_remaining, 0)

        enough = VerificationProblem(
            candidates=candidates, challenges=challenges,
            max_rounds=2, unavailable_limit=0,
        )
        enough_result = solve(enough)
        self.assertIsInstance(enough_result, Strategy)
        report = validate_strategy(enough, enough_result)
        report.assert_ok()
        self.assertEqual(report.max_rounds, 2)
        for transcript in enough_result.iter_transcripts():
            self.assertLessEqual(transcript.rounds, 2)

    def test_identical_answer_sets_are_indistinguishable(self):
        candidates = {
            "a": {"q1": {"same"}, "q2": {"also"}},
            "b": {"q1": {"same"}, "q2": {"also"}},
            "c": {"q1": {"same"}, "q2": {"also"}},
        }
        problem = VerificationProblem(
            candidates=candidates,
            challenges={"q1": 1, "q2": 1},
            max_rounds=5,
            unavailable_limit=0,
        )
        result = solve(problem)
        self.assertIsInstance(result, BranchWitness)
        self.assertEqual(set(result.candidates), {"a", "b", "c"})
        # Every challenge gets consumed along the review path (each once).
        self.assertEqual(len(result.steps), 2)
        self.assertEqual(
            [step.challenge for step in result.steps], ["q1", "q2"]
        )

    def test_each_challenge_used_at_most_once_on_every_path(self):
        candidates = {
            "alice": {"q0": {"g1"}, "q1": {"x1"}, "q2": {"p1"}},
            "bob": {"q0": {"g1"}, "q1": {"x2"}, "q2": {"p2"}},
            "carol": {"q0": {"g2"}, "q1": {"x3"}, "q2": {"p1"}},
        }
        problem = VerificationProblem(
            candidates=candidates,
            challenges={"q0": 1, "q1": 100, "q2": 2},
            max_rounds=3,
            unavailable_limit=1,
        )
        strategy = solve(problem)
        self.assertIsInstance(strategy, Strategy)
        report = validate_strategy(problem, strategy)
        report.assert_ok()
        self.assertEqual(report.repeated_challenge_paths, 0)
        for transcript in strategy.iter_transcripts():
            ids = [step.challenge for step in transcript.steps]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertLessEqual(len(ids), 3)


class TestMultiAnswerAndValues(unittest.TestCase):
    def test_candidate_may_give_several_answers(self):
        # Deterministic overlapping-answer instance (also uses list-valued
        # answer sets): c1 may answer q0 with either 'q0-a0' or 'q0-a1', so
        # the q0-a1 branch contains {c0,c1} and must continue with q1.
        candidates = {
            "c0": {"q0": {"q0-a1"}, "q1": ["q1-a3", "q1-a2"]},
            "c1": {"q0": ["q0-a0", "q0-a1"], "q1": {"q1-a0"}},
            "c2": {"q0": {"q0-a2"}, "q1": ["q1-a0", "q1-a2"]},
        }
        problem = VerificationProblem(
            candidates=candidates,
            challenges={"q0": 1, "q1": 5},
            max_rounds=3,
            unavailable_limit=0,
        )
        strategy = solve(problem)
        self.assertIsInstance(strategy, Strategy)
        self.assertEqual(strategy.root.challenge, "q0")
        self.assertEqual(strategy.worst_case_cost, 6)
        validate_strategy(problem, strategy).assert_ok()

        root = strategy.root
        self.assertEqual(set(root.outcomes), {"q0-a0", "q0-a1", "q0-a2"})
        # 'q0-a0' alone confirms the multi-answer candidate c1...
        self.assertEqual(root.outcomes["q0-a0"].confirm, "c1")
        # ...while 'q0-a1' can be given by both c0 and c1 (overlap branch).
        overlap_node = root.outcomes["q0-a1"]
        self.assertEqual(overlap_node.candidates, ("c0", "c1"))
        self.assertEqual(overlap_node.challenge, "q1")
        self.assertEqual(
            set(overlap_node.outcomes), {"q1-a0", "q1-a2", "q1-a3"}
        )

        from verification_strategy import execute

        self.assertEqual(execute(strategy, ["q0-a0"]).confirmed_identity, "c1")
        self.assertEqual(execute(strategy, ["q0-a2"]).confirmed_identity, "c2")
        self.assertEqual(
            execute(strategy, ["q0-a1", "q1-a0"]).confirmed_identity, "c1"
        )
        self.assertEqual(
            execute(strategy, ["q0-a1", "q1-a2"]).confirmed_identity, "c0"
        )
        self.assertEqual(
            execute(strategy, ["q0-a1", "q1-a3"]).confirmed_identity, "c0"
        )

        for transcript in strategy.iter_transcripts():
            self.assertIn(transcript.confirmation, {"c0", "c1", "c2"})

    def test_integer_answers_and_float_costs(self):
        candidates = {
            1: {"q": {10}},
            2: {"q": {20}},
        }
        problem = VerificationProblem(
            candidates=candidates,
            challenges={"q": 1.5},
            max_rounds=1,
            unavailable_limit=0,
        )
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        self.assertEqual(result.worst_case_cost, 1.5)
        validate_strategy(problem, result).assert_ok()


class TestInputValidation(unittest.TestCase):
    def test_empty_candidates_rejected(self):
        with self.assertRaises(ProblemValidationError):
            solve(VerificationProblem({}, {"q": 1}, max_rounds=1))

    def test_empty_challenges_rejected(self):
        with self.assertRaises(ProblemValidationError):
            solve(
                VerificationProblem(
                    candidates={"a": {"q": {"x"}}}, challenges={}, max_rounds=1
                )
            )

    def test_negative_rounds_rejected(self):
        with self.assertRaises(ProblemValidationError):
            solve(
                VerificationProblem(
                    candidates={"a": {"q": {"x"}}},
                    challenges={"q": 1},
                    max_rounds=-1,
                )
            )

    def test_bad_cost_rejected(self):
        for bad in (-1, -0.5, "cheap", float("inf"), float("nan")):
            with self.subTest(bad=bad):
                with self.assertRaises(ProblemValidationError):
                    solve(
                        VerificationProblem(
                            candidates={"a": {"q": {"x"}}},
                            challenges={"q": bad},
                            max_rounds=1,
                        )
                    )

    def test_missing_answer_set_for_challenge_rejected(self):
        with self.assertRaises(ProblemValidationError):
            solve(
                VerificationProblem(
                    candidates={"a": {"q1": {"x"}}},
                    challenges={"q1": 1, "q2": 2},
                    max_rounds=2,
                )
            )

    def test_empty_answer_set_rejected(self):
        with self.assertRaises(ProblemValidationError):
            solve(
                VerificationProblem(
                    candidates={"a": {"q": set()}},
                    challenges={"q": 1},
                    max_rounds=1,
                )
            )

    def test_unhashable_answer_rejected(self):
        with self.assertRaises(ProblemValidationError):
            solve(
                VerificationProblem(
                    candidates={"a": {"q": [["nested", "list"]]}},
                    challenges={"q": 1},
                    max_rounds=1,
                )
            )

    def test_challenge_id_mismatch_rejected(self):
        with self.assertRaises(ProblemValidationError):
            solve(
                VerificationProblem(
                    candidates={"a": {"q": {"x"}}},
                    challenges={"q": Challenge(id="other", cost=1)},
                    max_rounds=1,
                )
            )

    def test_build_strategy_raises_with_witness(self):
        problem = VerificationProblem(
            candidates={"a": {"q": {"A"}}, "b": {"q": {"B"}}},
            challenges={"q": 1},
            max_rounds=1,
            unavailable_limit=1,
        )
        with self.assertRaises(InfeasibleVerification) as ctx:
            build_strategy(problem)
        self.assertIsInstance(ctx.exception.witness, BranchWitness)
        self.assertIn("No feasible", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
