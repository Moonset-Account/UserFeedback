import unittest

from tests.helpers import LedgerTestCase, end, issue_spans, packet, pause

from recording_timeline import MarkerIssue, Role, SignedControlRecord, TimelineLedger


class PauseSemanticsTests(LedgerTestCase):
    def test_pause_only_explains_its_own_session(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S1", 1, 0, 10))
        ledger.add_packet(packet("S2", 1, 0, 10))
        ledger.add_control_record(pause("S1", "p1", 2, 6))
        s1 = ledger.report("S1")
        s2 = ledger.report("S2")
        self.assertEqual(issue_spans(s1, MarkerIssue.PAUSE), [(2, 6)])
        self.assertEqual(s2.pause_records, ())
        self.assertEqual(issue_spans(s2, MarkerIssue.COVERED), [(0, 10)])

    def test_pause_record_by_other_session_is_not_applied(self):
        # The ledger for S1 must reject a record carrying S2's session id
        # rather than silently applying it.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S1", 1, 0, 10))
        with self.assertRaises(ValueError):
            ledger.session("S1").add_control_record(pause("S2", "p2", 2, 6))
        self.assertEqual(issue_spans(ledger.report("S1"), MarkerIssue.PAUSE), [])

    def test_audio_inside_pause_is_a_leak(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 4))
        ledger.add_packet(packet("S", 2, 4, 4))  # arrives inside pause
        ledger.add_packet(packet("S", 3, 8, 4))
        ledger.add_control_record(pause("S", "p1", 4, 8))
        ledger.add_control_record(end("S", "e1", 12))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [(4, 8)])
        leaks = report.pause_leaks
        self.assertEqual(len(leaks), 1)
        leak = leaks[0]
        self.assertEqual(leak.packet_id, packet("S", 2, 4, 4).packet_id)
        self.assertEqual(leak.overlap_span, (4, 8))
        self.assertEqual(leak.pause_span, (4, 8))
        self.assertEqual(leak.record_ids, ("p1",))

    def test_partial_overlap_leak_records_exact_intersection(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 2, 10, 10))
        ledger.add_control_record(pause("S", "p1", 8, 15))
        ledger.add_control_record(end("S", "e1", 20))
        report = ledger.report("S")
        overlaps = {leak.packet_id: leak.overlap_span for leak in report.pause_leaks}
        self.assertEqual(overlaps[packet("S", 1, 0, 10).packet_id], (8, 10))
        self.assertEqual(overlaps[packet("S", 2, 10, 10).packet_id], (10, 15))

    def test_pause_spanning_session_end_is_clipped(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_control_record(pause("S", "p1", 6, 30))
        ledger.add_control_record(end("S", "e1", 12))
        report = ledger.report("S")
        self.assertEqual(report.domain, (0, 12))
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [(6, 12)])

    def test_unauthenticated_pause_is_rejected_and_ignored(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_control_record(pause("S", "p1", 3, 7, authenticated=False))
        report = ledger.report("S")
        self.assertEqual(report.pause_records, ())
        self.assertEqual(len(report.rejected_records), 1)
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 10)])

    def test_overlapping_pauses_merge_but_keep_both_records(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_control_record(pause("S", "p1", 2, 5))
        ledger.add_control_record(pause("S", "p2", 4, 8))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [(2, 8)])
        pause_seg = report.segments_of(MarkerIssue.PAUSE)[0]
        self.assertEqual(pause_seg.record_ids, ("p1", "p2"))

    def test_pause_exactly_abutting_packet(self):
        # [6,10) pause and packet [0,6) share only the boundary sample 6;
        # half-open semantics must not mark a sample twice.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 6))
        ledger.add_packet(packet("S", 2, 10, 10))
        ledger.add_control_record(pause("S", "p1", 6, 10))
        ledger.add_control_record(end("S", "e1", 20))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 6), (10, 20)])
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [(6, 10)])
        self.assertEqual(report.pause_leaks, ())

    def test_zero_length_pause_has_no_effect(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_control_record(pause("S", "p1", 5, 5))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [])
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 10)])


class EndSemanticsTests(LedgerTestCase):
    def test_end_position_must_not_extend_domain(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_control_record(end("S", "e1", 5))
        report = ledger.report("S")
        self.assertEqual(report.domain, (0, 5))
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 5)])
        self.assertTrue(any(p.beyond_end for p in report.packets))

    def test_disagreeing_ends_are_preserved_and_most_conservative_wins(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 20))
        ledger.add_control_record(end("S", "e1", 20))
        ledger.add_control_record(end("S", "e2", 12))
        report = ledger.report("S")
        self.assertEqual(report.domain, (0, 12))
        conflicts = [c for c in report.control_conflicts if c.kind == "end_position_conflict"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(report.end_record_ids, ("e1", "e2"))

    def test_unauthenticated_end_is_ignored(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_control_record(end("S", "e1", 5, authenticated=False))
        report = ledger.report("S")
        self.assertEqual(report.domain, (0, 10))
        self.assertFalse(report.end_signed)
        self.assertEqual(len(report.rejected_records), 1)


if __name__ == "__main__":
    unittest.main()
