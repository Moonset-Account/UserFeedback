"""End-to-end scenario: multiple sessions, interleaved arrival order, all
four labels, retransmission, dispute and a clipped export.

The scenario deliberately interleaves everything a real transport could
deliver out of order, then asserts the whole assembled view.
"""

import json
import unittest

from tests.helpers import LedgerTestCase, end, issue_spans, packet, pause

from recording_timeline import MarkerIssue, Role, SignedControlRecord, TimelineLedger


class InterleavedScenarioTests(LedgerTestCase):
    def build(self):
        ledger = TimelineLedger()
        # S1: two sessions' packets interleaved, controls arriving early and
        # late; a retransmission; a disputed seq; a pause with audio inside.
        ledger.add_packet(packet("S1", 3, 50, 10, payload="third"))
        ledger.add_packet(packet("S2", 1, 0, 20, payload="s2-first"))
        ledger.add_packet(packet("S1", 1, 0, 30, payload="first"))
        ledger.add_control_record(SignedControlRecord("s1-end-early", "S1", "end", Role.GUARDIAN, end_position=60))
        ledger.add_packet(packet("S1", 2, 30, 20, payload="second"))
        ledger.add_packet(packet("S2", 2, 20, 20, payload="s2-second"))
        # Retransmission of S1 seq 2 (late) must count once.
        ledger.add_packet(packet("S1", 2, 30, 20, payload="second"))
        # Disputed seq 4: two claims with different coverage.
        ledger.add_packet(packet("S1", 4, 60, 10, payload="claim-a"))
        ledger.add_packet(packet("S1", 4, 62, 10, payload="claim-b"))
        # Pause on S1 over [15,25); packet seq 1 audio inside it is a leak.
        ledger.add_control_record(pause("S1", "s1-pause-1", 15, 25, role=Role.RECORDER))
        # An end record for S2 arriving after its packets.
        ledger.add_control_record(end("S2", "s2-end", 40, role=Role.HOTLINE))
        # An unauthenticated pause for S1: must be ignored.
        ledger.add_control_record(pause("S1", "bad-pause", 0, 5, authenticated=False))
        return ledger

    def test_s1_full_timeline(self):
        ledger = self.build()
        report = ledger.report("S1")
        self.assertEqual(report.domain, (0, 60))
        self.assertTrue(report.end_signed)
        self.assertEqual(issue_spans(report, MarkerIssue.PAUSE), [(15, 25)])
        # Seq 4 is contested but its claims begin at index 60, at/beyond the
        # signed end, so the visible domain holds no contradiction sample; the
        # dispute itself is still preserved for audit.
        self.assertEqual(issue_spans(report, MarkerIssue.CONTRADICTION), [])
        self.assertEqual(len(report.disputed), 1)
        self.assertEqual(report.disputed[0].spans, ((60, 70), (62, 72)))

    def test_s1_labels(self):
        ledger = self.build()
        report = ledger.report("S1")
        labels = []
        for seg in report.segments:
            labels.append((seg.start, seg.end, seg.issue))
        # 0-15 covered, 15-25 pause, 25-60 covered.  seq 4 claims start at
        # 60, which is outside the signed end, so they do not appear.
        self.assertEqual(
            labels,
            [
                (0, 15, MarkerIssue.COVERED),
                (15, 25, MarkerIssue.PAUSE),
                (25, 60, MarkerIssue.COVERED),
            ],
        )
        self.assertEqual(report.duplicates[0].packet_id, "S1|seq=2|start=30|count=20")
        self.assertEqual(len(report.rejected_records), 1)
        self.assertEqual(report.rejected_records[0].record_id, "bad-pause")

    def test_s2_labels(self):
        ledger = self.build()
        report = ledger.report("S2")
        self.assertEqual(report.domain, (0, 40))
        self.assertEqual(issue_spans(report, MarkerIssue.COVERED), [(0, 40)])
        self.assertEqual(report.pause_records, ())

    def test_s1_export_inside_pause_and_across_boundary(self):
        ledger = self.build()
        manifest = ledger.export("S1", 10, 40)
        self.assertEqual(manifest.window, (10, 40))
        self.assertEqual(manifest.exportable_spans, [(10, 15), (25, 40)])
        self.assertEqual(manifest.prohibited_spans, [(15, 25)])

        # Packet 1 (0..30) is clipped at both ends by the window/pause.
        segs = {seg.span: seg for seg in manifest.segments if seg.exportable}
        ev = segs[(10, 15)].evidence[0]
        self.assertEqual(ev.packet_id, packet("S1", 1, 0, 30).packet_id)
        self.assertEqual(ev.span, (10, 15))
        self.assertEqual(ev.source_span, (0, 30))
        self.assertTrue(ev.clipped)

    def test_s1_audio_inside_pause_is_leak_and_never_exported(self):
        ledger = self.build()
        report = ledger.report("S1")
        leaks = report.pause_leaks
        self.assertTrue(any(l.overlap_span == (15, 25) for l in leaks))
        manifest = ledger.export("S1", 0, 60)
        exported = set()
        for seg in manifest.segments:
            if seg.exportable:
                for ev in seg.evidence:
                    exported.update(range(ev.span[0], ev.span[1]))
        self.assertEqual(exported & set(range(15, 25)), set())

    def test_manifest_round_trips_through_json(self):
        ledger = self.build()
        text = json.dumps(ledger.export("S1", 10, 40).to_dict())
        loaded = json.loads(text)
        self.assertEqual(loaded["window"], {"start": 10, "end": 40})
        self.assertEqual(loaded["session"], "S1")


if __name__ == "__main__":
    unittest.main()
