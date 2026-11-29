"""Semantics: nondeterminism, dead ends, internal interleaving, path identity."""

from __future__ import annotations

import unittest

from release_gate import (
    HIDDEN,
    Classification,
    StateMachine,
    internal_closure,
    simulate,
)

from _machines import interleaving_machine, nondeterministic_machine


class NondeterminismTest(unittest.TestCase):
    def setUp(self) -> None:
        self.machine = nondeterministic_machine()
        self.classification = Classification("only", {"s0"})

    def test_query_with_several_successors_expands_all(self) -> None:
        record = simulate(self.machine, self.classification, ("q1", "q2"))
        self.assertEqual(
            record.steps[1].visible_values, frozenset({"A", "B"})
        )
        self.assertEqual(
            record.steps[1].possible_states, frozenset({"tA", "tB"})
        )
        self.assertEqual(
            record.feasible_full_returns,
            frozenset({(HIDDEN, "A"), (HIDDEN, "B")}),
        )
        self.assertEqual(record.possible_final_states, frozenset({"tA", "tB"}))

    def test_dead_end_path_dies_without_inventing_returns(self) -> None:
        record = simulate(
            self.machine, self.classification, ("q1", "q2", "q3")
        )
        # Terminal states have no q3 successor: no legal path survives.
        self.assertEqual(record.steps[2].visible_values, frozenset())
        self.assertEqual(record.steps[2].feasible_returns, frozenset())
        self.assertEqual(record.feasible_full_returns, frozenset())
        self.assertEqual(record.possible_final_states, frozenset())


class MergingPathsTest(unittest.TestCase):
    def test_same_state_with_different_histories_stays_distinct(self) -> None:
        # s0 --q1--> a (publishes "X") --q2--> m (publishes "Z")
        # s0 --q1--> b (hidden)            --q2--> m (publishes "Z")
        machine = StateMachine(
            states={"s0", "a", "b", "m"},
            initial_states={"s0"},
            query_labels={"q1", "q2"},
            internal_events=set(),
            transitions={
                ("s0", "q1"): ("a", "b"),
                ("a", "q2"): ("m",),
                ("b", "q2"): ("m",),
            },
            terminal_results={"a": "X", "m": "Z"},
        )
        record = simulate(machine, Classification("c", {"s0"}), ("q1", "q2"))
        # Both surviving runs sit on state m, yet carry different histories.
        self.assertEqual(record.possible_final_states, frozenset({"m"}))
        self.assertEqual(
            record.feasible_full_returns,
            frozenset({("X", "Z"), (HIDDEN, "Z")}),
        )


class InternalInterleavingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.machine = interleaving_machine()
        self.classification = Classification("only", {"s0"})

    def test_closure_covers_every_interleaving_and_terminates_on_cycle(self) -> None:
        closure = internal_closure(self.machine, frozenset({"s0"}))
        self.assertEqual(closure, frozenset({"s0", "s1", "s2"}))

    def test_internal_events_resolve_before_query_without_adding_returns(self) -> None:
        record = simulate(self.machine, self.classification, ("q",))
        self.assertEqual(
            record.steps[0].visible_values,
            frozenset(
                {"early-result", "middle-result", "late-result"}
            ),
        )
        self.assertEqual(
            record.feasible_full_returns,
            frozenset(
                {
                    ("early-result",),
                    ("middle-result",),
                    ("late-result",),
                }
            ),
        )
        for returned in record.feasible_full_returns:
            self.assertEqual(len(returned), 1)

    def test_internal_events_between_queries_are_expanded(self) -> None:
        machine = StateMachine(
            states={"s0", "s1", "t0", "t1"},
            initial_states={"s0"},
            query_labels={"q"},
            internal_events={"e"},
            transitions={
                ("s0", "e"): ("s1",),
                ("s0", "q"): ("t0",),
                ("s1", "q"): ("t1",),
            },
            terminal_results={"t0": "0", "t1": "1"},
        )
        record = simulate(machine, Classification("c", {"s0"}), ("q",))
        self.assertEqual(
            record.feasible_full_returns, frozenset({("0",), ("1",)})
        )


class HiddenSentinelTest(unittest.TestCase):
    def test_hidden_is_singleton_falsy_and_stable(self) -> None:
        self.assertIs(HIDDEN, type(HIDDEN)())
        self.assertFalse(HIDDEN)
        self.assertEqual(hash(HIDDEN), hash(HIDDEN))
        self.assertEqual(repr(HIDDEN), "HIDDEN")


if __name__ == "__main__":
    unittest.main()
