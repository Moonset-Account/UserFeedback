"""Acceptance scenario: two classifications, one shared approved sequence."""

from __future__ import annotations

import json
import unittest

from release_gate import HIDDEN, Classification, compare_classifications, simulate

from _machines import (
    headline_classifications,
    headline_machine,
    three_query_machine,
    converging_machine,
)


class HeadlineScenarioTest(unittest.TestCase):
    def setUp(self) -> None:
        self.machine = headline_machine()
        self.restricted, self.wider = headline_classifications()
        self.sequence = ("q1", "q2")

    def test_first_query_identical_second_query_diverges(self) -> None:
        report = compare_classifications(
            self.machine, self.restricted, self.wider, self.sequence
        )

        # Step 1: both branches are non-terminal, so only HIDDEN is visible.
        left_step1 = report.left_record.steps[0]
        right_step1 = report.right_record.steps[0]
        self.assertEqual(left_step1.visible_values, frozenset({HIDDEN}))
        self.assertEqual(
            left_step1.visible_values, right_step1.visible_values
        )

        # Earliest inconsistency is exactly the second consecutive query.
        self.assertFalse(report.consistent)
        self.assertEqual(report.first_divergent_step, 2)
        self.assertEqual(report.query, "q2")
        self.assertEqual(report.left_visible_values, frozenset({"A-ok"}))
        self.assertEqual(
            report.right_visible_values, frozenset({"A-ok", "B-ok"})
        )

    def test_each_full_return_sits_on_one_legal_path(self) -> None:
        report = compare_classifications(
            self.machine, self.restricted, self.wider, self.sequence
        )
        self.assertEqual(
            report.left_record.feasible_full_returns,
            frozenset({(HIDDEN, "A-ok")}),
        )
        self.assertEqual(
            report.right_record.feasible_full_returns,
            frozenset({(HIDDEN, "A-ok"), (HIDDEN, "B-ok")}),
        )
        self.assertFalse(report.full_return_sets_identical)

        # Per-step feasible strings are path-carried, not just value sets.
        self.assertEqual(
            report.right_record.steps[1].feasible_returns,
            frozenset({(HIDDEN, "A-ok"), (HIDDEN, "B-ok")}),
        )

    def test_report_serialisation_and_text(self) -> None:
        report = compare_classifications(
            self.machine, self.restricted, self.wider, self.sequence
        )
        payload = report.to_dict()
        # Must be JSON-serialisable with HIDDEN rendered as null.
        encoded = json.dumps(payload, ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["first_divergent_step"], 2)
        self.assertEqual(
            sorted(decoded["right_visible_values"]), ["A-ok", "B-ok"]
        )
        self.assertIn(None, decoded["left_full_returns"][0])

        text = report.format_text()
        self.assertIn("第 2 次查询", text)
        self.assertIn("最早不一致", text)
        self.assertIn("A-ok", text)


class LaterDivergenceTest(unittest.TestCase):
    def test_difference_only_after_second_query_three_query_version(self) -> None:
        machine = three_query_machine()
        restricted = Classification("restricted", {"s0"})
        wider = Classification("wider", {"s0", "s1"})

        report = compare_classifications(
            machine, restricted, wider, ("q1", "q2", "q3")
        )
        # Steps 1 and 2 publish HIDDEN on both sides.
        for step_index in (0, 1):
            self.assertEqual(
                report.left_record.steps[step_index].visible_values,
                report.right_record.steps[step_index].visible_values,
            )
            self.assertEqual(
                report.left_record.steps[step_index].visible_values,
                frozenset({HIDDEN}),
            )
        self.assertEqual(report.first_divergent_step, 3)
        self.assertEqual(report.left_visible_values, frozenset({"A"}))
        self.assertEqual(report.right_visible_values, frozenset({"A", "B"}))


class ConsistentCaseTest(unittest.TestCase):
    def test_converging_beliefs_are_consistent(self) -> None:
        from release_gate import Classification

        machine = converging_machine()
        report = compare_classifications(
            machine,
            Classification("narrow", {"s0"}),
            Classification("broad", {"s0", "s1"}),
            ("q1", "q2"),
        )
        self.assertTrue(report.consistent)
        self.assertIsNone(report.first_divergent_step)
        self.assertTrue(report.full_return_sets_identical)
        self.assertEqual(
            report.left_record.feasible_full_returns,
            frozenset({(HIDDEN, "ok")}),
        )

    def test_simulation_exposes_progress_records_directly(self) -> None:
        machine = headline_machine()
        restricted, _ = headline_classifications()
        record = simulate(machine, restricted, ("q1", "q2"))
        self.assertEqual(record.classification, "restricted")
        self.assertEqual(record.query_sequence, ("q1", "q2"))
        self.assertEqual(record.possible_initial_states, frozenset({"s0"}))
        self.assertEqual(record.possible_final_states, frozenset({"tA"}))
        self.assertEqual([s.step for s in record.steps], [1, 2])


if __name__ == "__main__":
    unittest.main()
