import unittest

from tests.helpers import LedgerTestCase, end, issue_spans, packet, pause

from recording_timeline import MarkerIssue, Packet, TimelineLedger


class DuplicateTests(LedgerTestCase):
    def test_identical_retransmission_counted_once(self):
        ledger = TimelineLedger()
        first = ledger.add_packet(packet("S", 1, 0, 10, payload="x"))
        again = ledger.add_packet(packet("S", 1, 0, 10, payload="x"))
        self.assertEqual(first.state, "accepted")
        self.assertEqual(again.state, "duplicate")
        self.assertEqual(again.duplicate_of, first.packet.packet_id)
        report = ledger.report("S")
        self.assertEqual(len(report.packets), 1)
        self.assertEqual(len(report.duplicates), 1)
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 10)])

    def test_retransmission_ignores_payload_bytes(self):
        # Identity is (session, seq, start, count); payload is opaque.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10, payload="a"))
        resend = ledger.add_packet(packet("S", 1, 0, 10, payload="b"))
        self.assertEqual(resend.state, "duplicate")
        self.assertEqual(len(ledger.report("S").packets), 1)

    def test_many_retransmissions_stay_single(self):
        ledger = TimelineLedger()
        for _ in range(5):
            ledger.add_packet(packet("S", 1, 0, 10))
        report = ledger.report("S")
        self.assertEqual(len(report.packets), 1)
        self.assertEqual(len(report.duplicates), 4)

    def test_same_span_on_distinct_seq_is_not_duplicate(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        other = ledger.add_packet(packet("S", 2, 0, 10))
        self.assertEqual(other.state, "accepted")
        report = ledger.report("S")
        self.assertEqual(len(report.packets), 2)
        self.assertEqual(report.disputed, ())


class DisputeTests(LedgerTestCase):
    def test_same_seq_different_span_preserves_both_claims(self):
        ledger = TimelineLedger()
        a = ledger.add_packet(packet("S", 1, 0, 10))
        b = ledger.add_packet(packet("S", 1, 0, 6))
        self.assertEqual(a.state, "accepted")
        self.assertEqual(b.state, "disputed")
        report = ledger.report("S")
        self.assertEqual(len(report.disputed), 1)
        dispute = report.disputed[0]
        self.assertEqual(dispute.seq, 1)
        self.assertEqual(dispute.spans, ((0, 10), (0, 6)))
        self.assertEqual(
            dispute.packet_ids,
            ("S|seq=1|start=0|count=10", "S|seq=1|start=0|count=6"),
        )
        self.assertEqual(dispute.blocked_spans, [(0, 10)])

    def test_disputed_region_is_contradiction(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 1, 0, 6))
        ledger.add_packet(packet("S", 2, 10, 10))
        ledger.add_control_record(end("S", "e1", 20))
        report = ledger.report("S")
        self.assertEqual(
            issue_spans(report, MarkerIssue.CONTRADICTION),
            [(0, 10)],
        )
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(10, 20)])

    def test_dispute_union_blocks_only_disagreeing_region(self):
        # seq 1 claims [0,10) and [2,10): the union [0,10) is blocked;
        # outside the union nothing is disputed.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 1, 2, 10))
        ledger.add_packet(packet("S", 2, 12, 8))
        ledger.add_control_record(end("S", "e1", 20))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.CONTRADICTION), [(0, 12)])
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(12, 20)])

    def test_three_way_dispute_keeps_all_claims(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 1, 0, 5))
        ledger.add_packet(packet("S", 1, 0, 3))
        dispute = ledger.report("S").disputed[0]
        self.assertEqual(dispute.spans, ((0, 10), (0, 5), (0, 3)))
        self.assertEqual(len(dispute.packet_ids), 3)

    def test_dispute_survives_later_duplicate_of_a_claim(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 1, 0, 6))
        # Retransmitting the first claim exactly is still a duplicate of
        # that claim, not a third dispute entry.
        again = ledger.add_packet(packet("S", 1, 0, 10))
        self.assertEqual(again.state, "duplicate")
        report = ledger.report("S")
        self.assertEqual(len(report.disputed), 1)
        self.assertEqual(report.disputed[0].spans, ((0, 10), (0, 6)))

    def test_dispute_never_exportable_even_if_a_claim_is_larger(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 1, 4, 10))
        ledger.add_control_record(end("S", "e1", 20))
        manifest = ledger.export("S", 0, 20)
        self.assertEqual(manifest.exportable_spans, [])
        contradiction = [
            seg.span for seg in manifest.segments if seg.issue is MarkerIssue.CONTRADICTION
        ]
        self.assertEqual(contradiction, [(0, 14)])
        # No packet covers [14,20), which is ordinary transport loss.
        self.assertEqual(manifest.missing_spans, [(14, 20)])

    def test_unauthenticated_packet_is_rejected(self):
        ledger = TimelineLedger()
        res = ledger.add_packet(Packet("S", 1, 0, 10, authenticated=False))
        self.assertEqual(res.state, "rejected")
        self.assertIsNotNone(res.rejection)
        report = ledger.report("S")
        self.assertEqual(len(report.rejected_packets), 1)
        self.assertEqual(report.packets, ())


if __name__ == "__main__":
    unittest.main()
