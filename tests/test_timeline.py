import unittest

from tests.helpers import (
    LedgerTestCase,
    end,
    issue_spans,
    packet,
    pause,
    sample_labels,
)

from recording_timeline import (
    MarkerIssue,
    Packet,
    Role,
    SignedControlRecord,
    TimelineLedger,
)


class NormalTimelineTests(LedgerTestCase):
    def test_contiguous_packets_are_fully_covered(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 2, 10, 10))
        report = ledger.report("S")
        # Without an end record the domain is derived from packets.
        self.assertEqual(report.domain, (0, 20))
        self.assertSegmentsCoverDomain(report)
        (seg,) = report.segments
        self.assertEqual((seg.start, seg.end, seg.issue), (0, 20, MarkerIssue.COVERED))
        self.assertEqual(len(seg.packets), 2)
        self.assertIn(packet("S", 1, 0, 10).packet_id, seg.packets)
        self.assertIn(packet("S", 2, 10, 10).packet_id, seg.packets)

    def test_end_record_bounds_domain(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 2, 10, 10))
        ledger.add_control_record(end("S", "e1", 15))
        report = ledger.report("S")
        self.assertEqual(report.domain, (0, 15))
        self.assertEqual(report.end_signed, True)
        self.assertEqual(report.end_position, 15)
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 15)])

    def test_gap_is_no_packet(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 5))
        ledger.add_packet(packet("S", 2, 9, 6))
        ledger.add_control_record(end("S", "e1", 15))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 5), (9, 15)])
        self.assertEqual(issue_spans(report, MarkerIssue.NO_PACKET), [(5, 9)])

    def test_pause_splits_coverage(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 2, 10, 10))
        ledger.add_control_record(pause("S", "p1", 6, 8))
        ledger.add_control_record(end("S", "e1", 20))
        report = ledger.report("S")
        self.assertEqual(
            sorted(issue_spans(report, MarkerIssue.COVERED)),
            [(0, 6), (8, 20)],
        )
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [(6, 8)])

    def test_pause_where_no_packet_is_still_pause(self):
        # An authorized pause is itself an explanation of silence: the
        # receiver must label it pause, not transport loss.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 5))
        ledger.add_packet(packet("S", 2, 10, 5))
        ledger.add_control_record(pause("S", "p1", 5, 10))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [(5, 10)])
        self.assertEqual(issue_spans(report, MarkerIssue.NO_PACKET), [])

    def test_empty_domain(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 0))
        report = ledger.report("S")
        self.assertEqual(report.domain, (0, 0))
        self.assertEqual(report.segments, ())

    def test_session_isolation(self):
        # A pause signed for S2 must not change S1's timeline, even though
        # both use the same sample index range.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S1", 1, 0, 10))
        ledger.add_packet(packet("S2", 1, 0, 10))
        ledger.add_control_record(pause("S2", "p2", 3, 7))
        ledger.add_control_record(end("S2", "e2", 10))
        s1 = ledger.report("S1")
        s2 = ledger.report("S2")
        self.assertEqual(issue_spans(s1, MarkerIssue.COVERED), [(0, 10)])
        self.assertEqual(issue_spans(s1, MarkerIssue.PAUSE), [])
        self.assertEqual(issue_spans(s2, MarkerIssue.PAUSE), [(3, 7)])


if __name__ == "__main__":
    unittest.main()
