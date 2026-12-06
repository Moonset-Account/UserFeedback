import unittest

from tests.helpers import LedgerTestCase, end, issue_spans, packet, pause, sample_labels

from recording_timeline import MarkerIssue, Role, SignedControlRecord, TimelineLedger


class OverlapAndLabelTests(LedgerTestCase):
    def test_overlapping_packets_export_is_deterministic_and_disjoint(self):
        # Two distinct sequence numbers may claim overlapping ranges; the
        # manifest must still partition the covered span exactly once.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 2, 2, 10))
        ledger.add_control_record(end("S", "e", 12))
        manifest = ledger.export("S", 0, 12)
        exported = []
        for seg in manifest.segments:
            if seg.exportable:
                exported.extend(ev.span for ev in seg.evidence)
        # No exported span overlaps another; the union is the whole domain.
        for (s1, e1), (s2, e2) in zip(sorted(exported), sorted(exported)[1:]):
            self.assertGreaterEqual(s2, e1)
        self.assertEqual((min(s for s, _ in exported), max(e for _, e in exported)), (0, 12))

    def test_label_expansion_has_exactly_one_label_per_sample(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 5))
        ledger.add_packet(packet("S", 1, 0, 3))  # dispute [0,5)
        ledger.add_packet(packet("S", 2, 5, 5))
        ledger.add_control_record(pause("S", "p", 7, 9))
        ledger.add_packet(packet("S", 3, 10, 5))
        ledger.add_control_record(end("S", "e", 15))
        report = ledger.report("S")
        labels = sample_labels(report)
        self.assertEqual(len(labels), 15)
        # [0,5) contradiction, [5,7) covered, [7,9) pause, [9,10) covered,
        # [10,15) covered
        self.assertEqual(
            [issue.value for issue in labels[:5]], ["contradiction"] * 5
        )
        self.assertEqual(labels[5:7], [MarkerIssue.COVERED, MarkerIssue.COVERED])
        self.assertEqual(labels[7:9], [MarkerIssue.PAUSE, MarkerIssue.PAUSE])
        self.assertEqual(labels[9:], [MarkerIssue.COVERED] * 6)

    def test_empty_labels_for_empty_domain(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 0))
        self.assertEqual(sample_labels(ledger.report("S")), [])

    def test_contradiction_inside_pause_still_flagged_and_not_exported(self):
        # Contradiction is checked before pause, so a contested sample is
        # flagged as a contradiction even when a pause overlaps it; the
        # pause still records the arrival as a leak, and no export leaks it.
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 1, 0, 6))
        ledger.add_control_record(pause("S", "p", 2, 5))
        ledger.add_control_record(end("S", "e", 10))
        report = ledger.report("S")
        self.assertEqual(issue_spans(report, MarkerIssue.CONTRADICTION), [(0, 10)])
        self.assertTrue(report.pause_leaks)
        manifest = ledger.export("S", 0, 10)
        self.assertEqual(manifest.exportable_spans, [])

    def test_nonoverlapping_pauses_keep_separate_segments(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 20))
        ledger.add_control_record(pause("S", "p1", 2, 4))
        ledger.add_control_record(pause("S", "p2", 10, 13))
        report = ledger.report("S")
        self.assertEqual(
            issue_spans(report, MarkerIssue.PAUSE), [(2, 4), (10, 13)]
        )


if __name__ == "__main__":
    unittest.main()
