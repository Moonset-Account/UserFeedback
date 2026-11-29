"""Rolling per-endpoint quota: windows, segments, and delayed receipts."""

import unittest

from throttle_compliance import EventState, Party, check_compliance
from tests.helpers import S, ack, config, req, rule


def _request_ack_pairs(count, start=1, step=1, party=Party.CALLER):
    """Build ``count`` (request, ack) pairs at increasing event times."""
    events = []
    for i in range(count):
        t = start + i * step
        events.append(req(f"r{i}", Party.CALLEE, t, f"c{i}", i))
        events.append(ack(f"a{i}", party, t + 0.1, f"c{i}", 100 + i))
    return events


class BasicQuotaTests(unittest.TestCase):
    def test_within_quota_all_released(self):
        cfg = config({Party.CALLER: [rule("r", 10, 2, 0)]})
        report = check_compliance(_request_ack_pairs(2), cfg)
        self.assertEqual(report.releases(Party.CALLEE), ())
        self.assertEqual(report.releases(Party.CALLER), ("a0", "a1"))
        self.assertTrue(report.is_compliant)

    def test_third_release_in_same_window_is_throttled(self):
        cfg = config({Party.CALLER: [rule("r", 10, 2, 0)]})
        report = check_compliance(_request_ack_pairs(3), cfg)
        self.assertEqual(report.find("a2").state, EventState.THROTTLED)
        self.assertEqual(report.find("a2").quota_window.rule_id, "r")
        self.assertEqual(
            report.find("a2").window_event_ids, ("a0", "a1")
        )
        # the triggering event is reported but not counted
        self.assertEqual(len(report.exhaustions), 1)
        exhaustion = report.exhaustions[0]
        self.assertEqual(exhaustion.trigger_event_id, "a2")
        self.assertEqual(exhaustion.event_ids, ("a0", "a1"))
        self.assertEqual(exhaustion.count, 2)
        self.assertEqual(exhaustion.party, Party.CALLER)
        self.assertTrue(report.has_error("a2"))
        self.assertEqual([f.code for f in report.errors], ["quota_exceeded"])

    def test_window_slides_so_old_release_frees_a_slot(self):
        # One release per 10s; a release at t=1 and another at t=12 have a gap
        # of 11s, so the second is admitted.
        cfg = config({Party.CALLER: [rule("r", 10, 1, 0)]})
        events = [
            req("r0", Party.CALLEE, 1, "c0", 1),
            ack("a0", Party.CALLER, 1.2, "c0", 2),
            req("r1", Party.CALLEE, 12, "c1", 3),
            ack("a1", Party.CALLER, 12.2, "c1", 4),
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a0").state, EventState.RELEASED)
        self.assertEqual(report.find("a1").state, EventState.RELEASED)
        self.assertTrue(report.is_compliant)

    def test_release_exactly_window_apart_still_counts(self):
        # The lookback is closed: a release exactly window_ns earlier counts.
        cfg = config({Party.CALLER: [rule("r", 10, 1, 0)]})
        events = [
            req("r0", Party.CALLEE, 0, "c0", 1),
            ack("a0", Party.CALLER, 1, "c0", 2),
            req("r1", Party.CALLEE, 10, "c1", 3),
            ack("a1", Party.CALLER, 11, "c1", 4),
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a1").state, EventState.THROTTLED)

    def test_throttled_attempt_consumes_no_slot(self):
        # max 2: a0, a1 released, a2 throttled.  a3 is far enough that a0 and
        # a1 have aged out but a2 never counted, so two slots are free again.
        cfg = config({Party.CALLER: [rule("r", 10, 2, 0)]})
        events = _request_ack_pairs(3) + [
            req("r9", Party.CALLEE, 30, "c9", 900),
            ack("a9", Party.CALLER, 30.1, "c9", 901),
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a2").state, EventState.THROTTLED)
        self.assertEqual(report.find("a9").state, EventState.RELEASED)
        self.assertEqual(report.find("a9").window_event_ids, ())

    def test_parties_keep_separate_quotas(self):
        rules = {
            Party.CALLER: [rule("cr", 10, 1, 0)],
            Party.CALLEE: [rule("ce", 10, 1, 0)],
        }
        events = [
            req("q0", Party.CALLEE, 1, "a", 1),
            req("q1", Party.CALLER, 1.5, "b", 2),
            ack("caller_a0", Party.CALLER, 2, "a", 3),
            ack("callee_a0", Party.CALLEE, 2.5, "b", 4),
        ]
        report = check_compliance(events, config(rules))
        self.assertEqual(report.find("caller_a0").state, EventState.RELEASED)
        self.assertEqual(report.find("callee_a0").state, EventState.RELEASED)
        self.assertEqual(report.find("caller_a0").quota_window.rule_id, "cr")
        self.assertEqual(report.find("callee_a0").quota_window.rule_id, "ce")

    def test_one_sided_round_only_paces_configured_endpoint(self):
        cfg = config({Party.CALLER: [rule("r", 10, 1, 0)]})
        events = [
            req("q0", Party.CALLEE, 1, "a", 1),
            req("q1", Party.CALLEE, 2, "b", 2),
            ack("c0", Party.CALLER, 3, "a", 3),
            ack("c1", Party.CALLER, 4, "b", 4),
            ack("ce0", Party.CALLEE, 5, "c", 5),
        ]
        events.append(req("q2", Party.CALLER, 4.5, "c", 6))
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("c1").state, EventState.THROTTLED)
        # callee is unthrottled: its confirmation is admitted regardless.
        self.assertEqual(report.find("ce0").state, EventState.RELEASED)
        self.assertIsNone(report.find("ce0").quota_window)

    def test_event_outside_every_segment_is_unthrottled(self):
        cfg = config({Party.CALLER: [rule("r", 10, 1, 100, 200)]})
        events = [
            req("q0", Party.CALLEE, 10, "a", 1),
            ack("a0", Party.CALLER, 11, "a", 2),  # before first segment
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a0").state, EventState.RELEASED)
        self.assertIsNone(report.find("a0").quota_window)


class SegmentedRuleTests(unittest.TestCase):
    def test_new_segment_starts_with_clean_quota(self):
        cfg = config(
            {
                Party.CALLER: [
                    rule("old", 10, 1, 0, 20),
                    rule("new", 10, 2, 20, None),
                ]
            }
        )
        events = [
            req("q0", Party.CALLEE, 1, "a", 1),
            ack("a0", Party.CALLER, 2, "a", 2),   # old segment, 1st -> released
            req("q1", Party.CALLEE, 21, "b", 3),
            ack("a1", Party.CALLER, 22, "b", 4),  # new segment, 1st -> released
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a0").quota_window.rule_id, "old")
        self.assertEqual(report.find("a1").quota_window.rule_id, "new")
        self.assertEqual(report.find("a1").state, EventState.RELEASED)

    def test_delayed_ack_judged_by_its_event_time_segment(self):
        # A confirmation that arrives last (high seq) but carries an old event
        # time inside the retired "old" segment is charged to "old", never to
        # "new" -- even though the extractor received it after all new-segment
        # events.
        cfg = config(
            {
                Party.CALLER: [
                    rule("old", 10, 1, 0, 20),
                    rule("new", 10, 5, 20, None),
                ]
            }
        )
        events = [
            req("q_old", Party.CALLEE, 5, "old_c", 1),
            req("q_new", Party.CALLEE, 21, "new_c", 2),
            ack("a_new", Party.CALLER, 22, "new_c", 3),
            ack("a_old", Party.CALLER, 6, "old_c", 999),  # delayed receipt
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a_old").state, EventState.RELEASED)
        self.assertEqual(report.find("a_old").quota_window.rule_id, "old")
        self.assertEqual(report.find("a_new").quota_window.rule_id, "new")
        self.assertEqual(report.find("a_new").window_event_ids, ())

    def test_old_segment_window_not_recomputed_by_delayed_ack(self):
        # A late-received ack is slotted by its own event time, not arrival
        # order.  Its event time (15s) sits between a0 (11s) and a1 (21s), so
        # it legitimately takes a slot in that segment's rolling lookback.
        # Releases a1/a2 recorded after it in event time are re-scored only
        # against the same, unchanged segment - never skipped or reordered.
        cfg = config({Party.CALLER: [rule("old", 100, 2, 0, 200)]})
        events = [
            req("q0", Party.CALLEE, 10, "a", 1),
            ack("a0", Party.CALLER, 11, "a", 2),
            req("q1", Party.CALLEE, 20, "b", 3),
            ack("a1", Party.CALLER, 21, "b", 4),
            req("q2", Party.CALLEE, 30, "c", 5),
            ack("a2", Party.CALLER, 31, "c", 6),
            # delivered late (seq 998), but its event time (15s) is before a1:
            req("q3", Party.CALLEE, 12, "d", 7),
            ack("a3", Party.CALLER, 15, "d", 998),
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.order, ("q0", "a0", "q3", "a3", "q1", "a1", "q2", "a2"))
        self.assertEqual(report.find("a0").state, EventState.RELEASED)
        self.assertEqual(report.find("a0").window_event_ids, ())
        self.assertEqual(report.find("a3").state, EventState.RELEASED)
        self.assertEqual(report.find("a3").quota_window.rule_id, "old")
        self.assertEqual(report.find("a3").window_event_ids, ("a0",))
        # a1 and a2 see the full window (a0, a3) and are throttled; the late
        # receipt did not re-open their windows or drop a3 out of them.
        self.assertEqual(report.find("a1").state, EventState.THROTTLED)
        self.assertEqual(report.find("a2").state, EventState.THROTTLED)
        self.assertEqual(report.find("a1").window_event_ids, ("a0", "a3"))

    def test_segment_boundary_is_half_open(self):
        cfg = config(
            {
                Party.CALLER: [
                    rule("old", 10, 1, 0, 20),
                    rule("new", 10, 5, 20, None),
                ]
            }
        )
        events = [
            req("q0", Party.CALLEE, 19, "a", 1),
            ack("a0", Party.CALLER, 20, "a", 2),  # t=20 belongs to "new"
        ]
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a0").quota_window.rule_id, "new")


class WindowReportingTests(unittest.TestCase):
    def test_window_bounds_are_inclusive_and_clipped(self):
        cfg = config({Party.CALLER: [rule("r", 10, 1, 5)]})
        events = [
            req("q0", Party.CALLEE, 1, "a", 1),
            ack("a0", Party.CALLER, 6, "a", 2),
        ]
        report = check_compliance(events, cfg)
        window = report.find("a0").quota_window
        self.assertEqual(window.rule_id, "r")
        self.assertEqual(window.start_ns, 5 * S)  # clipped to effective_from
        self.assertEqual(window.end_ns, 6 * S)

    def test_repeated_exhaustion_reports_each_trigger(self):
        cfg = config({Party.CALLER: [rule("r", 100, 1, 0)]})
        report = check_compliance(_request_ack_pairs(3), cfg)
        self.assertEqual(len(report.exhaustions), 2)
        self.assertEqual(
            [ex.trigger_event_id for ex in report.exhaustions], ["a1", "a2"]
        )
        self.assertTrue(all(ex.event_ids == ("a0",) for ex in report.exhaustions))


if __name__ == "__main__":
    unittest.main()
