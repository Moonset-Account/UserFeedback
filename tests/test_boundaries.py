"""Boundaries (20 states / 12 queries) and input validation."""

from __future__ import annotations

import dataclasses
import unittest

from release_gate import (
    HIDDEN,
    MAX_QUERIES,
    MAX_STATES,
    Classification,
    GateSimError,
    GateValidationError,
    StateMachine,
    simulate,
)

from _machines import chain_machine


class BoundaryTest(unittest.TestCase):
    def test_twenty_states_and_twelve_queries_are_accepted(self) -> None:
        machine = chain_machine(MAX_STATES)
        self.assertEqual(len(machine.states), MAX_STATES)
        sequence = ("q",) * MAX_QUERIES
        record = simulate(machine, Classification("c", {"s0"}), sequence)
        self.assertEqual(len(record.steps), MAX_QUERIES)
        hidden_tuple = (HIDDEN,) * MAX_QUERIES
        self.assertEqual(record.feasible_full_returns, frozenset({hidden_tuple}))

    def test_twenty_one_states_are_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            chain_machine(MAX_STATES + 1)

    def test_thirteenth_query_is_rejected(self) -> None:
        machine = chain_machine(MAX_STATES)
        with self.assertRaises(GateValidationError):
            simulate(
                machine,
                Classification("c", {"s0"}),
                ("q",) * (MAX_QUERIES + 1),
            )

    def test_empty_query_sequence_returns_empty_history(self) -> None:
        machine = chain_machine(3)
        record = simulate(machine, Classification("c", {"s0"}), ())
        self.assertEqual(record.steps, ())
        self.assertEqual(record.feasible_full_returns, frozenset({()}))
        self.assertEqual(record.possible_final_states, frozenset({"s0"}))


class ValidationTest(unittest.TestCase):
    def _kwargs(self, **overrides) -> dict:
        kwargs = dict(
            states={"s0", "s1"},
            initial_states={"s0"},
            query_labels={"q"},
            internal_events={"e"},
            transitions={("s0", "q"): ("s1",)},
            terminal_results={"s1": "ok"},
        )
        kwargs.update(overrides)
        return kwargs

    def test_empty_states_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(**self._kwargs(states=set(), initial_states=set()))

    def test_unknown_initial_state_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(**self._kwargs(initial_states={"nope"}))

    def test_query_and_internal_label_overlap_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(**self._kwargs(query_labels={"x"}, internal_events={"x"}))

    def test_unknown_transition_target_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(
                **self._kwargs(transitions={("s0", "q"): ("ghost",)})
            )

    def test_empty_successor_tuple_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(**self._kwargs(transitions={("s0", "q"): ()}))

    def test_unknown_label_in_transition_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(
                **self._kwargs(transitions={("s0", "rogue"): ("s1",)})
            )

    def test_terminal_result_for_unknown_state_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(**self._kwargs(terminal_results={"ghost": "ok"}))

    def test_unhashable_terminal_result_rejected(self) -> None:
        with self.assertRaises(GateValidationError):
            StateMachine(**self._kwargs(terminal_results={"s1": ["not", "ok"]}))

    def test_unapproved_query_label_is_simulation_error(self) -> None:
        machine = StateMachine(**self._kwargs())
        with self.assertRaises(GateSimError):
            simulate(machine, Classification("c", {"s0"}), ("other",))

    def test_classification_rejects_empty_and_unknown_belief(self) -> None:
        # s1 is a declared state but deliberately not an initial state.
        machine = StateMachine(**self._kwargs(initial_states={"s0"}))
        with self.assertRaises(GateValidationError):
            Classification("", {"s0"})
        with self.assertRaises(GateValidationError):
            Classification("c", set())
        # Unknown / non-initial states are rejected when the belief is
        # checked against the concrete machine (simulate does this too).
        with self.assertRaises(GateValidationError):
            Classification("c", {"ghost"}).validate_against(machine)
        with self.assertRaises(GateValidationError):
            Classification("c", {"s1"}).validate_against(machine)

    def test_machine_and_records_are_immutable(self) -> None:
        machine = StateMachine(**self._kwargs())
        with self.assertRaises(dataclasses.FrozenInstanceError):
            machine.states = frozenset({"x"})  # type: ignore[misc]
        record = simulate(machine, Classification("c", {"s0"}), ("q",))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            record.classification = "other"  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
