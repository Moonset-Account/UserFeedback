"""Shared helpers for the recording-timeline test suite."""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from recording_timeline import (  # noqa: E402
    MarkerIssue,
    Packet,
    Role,
    SignedControlRecord,
    TimelineLedger,
)


def packet(session, seq, start, count, payload=""):
    return Packet(session=session, seq=seq, start=start, count=count, payload=payload)


def pause(session, record_id, start, end, role=Role.HOTLINE, authenticated=True):
    return SignedControlRecord(
        record_id=record_id,
        session=session,
        kind="pause",
        role=role,
        pause_start=start,
        pause_end=end,
        authenticated=authenticated,
    )


def end(session, record_id, position, role=Role.RECORDER, authenticated=True):
    return SignedControlRecord(
        record_id=record_id,
        session=session,
        kind="end",
        role=role,
        end_position=position,
        authenticated=authenticated,
    )


def issue_spans(report, issue):
    return [seg.span for seg in report.segments if seg.issue is issue]


def sample_labels(report):
    """Expand a report's segments into a per-sample label list."""

    labels = []
    for seg in report.segments:
        labels.extend([seg.issue] * (seg.end - seg.start))
    return labels


class LedgerTestCase(unittest.TestCase):
    def assertSegmentsCoverDomain(self, report):
        """Segments must exactly partition [domain.start, domain.end)."""

        if not report.segments:
            self.assertEqual(report.domain, (report.domain[0], report.domain[0]))
            return
        first = report.segments[0]
        last = report.segments[-1]
        self.assertEqual(first.start, report.domain[0])
        self.assertEqual(last.end, report.domain[1])
        for left, right in zip(report.segments, report.segments[1:]):
            self.assertEqual(left.end, right.start, "segments must be contiguous")
            self.assertLessEqual(left.start, left.end)

    def assertSegmentsDisjoint(self, segments):
        prev_end = None
        for seg in segments:
            if prev_end is not None:
                self.assertGreaterEqual(seg.start, prev_end, "overlapping segments")
            self.assertLessEqual(seg.start, seg.end)
            prev_end = seg.end

    def make_ledger(self):
        return TimelineLedger()


__all__ = [
    "MarkerIssue",
    "Role",
    "SignedControlRecord",
    "TimelineLedger",
    "packet",
    "pause",
    "end",
    "issue_spans",
    "sample_labels",
    "LedgerTestCase",
]
