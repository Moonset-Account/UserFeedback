"""Input validation and rejection of malformed streams / configs."""

import unittest

from throttle_compliance import (
    ComplianceConfig,
    Event,
    EventKind,
    Party,
    ThrottleRule,
    check_compliance,
)
from tests.helpers import ack, config, req


class EventValidationTests(unittest.TestCase):
    def test_rejects_non_event(self):
        with self.assertRaises(TypeError):
            check_compliance([{"event_id": "x"}], config())

    def test_rejects_duplicate_event_ids(self):
        events = [
            req("dup", Party.CALLEE, 1, "c", 1),
            ack("dup", Party.CALLER, 2, "c", 2),
        ]
        with self.assertRaises(ValueError):
            check_compliance(events, config())

    def test_rejects_text_input(self):
        with self.assertRaises(TypeError):
            check_compliance("not events", config())

    def test_rejects_bool_timestamp(self):
        with self.assertRaises(TypeError):
            Event("e", EventKind.ACK, Party.CALLER, True, "c", 1)

    def test_rejects_blank_ids(self):
        with self.assertRaises(ValueError):
            Event("", EventKind.ACK, Party.CALLER, 1, "c", 1)
        with self.assertRaises(ValueError):
            Event("e", EventKind.ACK, Party.CALLER, 1, "", 1)


class RuleValidationTests(unittest.TestCase):
    def test_positive_window_and_quota(self):
        with self.assertRaises(ValueError):
            ThrottleRule("r", 0, 1, 0)
        with self.assertRaises(ValueError):
            ThrottleRule("r", 10, 0, 0)

    def test_end_after_start(self):
        with self.assertRaises(ValueError):
            ThrottleRule("r", 10, 1, 5, 5)

    def test_overlapping_rules_rejected(self):
        with self.assertRaises(ValueError):
            ComplianceConfig(
                rules_by_party={
                    Party.CALLER: [
                        ThrottleRule("a", 10, 1, 0, 20),
                        ThrottleRule("b", 10, 1, 15, 30),
                    ]
                }
            )

    def test_open_ended_rule_cannot_be_followed(self):
        with self.assertRaises(ValueError):
            ComplianceConfig(
                rules_by_party={
                    Party.CALLER: [
                        ThrottleRule("a", 10, 1, 0, None),
                        ThrottleRule("b", 10, 1, 20, 30),
                    ]
                }
            )

    def test_duplicate_rule_id_rejected_across_parties(self):
        with self.assertRaises(ValueError):
            ComplianceConfig(
                rules_by_party={
                    Party.CALLER: [ThrottleRule("x", 10, 1, 0)],
                    Party.CALLEE: [ThrottleRule("x", 10, 1, 0)],
                }
            )

    def test_adjacent_rules_are_allowed(self):
        cfg = ComplianceConfig(
            rules_by_party={
                Party.CALLER: [
                    ThrottleRule("a", 10, 1, 0, 20),
                    ThrottleRule("b", 10, 1, 20, None),
                ]
            }
        )
        self.assertEqual([r.rule_id for r in cfg.rules_for(Party.CALLER)], ["a", "b"])

    def test_negative_cap_rejected(self):
        with self.assertRaises(ValueError):
            ComplianceConfig(late_cap_ns=-1)

    def test_rules_are_sorted_regardless_of_input_order(self):
        cfg = ComplianceConfig(
            rules_by_party={
                Party.CALLER: [
                    ThrottleRule("late", 10, 1, 100, None),
                    ThrottleRule("early", 10, 1, 0, 100),
                ]
            }
        )
        self.assertEqual(
            [r.rule_id for r in cfg.rules_for(Party.CALLER)], ["early", "late"]
        )


class EmptyStreamTests(unittest.TestCase):
    def test_empty_stream_is_compliant(self):
        report = check_compliance([], config())
        self.assertEqual(report.steps, ())
        self.assertTrue(report.is_compliant)

    def test_no_rules_means_nothing_throttled(self):
        report = check_compliance(
            [req("r", Party.CALLEE, 1, "c", 1), ack("a", Party.CALLER, 2, "c", 2)],
            config(),
        )
        self.assertEqual(report.find("a").state.value, "released")
        self.assertIsNone(report.find("a").quota_window)


if __name__ == "__main__":
    unittest.main()
