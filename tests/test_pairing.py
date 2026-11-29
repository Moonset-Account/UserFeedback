"""Pairing rules: opposite-end requests, late cap, mid-stream reordering."""

import unittest

from throttle_compliance import EventState, Party, check_compliance
from tests.helpers import ack, config, req, rule


class InOrderPairingTests(unittest.TestCase):
    def test_request_before_ack_pairs_and_releases(self):
        events = [
            req("r1", Party.CALLEE, 1, "c1", 1),
            ack("a1", Party.CALLER, 2, "c1", 2),
        ]
        report = check_compliance(events, config())
        self.assertEqual(report.find("r1").state, EventState.MATCHED)
        self.assertEqual(report.find("r1").paired_event_id, "a1")
        self.assertEqual(report.find("a1").state, EventState.RELEASED)
        self.assertEqual(report.find("a1").paired_event_id, "r1")
        self.assertTrue(report.is_compliant)

    def test_ack_without_any_request_is_blocked_with_violation(self):
        report = check_compliance(
            [ack("a1", Party.CALLER, 2, "c1", 1)], config()
        )
        self.assertEqual(report.find("a1").state, EventState.BLOCKED)
        codes = [f.code for f in report.errors]
        self.assertEqual(codes, ["confirm_release_blocked"])
        self.assertEqual(report.errors[0].party, Party.CALLER)

    def test_request_without_ack_is_orphan_and_not_a_violation(self):
        report = check_compliance([req("r1", Party.CALLEE, 1, "c1", 1)], config())
        self.assertEqual(report.find("r1").state, EventState.ORPHAN)
        self.assertEqual(report.orphan_request_ids, ("r1",))
        self.assertTrue(report.is_compliant)  # orphan is informational

    def test_late_in_order_ack_beyond_cap_is_blocked(self):
        events = [
            req("r1", Party.CALLEE, 1, "c1", 1),
            ack("a1", Party.CALLER, 12, "c1", 2),  # 11s > 10s cap
        ]
        report = check_compliance(events, config(late_cap_s=10))
        self.assertEqual(report.find("a1").state, EventState.BLOCKED)
        self.assertEqual(report.find("r1").state, EventState.ORPHAN)
        self.assertTrue(report.has_error("a1"))

    def test_ack_exactly_at_cap_pairs(self):
        events = [
            req("r1", Party.CALLEE, 1, "c1", 1),
            ack("a1", Party.CALLER, 11, "c1", 2),  # 10s == cap
        ]
        report = check_compliance(events, config(late_cap_s=10))
        self.assertEqual(report.find("a1").state, EventState.RELEASED)

    def test_one_request_serves_only_one_confirmation(self):
        events = [
            req("r1", Party.CALLEE, 1, "c1", 1),
            ack("a1", Party.CALLER, 2, "c1", 2),
            ack("a2", Party.CALLER, 3, "c1", 3),
        ]
        report = check_compliance(events, config())
        self.assertEqual(report.find("a1").state, EventState.RELEASED)
        self.assertEqual(report.find("a2").state, EventState.BLOCKED)

    def test_reissued_request_evicts_the_previous_open_one(self):
        # A retry for the same correlation id replaces the earlier request;
        # the confirmation must pair with the retry, and the original request
        # is left unconfirmed (orphan), never reused by a later confirmation.
        events = [
            req("r_old", Party.CALLEE, 1, "c1", 1),
            req("r_new", Party.CALLEE, 2, "c1", 2),
            ack("a1", Party.CALLER, 3, "c1", 3),
            ack("a2", Party.CALLER, 4, "c1", 4),
        ]
        report = check_compliance(events, config(late_cap_s=10))
        self.assertEqual(report.find("a1").paired_event_id, "r_new")
        self.assertEqual(report.find("r_new").state, EventState.MATCHED)
        self.assertEqual(report.find("r_old").state, EventState.ORPHAN)
        self.assertEqual(report.find("a2").state, EventState.BLOCKED)


class DuplicateCorrelationTests(unittest.TestCase):
    def test_opposite_side_requests_with_same_corr_never_cross_pair(self):
        # Caller asks callee (corr=X) and callee asks caller (corr=X).
        # Each side confirms its *peer's* request, not its own.
        events = [
            req("caller_req", Party.CALLER, 1, "X", 1),
            req("callee_req", Party.CALLEE, 2, "X", 2),
            ack("callee_ack", Party.CALLEE, 3, "X", 3),
            ack("caller_ack", Party.CALLER, 4, "X", 4),
        ]
        report = check_compliance(events, config())
        self.assertEqual(report.find("callee_ack").paired_event_id, "caller_req")
        self.assertEqual(report.find("caller_ack").paired_event_id, "callee_req")
        self.assertEqual(report.find("caller_req").paired_event_id, "callee_ack")
        self.assertEqual(report.find("callee_req").paired_event_id, "caller_ack")

    def test_same_side_ack_cannot_pair_with_own_request(self):
        # Only a caller request exists; a caller ack must not use it.
        events = [
            req("caller_req", Party.CALLER, 1, "X", 1),
            ack("caller_ack", Party.CALLER, 2, "X", 2),
        ]
        report = check_compliance(events, config())
        self.assertEqual(report.find("caller_ack").state, EventState.BLOCKED)
        self.assertEqual(report.find("caller_req").state, EventState.ORPHAN)

    def test_interleaved_shared_corr_throttles_each_side_independently(self):
        rules = {
            Party.CALLER: [rule("caller_rule", 60, 5, 0)],
            Party.CALLEE: [rule("callee_rule", 60, 5, 0)],
        }
        events = [
            req("cr0", Party.CALLEE, 1, "X", 1),
            req("ce0", Party.CALLER, 2, "X", 2),
            ack("ce_ack", Party.CALLEE, 3, "X", 3),   # callee -> caller's request
            ack("cr_ack", Party.CALLER, 4, "X", 4),   # caller -> callee's request
        ]
        report = check_compliance(events, config(rules, late_cap_s=10))
        self.assertEqual(report.find("ce_ack").state, EventState.RELEASED)
        self.assertEqual(report.find("cr_ack").state, EventState.RELEASED)
        self.assertEqual(report.find("ce_ack").quota_window.rule_id, "callee_rule")
        self.assertEqual(report.find("cr_ack").quota_window.rule_id, "caller_rule")


class ReorderWithinWaterLineTests(unittest.TestCase):
    def test_ack_before_request_within_cap_is_held_then_paired(self):
        events = [
            ack("a1", Party.CALLER, 2, "c1", 1),
            req("r1", Party.CALLEE, 4, "c1", 2),  # 2s later, cap 5s
        ]
        report = check_compliance(events, config(late_cap_s=5))
        step = report.find("a1")
        self.assertEqual(step.state, EventState.RELEASED)
        self.assertTrue(step.held)
        self.assertEqual(step.paired_event_id, "r1")
        self.assertEqual(report.find("r1").state, EventState.MATCHED)
        # held is reported as information, never a violation
        self.assertEqual([f.code for f in report.errors], [])
        self.assertIn(
            "reordered_confirmation_held",
            [f.code for f in report.findings_for("a1")],
        )

    def test_ack_before_request_exactly_at_cap_is_held_then_paired(self):
        events = [
            ack("a1", Party.CALLER, 2, "c1", 1),
            req("r1", Party.CALLEE, 7, "c1", 2),  # exactly 5s
        ]
        report = check_compliance(events, config(late_cap_s=5))
        self.assertEqual(report.find("a1").state, EventState.RELEASED)
        self.assertTrue(report.find("a1").held)

    def test_ack_before_request_beyond_cap_is_blocked(self):
        events = [
            ack("a1", Party.CALLER, 2, "c1", 1),
            req("r1", Party.CALLEE, 8, "c1", 2),  # 6s > 5s
        ]
        report = check_compliance(events, config(late_cap_s=5))
        self.assertEqual(report.find("a1").state, EventState.BLOCKED)
        self.assertEqual(report.find("r1").state, EventState.ORPHAN)
        self.assertTrue(report.has_error("a1"))

    def test_held_ack_survives_interleaved_unrelated_events(self):
        events = [
            ack("a1", Party.CALLER, 1, "c1", 1),
            req("r_other", Party.CALLEE, 2, "c2", 2),
            ack("a_other", Party.CALLER, 3, "c2", 3),
            req("r1", Party.CALLEE, 4, "c1", 4),
        ]
        report = check_compliance(events, config(late_cap_s=5))
        self.assertEqual(report.find("a1").state, EventState.RELEASED)
        self.assertEqual(report.find("a1").paired_event_id, "r1")
        self.assertEqual(report.find("a_other").paired_event_id, "r_other")

    def test_held_ack_never_pairs_across_party(self):
        # A callee ack is held; only a callee request arrives -> no pairing.
        events = [
            ack("a1", Party.CALLEE, 1, "c1", 1),
            req("r1", Party.CALLEE, 2, "c1", 2),
        ]
        report = check_compliance(events, config(late_cap_s=5))
        self.assertEqual(report.find("a1").state, EventState.BLOCKED)
        self.assertEqual(report.find("r1").state, EventState.ORPHAN)


class OrderIndependenceTests(unittest.TestCase):
    def test_shuffled_input_produces_identical_report(self):
        import random

        events = []
        for i in range(8):
            events.append(req(f"r{i}", Party.CALLEE, i, f"c{i}", i))
            events.append(ack(f"a{i}", Party.CALLER, i + 0.5, f"c{i}", 100 + i))
        from throttle_compliance import ThrottleRule

        cfg = config(
            {Party.CALLER: [ThrottleRule("w", 5 * 1_000_000_000, 3, 0)]},
            late_cap_s=3,
        )
        baseline = check_compliance(events, cfg)
        for seed in range(10):
            shuffled = list(events)
            random.Random(seed).shuffle(shuffled)
            report = check_compliance(shuffled, cfg)
            self.assertEqual(report.order, baseline.order)
            self.assertEqual(report.final_states, baseline.final_states)
            self.assertEqual(report.exhaustions, baseline.exhaustions)

    def test_seq_breaks_timestamp_ties(self):
        # Same timestamp, same correlation id: seq decides which comes first.
        events = [
            ack("a1", Party.CALLER, 5, "c1", 2),
            req("r1", Party.CALLEE, 5, "c1", 1),
        ]
        report = check_compliance(events, config(late_cap_s=0))
        # r1 (seq 1) is evaluated before a1 (seq 2) -> in-order pairing.
        self.assertEqual(report.order, ("r1", "a1"))
        self.assertEqual(report.find("a1").state, EventState.RELEASED)
        self.assertFalse(report.find("a1").held)


if __name__ == "__main__":
    unittest.main()
