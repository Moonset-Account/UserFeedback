"""Invariant checks over randomly generated synthetic sessions.

Everything here is deterministic: a fixed seed produces the same input
on every run.  No network, no real data, no external systems.
"""

import random
import unittest

from tests.helpers import LedgerTestCase, end, packet, pause

from recording_timeline import MarkerIssue, TimelineLedger


def _build_random_session(rng, session="S"):
    ledger = TimelineLedger()
    cursor = 0
    seq = 1
    legal = []
    end_position = 0
    # A run of packets with some gaps, occasional duplicates and disputes.
    for _ in range(rng.randint(3, 8)):
        cursor += rng.choice([0, 0, 1, 2, 3])  # occasional small gaps
        count = rng.randint(1, 8)
        p = packet(session, seq, cursor, count)
        ledger.add_packet(p)
        legal.append((p.start, p.end))
        end_position = max(end_position, p.end)
        if rng.random() < 0.4:
            ledger.add_packet(p)  # exact retransmission
        if rng.random() < 0.15:
            # A disputed reuse of the same seq with a smaller, overlapping span
            disputed = packet(session, seq, p.start, max(1, count - rng.randint(1, 3)))
            ledger.add_packet(disputed)
        cursor += count
        seq += 1
    # Some pauses, some of which may overlap packets.
    for i in range(rng.randint(0, 3)):
        start = rng.randint(0, max(1, end_position))
        length = rng.randint(0, 5)
        ledger.add_control_record(pause(session, f"p{i}", start, start + length))
    end_position += rng.choice([0, 1, 2])
    ledger.add_control_record(end(session, "e", end_position))
    return ledger, end_position


class InvariantTests(LedgerTestCase):
    def assert_partition(self, report):
        if not report.segments:
            self.assertEqual(report.domain[1], report.domain[0])
            return
        self.assertEqual(report.segments[0].start, report.domain[0])
        self.assertEqual(report.segments[-1].end, report.domain[1])
        for a, b in zip(report.segments, report.segments[1:]):
            self.assertEqual(a.end, b.start)

    def test_seeded_reports_partition_and_never_double_label(self):
        for seed in range(40):
            rng = random.Random(seed)
            ledger, end_position = _build_random_session(rng, f"S{seed}")
            report = ledger.report(f"S{seed}")
            self.assertEqual(report.domain, (0, end_position), f"seed {seed}")
            self.assert_partition(report)

    def test_seeded_export_never_contains_pause_or_contradiction(self):
        for seed in range(40):
            rng = random.Random(seed)
            ledger, end_position = _build_random_session(rng, f"S{seed}")
            session = f"S{seed}"
            report = ledger.report(session)
            forbidden = set()
            for seg in report.segments_of(MarkerIssue.PAUSE):
                forbidden.update(range(seg.start, seg.end))
            for seg in report.segments_of(MarkerIssue.CONTRADICTION):
                forbidden.update(range(seg.start, seg.end))

            # Export several sub-windows, including ones crossing boundaries.
            for start, stop in [
                (0, end_position),
                (0, end_position // 2),
                (end_position // 3, end_position),
                (0, 0),
            ]:
                manifest = ledger.export(session, start, stop)
                exported = set()
                for seg in manifest.segments:
                    if not seg.exportable:
                        continue
                    for ev in seg.evidence:
                        exported.update(range(ev.span[0], ev.span[1]))
                        self.assertGreaterEqual(ev.span[0], start)
                        self.assertLessEqual(ev.span[1], stop)
                self.assertEqual(
                    exported & forbidden,
                    set(),
                    f"seed {seed} window [{start},{stop}) leaked forbidden samples",
                )

    def test_seeded_exported_samples_are_packet_covered(self):
        for seed in range(40):
            rng = random.Random(seed)
            ledger, end_position = _build_random_session(rng, f"S{seed}")
            session = f"S{seed}"
            report = ledger.report(session)
            packet_spans = [(p.span[0], p.span[1]) for p in report.packets]
            manifest = ledger.export(session, 0, end_position)
            for seg in manifest.segments:
                if not seg.exportable:
                    continue
                for ev in seg.evidence:
                    covered = any(
                        s <= ev.span[0] and ev.span[1] <= e for s, e in packet_spans
                    )
                    self.assertTrue(covered, f"seed {seed}: {ev} not packet-covered")

    def test_seeded_disputed_regions_never_exported(self):
        for seed in range(40):
            rng = random.Random(seed)
            ledger, end_position = _build_random_session(rng, f"S{seed}")
            session = f"S{seed}"
            report = ledger.report(session)
            disputed = set()
            for d in report.disputed:
                for span in d.blocked_spans:
                    disputed.update(range(span[0], span[1]))
            manifest = ledger.export(session, 0, end_position)
            exported = set()
            for seg in manifest.segments:
                if seg.exportable:
                    for ev in seg.evidence:
                        exported.update(range(ev.span[0], ev.span[1]))
            self.assertEqual(exported & disputed, set(), f"seed {seed}")

    def test_seeded_evidence_exactly_tiles_exportable_segments(self):
        # Every exportable segment must be covered by its packet evidence
        # exactly - no gap, no overlap - so the manifest is a lossless map.
        for seed in range(60):
            rng = random.Random(seed)
            ledger, end_position = _build_random_session(rng, f"S{seed}")
            manifest = ledger.export(f"S{seed}", 0, end_position)
            for seg in manifest.segments:
                if not seg.exportable:
                    continue
                spans = sorted(ev.span for ev in seg.evidence)
                self.assertTrue(spans, f"seed {seed} empty evidence for {seg.span}")
                self.assertEqual(spans[0][0], seg.start, f"seed {seed}")
                self.assertEqual(spans[-1][1], seg.end, f"seed {seed}")
                for a, b in zip(spans, spans[1:]):
                    self.assertEqual(a[1], b[0], f"seed {seed} gap/overlap {spans}")


if __name__ == "__main__":
    unittest.main()
