import unittest

from tests.helpers import LedgerTestCase, end, packet, pause

from recording_timeline import (
    ExportFailureKind,
    ExportRefused,
    MarkerIssue,
    TimelineLedger,
    Role,
    SignedControlRecord,
    UnknownSession,
)


class ExportWindowTests(LedgerTestCase):
    def build(self):
        ledger = self.make_ledger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 2, 10, 10))
        ledger.add_control_record(pause("S", "p1", 4, 6))
        ledger.add_control_record(end("S", "e1", 20))
        return ledger

    def test_arbitrary_subrange(self):
        manifest = self.build().export("S", 7, 17)
        self.assertEqual(manifest.window, (7, 17))
        # Both packets contribute contiguous audio across the packet boundary,
        # so the covered run is one span.
        self.assertEqual(manifest.exportable_spans, [(7, 17)])
        self.assertEqual(manifest.missing_spans, [])

    def test_cross_boundary_packet_is_clipped(self):
        manifest = self.build().export("S", 3, 13)
        covered = {
            (seg.start, seg.end): seg
            for seg in manifest.segments
            if seg.issue is MarkerIssue.COVERED
        }
        # Pause [4,6) splits the first covered run; the two packets meet at
        # index 10 without a gap, so the second run is one merged segment.
        self.assertEqual(sorted(covered), [(3, 4), (6, 13)])

        seg = covered[(3, 4)]
        (evidence,) = seg.evidence
        self.assertEqual(evidence.packet_id, packet("S", 1, 0, 10).packet_id)
        self.assertEqual(evidence.source_span, (0, 10))
        self.assertEqual(evidence.span, (3, 4))
        self.assertTrue(evidence.clipped)

        seg = covered[(6, 13)]
        spans = {ev.packet_id: ev for ev in seg.evidence}
        first = spans[packet("S", 1, 0, 10).packet_id]
        second = spans[packet("S", 2, 10, 10).packet_id]
        self.assertEqual(first.span, (6, 10))
        self.assertTrue(first.clipped)
        self.assertEqual(second.span, (10, 13))
        self.assertTrue(second.clipped)

    def test_unclipped_packet_reports_not_clipped(self):
        ledger = TimelineLedger()
        ledger.add_packet(packet("S", 1, 0, 10))
        manifest = ledger.export("S", 0, 10)
        (seg,) = manifest.segments
        (evidence,) = seg.evidence
        self.assertEqual(evidence.span, (0, 10))
        self.assertFalse(evidence.clipped)

    def test_export_window_inside_pause_only(self):
        manifest = self.build().export("S", 4, 6)
        self.assertEqual(manifest.exportable_spans, [])
        self.assertEqual(manifest.prohibited_spans, [(4, 6)])
        (seg,) = manifest.segments
        self.assertEqual(seg.issue, MarkerIssue.PAUSE)
        self.assertEqual(seg.record_ids, ("p1",))

    def test_pause_audio_never_in_manifest(self):
        ledger = self.make_ledger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_control_record(pause("S", "p1", 4, 6))
        ledger.add_control_record(end("S", "e1", 10))
        manifest = ledger.export("S", 0, 10)
        exported = set()
        for seg in manifest.segments:
            for ev in seg.evidence:
                exported.update(range(ev.span[0], ev.span[1]))
        forbidden = set(range(4, 6))
        self.assertEqual(exported & forbidden, set())

    def test_start_of_domain(self):
        manifest = self.build().export("S", 0, 4)
        self.assertEqual(manifest.exportable_spans, [(0, 4)])

    def test_end_of_domain(self):
        manifest = self.build().export("S", 15, 20)
        self.assertEqual(manifest.exportable_spans, [(15, 20)])

    def test_zero_length_window(self):
        manifest = self.build().export("S", 9, 9)
        self.assertEqual(manifest.segments, ())
        self.assertEqual(manifest.window, (9, 9))

    def test_window_beyond_domain_is_refused(self):
        with self.assertRaises(ExportRefused) as ctx:
            self.build().export("S", 0, 25)
        self.assertEqual(ctx.exception.kind, ExportFailureKind.BEYOND_RECORDED_TIMELINE)

    def test_window_starting_past_domain_is_refused(self):
        with self.assertRaises(ExportRefused):
            self.build().export("S", 25, 30)

    def test_negative_or_inverted_window_is_value_error(self):
        with self.assertRaises(ValueError):
            self.build().export("S", -1, 5)
        with self.assertRaises(ValueError):
            self.build().export("S", 5, 4)

    def test_non_int_window_is_value_error(self):
        with self.assertRaises(ValueError):
            self.build().export("S", 0.0, 5)
        with self.assertRaises(ValueError):
            self.build().export("S", True, 5)

    def test_unknown_session_export(self):
        with self.assertRaises(UnknownSession):
            TimelineLedger().export("nope", 0, 5)

    def test_empty_domain_export(self):
        ledger = self.make_ledger()
        ledger.add_packet(packet("S", 1, 0, 0))
        manifest = ledger.export("S", 0, 0)
        self.assertEqual(manifest.segments, ())
        self.assertEqual(manifest.domain, (0, 0))
        with self.assertRaises(ExportRefused):
            ledger.export("S", 0, 1)

    def test_uncovered_window_yields_no_exportable(self):
        ledger = self.make_ledger()
        ledger.add_packet(packet("S", 1, 0, 5))
        ledger.add_control_record(end("S", "e1", 10))
        manifest = ledger.export("S", 5, 10)
        self.assertEqual(manifest.exportable_spans, [])
        self.assertEqual(manifest.missing_spans, [(5, 10)])

    def test_window_spanning_pause_and_gap(self):
        ledger = self.make_ledger()
        ledger.add_packet(packet("S", 1, 0, 4))
        ledger.add_packet(packet("S", 2, 8, 4))
        ledger.add_control_record(pause("S", "p1", 4, 7))
        ledger.add_control_record(end("S", "e1", 12))
        manifest = ledger.export("S", 2, 10)
        self.assertEqual(manifest.exportable_spans, [(2, 4), (8, 10)])
        self.assertEqual(manifest.prohibited_spans, [(4, 7)])
        self.assertEqual(manifest.missing_spans, [(7, 8)])

    def test_export_traces_disputed_claims(self):
        ledger = self.make_ledger()
        ledger.add_packet(packet("S", 1, 0, 10))
        ledger.add_packet(packet("S", 1, 0, 6))
        ledger.add_control_record(end("S", "e1", 10))
        manifest = ledger.export("S", 0, 10)
        (seg,) = manifest.segments
        self.assertEqual(seg.issue, MarkerIssue.CONTRADICTION)
        self.assertEqual(
            seg.disputed_packet_ids,
            ("S|seq=1|start=0|count=10", "S|seq=1|start=0|count=6"),
        )

    def test_manifest_is_json_serialisable(self):
        import json

        manifest = self.build().export("S", 3, 13)
        json.dumps(manifest.to_dict())  # must not raise
        report = self.build().report("S")
        json.dumps(report.to_dict())  # must not raise


if __name__ == "__main__":
    unittest.main()
