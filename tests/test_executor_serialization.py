"""Session executor behaviour and JSON serialization round-trips."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from verification_strategy import (  # noqa: E402
    UNAVAILABLE,
    SessionAlreadyFinishedError,
    Strategy,
    UnknownReceiptError,
    VerificationSession,
    VerificationProblem,
    execute,
    solve,
    strategy_from_dict,
    strategy_from_json,
    strategy_to_dict,
    strategy_to_json,
    validate_strategy,
)


def _simple_strategy(**problem_kwargs):
    problem = VerificationProblem(
        candidates={
            "alice": {"q": {"A"}},
            "bob": {"q": {"B"}},
        },
        challenges={"q": 2},
        max_rounds=1,
        unavailable_limit=0,
        **problem_kwargs,
    )
    result = solve(problem)
    assert isinstance(result, Strategy)
    return problem, result


class TestSessionExecutor(unittest.TestCase):
    def test_interactive_step_by_step(self):
        problem, strategy = _simple_strategy()
        session = VerificationSession(strategy)
        self.assertFalse(session.finished)
        self.assertEqual(session.current_challenge(), "q")
        self.assertEqual(session.current_candidates(), ("alice", "bob"))
        self.assertEqual(set(session.allowed_receipts()), {"A", "B"})

        node = session.respond("A")
        self.assertTrue(session.finished)
        self.assertEqual(session.confirmed_identity, "alice")
        self.assertIs(node, strategy.root.outcomes["A"])
        self.assertEqual(len(session.history), 1)
        self.assertEqual(session.history[0].challenge, "q")
        self.assertEqual(session.history[0].receipt, "A")

        with self.assertRaises(SessionAlreadyFinishedError):
            session.respond("B")

    def test_unknown_receipt_raises_with_allowed_list(self):
        _problem, strategy = _simple_strategy()
        session = VerificationSession(strategy)
        with self.assertRaises(UnknownReceiptError):
            session.respond("nonsense")
        # The session is still at the root after a rejected receipt.
        self.assertEqual(session.current_challenge(), "q")
        self.assertEqual(session.history, [])

        with self.assertRaises(UnknownReceiptError):
            execute(strategy, ["nonsense"])

    def test_execute_incomplete_sequence(self):
        # Chain-like instance: q1 peels c3 via 'g2'; the 'g1' branch leaves
        # {c1,c2} and the strategy then asks q2, so one receipt ends at an
        # internal node rather than a confirmation leaf.
        problem = VerificationProblem(
            candidates={
                "c1": {"q1": {"g1"}, "q2": {"p1"}},
                "c2": {"q1": {"g1"}, "q2": {"p2"}},
                "c3": {"q1": {"g2"}, "q2": {"p1"}},
            },
            challenges={"q1": 1, "q2": 1},
            max_rounds=2,
            unavailable_limit=0,
        )
        strategy = solve(problem)
        self.assertIsInstance(strategy, Strategy)
        self.assertEqual(strategy.root.challenge, "q1")
        outcome = execute(strategy, ["g1"])  # reaches q2 node, no answer yet
        self.assertFalse(outcome.complete)
        self.assertIsNone(outcome.confirmed_identity)
        self.assertEqual(outcome.node.challenge, "q2")
        # Completing the sequence works.
        done = execute(strategy, ["g1", "p1"])
        self.assertTrue(done.ok)
        self.assertEqual(done.confirmed_identity, "c1")
        done_c2 = execute(strategy, ["g1", "p2"])
        self.assertEqual(done_c2.confirmed_identity, "c2")
        done_c3 = execute(strategy, ["g2"])
        self.assertEqual(done_c3.confirmed_identity, "c3")

    def test_run_with_responder(self):
        _problem, strategy = _simple_strategy()
        session = VerificationSession(strategy)

        def responder(challenge_id, history):
            self.assertEqual(challenge_id, "q")
            self.assertEqual(history, ())
            return "B"

        outcome = session.run_with(responder)
        self.assertTrue(outcome.complete)
        self.assertEqual(outcome.confirmed_identity, "bob")

    def test_constructor_rejects_non_strategy(self):
        with self.assertRaises(TypeError):
            VerificationSession(object())


class TestSerialization(unittest.TestCase):
    def test_dict_and_json_roundtrip_preserve_plan(self):
        problem, strategy = _simple_strategy(name="roundtrip")
        data = strategy_to_dict(strategy)
        self.assertEqual(data["format"], "verification-strategy/1")
        self.assertEqual(data["worst_case_cost"], 2)
        self.assertEqual(data["root"]["challenge"], "q")
        self.assertEqual(
            [item["receipt"]["kind"] for item in data["root"]["outcomes"]],
            ["str", "str"],
        )

        restored = strategy_from_dict(data)
        self.assertEqual(restored.worst_case_cost, strategy.worst_case_cost)
        self.assertEqual(restored.root.challenge, strategy.root.challenge)
        validate_strategy(problem, restored).assert_ok()
        self.assertEqual(execute(restored, ["A"]).confirmed_identity, "alice")
        self.assertEqual(execute(restored, ["B"]).confirmed_identity, "bob")

        json_text = strategy_to_json(strategy)
        restored_json = strategy_from_json(json_text)
        self.assertEqual(
            strategy_to_json(restored_json),
            strategy_to_json(strategy),
        )

    def test_roundtrip_with_unavailable_receipt(self):
        problem = VerificationProblem(
            candidates={
                "alice": {"q1": {"A1"}, "q2": {"A2"}},
                "bob": {"q1": {"B1"}, "q2": {"B2"}},
            },
            challenges={"q1": 1, "q2": 2},
            max_rounds=2,
            unavailable_limit=1,
        )
        strategy = solve(problem)
        self.assertIsInstance(strategy, Strategy)
        restored = strategy_from_json(strategy_to_json(strategy))
        validate_strategy(problem, restored).assert_ok()
        outcome = execute(restored, [UNAVAILABLE, "A2"])
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.confirmed_identity, "alice")

    def test_from_dict_rejects_unknown_format(self):
        with self.assertRaises(ValueError):
            strategy_from_dict({"format": "something-else"})

    def test_describe_is_human_readable(self):
        _problem, strategy = _simple_strategy()
        text = strategy.describe()
        self.assertIn("ASK 'q'", text)
        self.assertIn("CONFIRM 'alice'", text)
        self.assertIn("worst_case_cost=2", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
