"""Temporary-unavailable receipt semantics and interleaved transcripts."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from verification_strategy import (  # noqa: E402
    UNAVAILABLE,
    UNAVAILABLE_CODE,
    BranchWitness,
    Strategy,
    VerificationSession,
    VerificationProblem,
    execute,
    solve,
    validate_strategy,
)
from _helpers import replay_steps  # noqa: E402


def two_splitter_problem(budget=1, rounds=2):
    return VerificationProblem(
        candidates={
            "alice": {"q1": {"A1"}, "q2": {"A2"}},
            "bob": {"q1": {"B1"}, "q2": {"B2"}},
        },
        challenges={"q1": 1, "q2": 2},
        max_rounds=rounds,
        unavailable_limit=budget,
    )


def walk_receipts(node, predicate):
    found = []
    if node.is_confirmation:
        return found
    for receipt, child in node.outcomes.items():
        if predicate(receipt, node):
            found.append((node, receipt, child))
        found.extend(walk_receipts(child, predicate))
    return found


class TestUnavailableReceipt(unittest.TestCase):
    def test_unavailable_branch_excludes_nobody_and_consumes_budget(self):
        problem = two_splitter_problem(budget=1, rounds=2)
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        report = validate_strategy(problem, result)
        report.assert_ok()

        # Cost tie (q1+q2 either order = 3) is broken by input order: q1 first.
        self.assertEqual(result.root.challenge, "q1")
        self.assertIn(UNAVAILABLE, result.root.outcomes)

        outage_node = result.root.outcomes[UNAVAILABLE]
        # The receipt must not narrow the candidate set.
        self.assertEqual(outage_node.candidates, result.root.candidates)
        self.assertEqual(outage_node.candidates, ("alice", "bob"))
        # The consumed challenge is gone and the session continues with q2.
        self.assertEqual(outage_node.challenge, "q2")
        # The single outage budget is exhausted: no second UNAVAILABLE branch.
        self.assertNotIn(UNAVAILABLE, outage_node.outcomes)
        self.assertEqual(set(outage_node.outcomes), {"A2", "B2"})

        self.assertEqual(result.worst_case_cost, 3)
        self.assertEqual(result.worst_case_rounds, 2)
        self.assertEqual(report.max_cost, 3)

        # Execute the outage-then-answer branch with the sentinel.
        out_a = execute(result, [UNAVAILABLE, "A2"])
        self.assertTrue(out_a.ok)
        self.assertEqual(out_a.confirmed_identity, "alice")
        # The reserved string code is accepted as an alias.
        out_b = execute(result, [UNAVAILABLE_CODE, "B2"])
        self.assertEqual(out_b.confirmed_identity, "bob")

        # Normal first-answer branches remain one-round confirmations.
        self.assertEqual(execute(result, ["A1"]).confirmed_identity, "alice")
        self.assertEqual(execute(result, ["B1"]).confirmed_identity, "bob")

        # Every enumerated transcript is consistent with raw answer data.
        for transcript in result.iter_transcripts():
            remaining, rounds_used, outages = replay_steps(
                problem.candidates, transcript.steps
            )
            self.assertEqual(remaining, {transcript.confirmation})
            self.assertEqual(rounds_used, transcript.rounds)
            self.assertLessEqual(outages, 1)
            self.assertEqual(result.path_cost(transcript.steps), transcript.cost)

    def test_disabling_unavailable_removes_all_outage_branches(self):
        problem = two_splitter_problem(budget=0, rounds=2)
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        validate_strategy(problem, result).assert_ok()

        outage_edges = walk_receipts(result.root, lambda receipt, node: receipt is UNAVAILABLE)
        self.assertEqual(outage_edges, [])
        # q1 alone fully distinguishes; q2 is not needed.
        self.assertEqual(result.root.challenge, "q1")
        self.assertEqual(result.worst_case_cost, 1)

    def test_pessimistic_unlimited_outage_is_infeasible_for_ambiguous_root(self):
        # With outage allowed after every issue (budget == number of
        # challenges), an all-UNAVAILABLE transcript can burn every
        # challenge and end ambiguous; the solver must report a witness.
        problem = two_splitter_problem(budget=None, rounds=3)
        result = solve(problem)
        self.assertIsInstance(result, BranchWitness)
        # The review branch is a chain of outage receipts over distinct
        # challenges and ends with both candidates.
        self.assertTrue(all(step.unavailable for step in result.steps))
        self.assertEqual(len({step.challenge for step in result.steps}), len(result.steps))
        self.assertEqual(set(result.candidates), {"alice", "bob"})
        remaining, _rounds, outages = replay_steps(problem.candidates, result.steps)
        self.assertEqual(remaining, set(result.candidates))
        self.assertEqual(outages, len(result.steps))

    def test_mid_path_interleaving_normal_outage_normal(self):
        # Verified deterministic construction:
        #   q0 (cost 1, partial): g1 -> {c1,c2}, g2 -> {c3}
        #   q1 (cost 100):        unique answers for everyone
        #   q2 (cost 2):          p1 -> {c1,c3}, p2 -> {c2}
        # R=3, one outage.  The optimal tree (worst cost 103) contains the
        # interleaved path  q0=g1 -> q1=UNAVAILABLE -> q2=p1/p2.
        candidates = {
            "c1": {"q0": {"g1"}, "q1": {"x1"}, "q2": {"p1"}},
            "c2": {"q0": {"g1"}, "q1": {"x2"}, "q2": {"p2"}},
            "c3": {"q0": {"g2"}, "q1": {"x3"}, "q2": {"p1"}},
        }
        problem = VerificationProblem(
            candidates=candidates,
            challenges={"q0": 1, "q1": 100, "q2": 2},
            max_rounds=3,
            unavailable_limit=1,
        )
        result = solve(problem)
        self.assertIsInstance(result, Strategy)
        validate_strategy(problem, result).assert_ok()
        self.assertEqual(result.worst_case_cost, 103)
        self.assertEqual(result.worst_case_rounds, 3)

        patterns = set()
        nun_transcripts = []
        for transcript in result.iter_transcripts():
            kind = "".join("U" if step.unavailable else "N" for step in transcript.steps)
            patterns.add(kind)
            if kind == "NUN":
                nun_transcripts.append(transcript)
            remaining, _r, _u = replay_steps(candidates, transcript.steps)
            self.assertEqual(remaining, {transcript.confirmation})
        self.assertIn("NUN", patterns)
        self.assertEqual(len(nun_transcripts), 2)  # q2 p1 -> c1, p2 -> c2

        # Drive the N-U-N path interactively step by step.
        session = VerificationSession(result)
        self.assertFalse(session.finished)
        self.assertEqual(session.current_challenge(), "q0")
        session.respond("g1")
        self.assertEqual(session.current_candidates(), ("c1", "c2"))
        self.assertEqual(session.current_challenge(), "q1")
        session.respond(UNAVAILABLE)
        # Outage receipt leaves the same pair and moves to q2.
        self.assertEqual(session.current_candidates(), ("c1", "c2"))
        self.assertEqual(session.current_challenge(), "q2")
        session.respond("p1")
        self.assertTrue(session.finished)
        self.assertEqual(session.confirmed_identity, "c1")
        self.assertEqual(
            [step.challenge for step in session.history], ["q0", "q1", "q2"]
        )
        self.assertEqual(session.history[1].receipt, UNAVAILABLE)

        # The other N-U-N branch confirms c2.
        session2 = VerificationSession(result)
        session2.respond("g1")
        session2.respond(UNAVAILABLE)
        session2.respond("p2")
        self.assertEqual(session2.confirmed_identity, "c2")

    def test_outage_mid_session_with_caller_provider_simulation(self):
        # End-to-end synthetic caller simulation: for each candidate the
        # provider answers from its finite answer set, but the first issued
        # challenge returns UNAVAILABLE once; the strategy must recover.
        candidates = {
            "alice": {"q_device": {"dev-alice"}, "q_pin": {"pin-alice"}},
            "bob": {"q_device": {"dev-bob"}, "q_pin": {"pin-bob"}},
            "carol": {"q_device": {"dev-carol"}, "q_pin": {"pin-carol"}},
        }
        problem = VerificationProblem(
            candidates=candidates,
            challenges={"q_device": 1, "q_pin": 2},
            max_rounds=2,
            unavailable_limit=1,
        )
        strategy = solve(problem)
        self.assertIsInstance(strategy, Strategy)
        validate_strategy(problem, strategy).assert_ok()

        for cid in candidates:
            session = VerificationSession(strategy)

            def responder(challenge_id, history, cid=cid):
                if not history:  # scripted temporary outage on first issue
                    return UNAVAILABLE
                answers = candidates[cid][challenge_id]
                return next(iter(answers))

            outcome = session.run_with(responder)
            self.assertTrue(outcome.complete)
            self.assertEqual(outcome.confirmed_identity, cid)
            self.assertTrue(any(step.unavailable for step in outcome.history))


if __name__ == "__main__":
    unittest.main(verbosity=2)
