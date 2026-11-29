"""End-to-end scenario: one maintenance round with mixed traffic.

Exercises the whole pipeline on a single synthetic call extract that contains
in-order confirmations, an out-of-order confirmation held inside the water
line, a shared correlation id used by both endpoints at once, a segment
switch, and a confirmation that must be throttled.
"""

import random
import unittest

from throttle_compliance import Party, check_compliance
from tests.helpers import ack, config, req, rule


def _scenario_events():
    events = [
        # Segment 1 ("warmup", 0..20s): quota 4 per 10s on the caller.
        req("req-1", Party.CALLEE, 1, "corr-A", 1),
        ack("ack-1", Party.CALLER, 1.5, "corr-A", 2),

        # Shared correlation id: both sides send a request, both confirm.
        req("req-caller", Party.CALLER, 3, "corr-S", 3),
        req("req-callee", Party.CALLEE, 3.2, "corr-S", 4),
        ack("ack-callee", Party.CALLEE, 3.4, "corr-S", 5),  # -> req-caller
        ack("ack-caller", Party.CALLER, 3.6, "corr-S", 6),  # -> req-callee

        # Out-of-order: a *caller* confirmation seen before its callee request.
        ack("ack-held", Party.CALLER, 5, "corr-B", 7),
        req("req-2", Party.CALLEE, 6, "corr-B", 8),
        req("req-3", Party.CALLEE, 7, "corr-C", 9),
        ack("ack-2", Party.CALLER, 8, "corr-C", 10),

        # Segment 2 ("steady", 20s+): fresh quota of 2 per 10s on the caller.
        req("req-4", Party.CALLEE, 21, "corr-D", 11),
        ack("ack-3", Party.CALLER, 22, "corr-D", 12),
        req("req-5", Party.CALLEE, 23, "corr-E", 13),
        ack("ack-4", Party.CALLER, 24, "corr-E", 14),
        req("req-6", Party.CALLEE, 25, "corr-F", 15),
        ack("ack-5", Party.CALLER, 26, "corr-F", 16),  # third -> throttled
    ]
    return events


SCENARIO_CONFIG = {
    Party.CALLER: [
        rule("warmup", 10, 4, 0, 20),
        rule("steady", 10, 2, 20, None),
    ],
    Party.CALLEE: [rule("callee-cap", 10, 10, 0)],
}


class EndToEndScenarioTests(unittest.TestCase):
    def setUp(self):
        self.report = check_compliance(
            _scenario_events(), config(SCENARIO_CONFIG, late_cap_s=5)
        )

    def test_shared_correlation_ids_pair_with_the_peer_request(self):
        self.assertEqual(self.report.find("ack-callee").paired_event_id, "req-caller")
        self.assertEqual(self.report.find("ack-caller").paired_event_id, "req-callee")
        self.assertEqual(self.report.find("req-caller").paired_event_id, "ack-callee")
        self.assertEqual(self.report.find("req-callee").paired_event_id, "ack-caller")

    def test_out_of_order_confirmation_is_held_then_released(self):
        step = self.report.find("ack-held")
        self.assertTrue(step.held)
        self.assertEqual(step.state.value, "released")
        self.assertEqual(step.paired_event_id, "req-2")

    def test_segment_switch_resets_quota(self):
        self.assertEqual(self.report.find("ack-1").quota_window.rule_id, "warmup")
        self.assertEqual(self.report.find("ack-3").quota_window.rule_id, "steady")
        self.assertEqual(self.report.find("ack-3").window_event_ids, ())

    def test_third_confirmation_in_steady_segment_is_throttled(self):
        step = self.report.find("ack-5")
        self.assertEqual(step.state.value, "throttled")
        self.assertEqual(step.quota_window.rule_id, "steady")
        self.assertEqual(step.window_event_ids, ("ack-3", "ack-4"))
        self.assertEqual(len(self.report.exhaustions), 1)
        self.assertEqual(self.report.exhaustions[0].trigger_event_id, "ack-5")
        self.assertEqual(self.report.exhaustions[0].event_ids, ("ack-3", "ack-4"))

    def test_every_released_confirmation_names_the_other_side(self):
        for step in self.report.steps:
            if step.state.value in {"released", "throttled"}:
                paired = self.report.find(step.paired_event_id)
                self.assertIsNot(paired.party, step.party)

    def test_shared_correlation_id_keeps_per_side_windows(self):
        # The caller release ack-caller is charged to the caller's rule; the
        # callee's own confirmation uses the callee's rule.
        self.assertEqual(self.report.find("ack-caller").quota_window.rule_id, "warmup")
        self.assertEqual(self.report.find("ack-callee").quota_window.rule_id, "callee-cap")

    def test_violations_are_exactly_the_one_throttled_confirmation(self):
        self.assertEqual(
            [(f.code, f.event_id) for f in self.report.errors],
            [("quota_exceeded", "ack-5")],
        )

    def test_shuffled_scenario_is_order_independent(self):
        baseline = self.report
        events = _scenario_events()
        cfg = config(SCENARIO_CONFIG, late_cap_s=5)
        for seed in range(8):
            shuffled = list(events)
            random.Random(seed).shuffle(shuffled)
            report = check_compliance(shuffled, cfg)
            self.assertEqual(report.order, baseline.order)
            self.assertEqual(report.final_states, baseline.final_states)
            self.assertEqual(report.exhaustions, baseline.exhaustions)
            self.assertEqual(report.errors, baseline.errors)


if __name__ == "__main__":
    unittest.main()
