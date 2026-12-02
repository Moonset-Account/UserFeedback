"""Core replay rules verified with small inline synthetic mail streams.

Covers: fixed-cadence generation, identity retention across cross-date
reschedules, receipt-time visibility gate, older-sequence suppression even
when received later, same-sequence/different-body ambiguity, identical-body
deduplication, and higher-sequence precedence over a tied conflict.
"""

import unittest
from datetime import date, datetime, timezone

from replay_invites import (
    Dataset,
    MailMessage,
    ReplayEngine,
    SeriesSpec,
    Status,
    TimezoneRegistry,
)
from replay_invites.model import (
    DECISION_NOT_YET_RECEIVED,
    DECISION_SAME_SEQ_CONFLICT,
    DECISION_STALE_SEQ,
    DECISION_WINNER,
)

UTC = timezone.utc


def instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def utc_registry() -> TimezoneRegistry:
    return TimezoneRegistry.from_dict({
        "TZ/UTC": {
            "overlap_policy": "early",
            "rules": [
                {"at_utc": "2020-01-01T00:00:00Z", "offset_minutes": 0, "abbr": "UTC"}
            ],
        },
        "TZ/Shanghai": {
            "overlap_policy": "early",
            "rules": [
                {"at_utc": "2020-01-01T00:00:00Z", "offset_minutes": 480, "abbr": "CST"}
            ],
        },
    })


def make_series(start="2026-10-19T10:00:00", count=1, interval=7, seq=0,
                mail_id="M0", received="2026-09-28T08:00:00Z", tz="TZ/UTC"):
    return SeriesSpec(
        series_id="S1", mail_id=mail_id,
        start_local=datetime.fromisoformat(start), tz=tz,
        received_at=instant(received), interval_days=interval, count=count,
        duration_minutes=60, seq=seq, title="内联测试系列",
    )


def make_message(mail_id, kind, seq, received, target="2026-10-19T10:00:00",
                 new_local=None, body_text=None):
    return MailMessage(
        mail_id=mail_id, received_at=instant(received), seq=seq, kind=kind,
        series_id="S1", target_original_local=datetime.fromisoformat(target),
        tz="TZ/UTC",
        new_local=datetime.fromisoformat(new_local) if new_local else None,
        new_tz="TZ/UTC" if new_local else None,
        body_text=body_text,
    )


def make_dataset(messages, series=None, registry=None, viewer_tz="TZ/UTC"):
    reg = registry or utc_registry()
    return Dataset(
        case_id="inline", registry=reg,
        series=[series or make_series()], messages=messages,
        viewer_tz=viewer_tz,
    )


def decision_map(trace):
    return {e.mail_id: e.decision for e in trace.events}


class GenerationTests(unittest.TestCase):
    def test_fixed_day_interval_keeps_wall_clock_and_identity(self):
        engine = ReplayEngine(utc_registry())
        series = make_series(start="2026-10-05T10:00:00", count=3, interval=2)
        occs = engine.occurrences(series)
        self.assertEqual(
            [o.original_wall.isoformat() for o in occs],
            ["2026-10-05T10:00:00", "2026-10-07T10:00:00", "2026-10-09T10:00:00"],
        )
        self.assertTrue(all(o.identity_key.startswith("S1|TZ/UTC|") for o in occs))
        self.assertEqual(occs[1].identity_key, "S1|TZ/UTC|2026-10-07T10:00:00")


class StaleWithdrawalTests(unittest.TestCase):
    def setUp(self):
        self.engine = ReplayEngine(utc_registry())
        # seq 2 reschedule arrives first and moves the Oct-19 slot to Oct-20 14:00.
        self.reschedule = make_message(
            "M-RESCHED", "reschedule", seq=2,
            received="2026-10-08T10:00:00Z",
            new_local="2026-10-20T14:00:00",
            body_text="reschedule to Oct 20 14:00",
        )
        # seq 1 old withdrawal arrives a week LATER.
        self.old_cancel = make_message(
            "M-OLD-CANCEL", "cancel", seq=1,
            received="2026-10-15T09:30:00Z",
            body_text="old seq1 cancellation delivered late",
        )
        self.dataset = make_dataset([self.reschedule, self.old_cancel])

    def test_late_old_withdrawal_is_suppressed_by_newer_sequence(self):
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 19),
            as_of=instant("2026-10-19T12:00:00Z"), display_tz="TZ/UTC",
        )
        # The moved session no longer renders on the original date.
        self.assertEqual([s.identity_key for s in view.sessions], [])
        # ...but the identity is reviewed for that date with the full verdict.
        self.assertEqual(len(view.reviews), 1)
        trace = view.reviews[0].trace
        self.assertEqual(trace.resolution, "effective")
        self.assertEqual(trace.status, Status.SCHEDULED)
        self.assertEqual(trace.effective_mail_id, "M-RESCHED")
        decisions = decision_map(trace)
        self.assertEqual(decisions["M-OLD-CANCEL"], DECISION_STALE_SEQ)
        self.assertEqual(decisions["M-RESCHED"], DECISION_WINNER)
        self.assertIn("M-OLD-CANCEL", trace.explanation)
        self.assertIn("序号", trace.explanation)
        # The report's dedicated why-block names the late withdrawal.
        from replay_invites import render_day_view
        text = render_day_view(view)
        self.assertIn("M-OLD-CANCEL", text)
        self.assertIn("没有改变当日视图", text)
        self.assertIn("序号门槛失败", text)

    def test_moved_session_shows_new_time_and_keeps_original_identity(self):
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 20),
            as_of=instant("2026-10-20T12:00:00Z"), display_tz="TZ/UTC",
        )
        self.assertEqual(len(view.sessions), 1)
        session = view.sessions[0]
        self.assertEqual(session.status, Status.SCHEDULED)
        self.assertEqual(session.mail_id, "M-RESCHED")
        self.assertEqual(session.display.wall.isoformat(), "2026-10-20T14:00:00")
        # Identity still references the ORIGINAL local moment.
        self.assertEqual(session.original_wall.isoformat(), "2026-10-19T10:00:00")
        self.assertEqual(
            session.identity_key, "S1|TZ/UTC|2026-10-19T10:00:00",
        )
        # The stale withdrawal is still audited on this date's trace.
        stale = [e for e in session.trace.events
                 if e.mail_id == "M-OLD-CANCEL"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0].decision, DECISION_STALE_SEQ)

    def test_replay_before_late_mail_arrival_hides_it(self):
        # At Oct 14 the old withdrawal has not been received yet.
        trace = self.engine.resolve_identity(
            self.dataset.series[0],
            self.engine.occurrences(self.dataset.series[0])[0],
            self.dataset.messages,
            instant("2026-10-14T00:00:00Z"),
        )
        self.assertEqual(decision_map(trace)["M-OLD-CANCEL"],
                         DECISION_NOT_YET_RECEIVED)
        self.assertEqual(trace.effective_mail_id, "M-RESCHED")

    def test_replay_before_reschedule_arrival_shows_baseline(self):
        # At Oct 7 neither update has arrived: baseline Oct-19 10:00 stands.
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 19),
            as_of=instant("2026-10-07T12:00:00Z"), display_tz="TZ/UTC",
        )
        self.assertEqual(len(view.sessions), 1)
        self.assertEqual(view.sessions[0].mail_id, "M0")
        self.assertEqual(view.sessions[0].display.wall.isoformat(),
                         "2026-10-19T10:00:00")


class SameSequenceAmbiguityTests(unittest.TestCase):
    def test_same_seq_different_bodies_kept_undetermined(self):
        a = make_message("M-A", "reschedule", seq=3,
                         received="2026-10-22T11:00:00Z",
                         target="2026-10-26T10:00:00",
                         new_local="2026-10-26T15:00:00",
                         body_text="move to 15:00")
        b = make_message("M-B", "cancel", seq=3,
                         received="2026-10-22T12:00:00Z",
                         target="2026-10-26T10:00:00",
                         body_text="cancel outright")
        series = make_series(start="2026-10-26T10:00:00")
        ds = make_dataset([a, b], series=series)
        view = ReplayEngine(utc_registry()).day_view(
            ds, date(2026, 10, 26), as_of=instant("2026-10-26T12:30:00Z"),
            display_tz="TZ/UTC",
        )
        self.assertEqual(len(view.sessions), 1)
        session = view.sessions[0]
        self.assertEqual(session.status, Status.UNDETERMINED)
        self.assertEqual(set(session.mail_ids), {"M-A", "M-B"})
        self.assertEqual({c.mail_id for c in session.candidates}, {"M-A", "M-B"})
        statuses = {c.mail_id: c.status for c in session.candidates}
        self.assertEqual(statuses["M-A"], Status.SCHEDULED)
        self.assertEqual(statuses["M-B"], Status.CANCELED)
        trace = session.trace
        self.assertEqual(trace.resolution, "ambiguous_same_seq")
        self.assertEqual(decision_map(trace)["M-A"],
                         DECISION_SAME_SEQ_CONFLICT)
        self.assertEqual(decision_map(trace)["M-B"],
                         DECISION_SAME_SEQ_CONFLICT)

    def test_same_seq_identical_body_dedupes(self):
        a = make_message("M-DUP1", "reschedule", seq=2,
                         received="2026-10-22T11:00:00Z",
                         target="2026-10-26T10:00:00",
                         new_local="2026-10-26T15:00:00")
        b = make_message("M-DUP2", "reschedule", seq=2,
                         received="2026-10-22T13:00:00Z",
                         target="2026-10-26T10:00:00",
                         new_local="2026-10-26T15:00:00")
        series = make_series(start="2026-10-26T10:00:00")
        ds = make_dataset([a, b], series=series)
        trace = ReplayEngine(utc_registry()).resolve_identity(
            series,
            ReplayEngine(utc_registry()).occurrences(series)[0],
            ds.messages, instant("2026-10-26T12:00:00Z"),
        )
        self.assertEqual(trace.resolution, "effective")
        self.assertEqual(trace.effective_mail_id, "M-DUP1")  # earliest receipt
        self.assertEqual(set(trace.effective_mail_ids), {"M-DUP1", "M-DUP2"})
        decisions = decision_map(trace)
        self.assertEqual(decisions["M-DUP1"], DECISION_WINNER)
        self.assertEqual(decisions["M-DUP2"], "duplicate_same_body")

    def test_higher_seq_resolves_a_same_seq_tie(self):
        a = make_message("M-A", "reschedule", seq=3,
                         received="2026-10-22T11:00:00Z",
                         target="2026-10-26T10:00:00",
                         new_local="2026-10-26T15:00:00", body_text="A")
        b = make_message("M-B", "cancel", seq=3,
                         received="2026-10-22T12:00:00Z",
                         target="2026-10-26T10:00:00", body_text="B")
        c = make_message("M-C", "cancel", seq=4,
                         received="2026-10-23T09:00:00Z",
                         target="2026-10-26T10:00:00", body_text="final cancel")
        series = make_series(start="2026-10-26T10:00:00")
        ds = make_dataset([a, b, c], series=series)
        trace = ReplayEngine(utc_registry()).resolve_identity(
            series,
            ReplayEngine(utc_registry()).occurrences(series)[0],
            ds.messages, instant("2026-10-26T12:00:00Z"),
        )
        self.assertEqual(trace.status, Status.CANCELED)
        self.assertEqual(trace.effective_mail_id, "M-C")
        decisions = decision_map(trace)
        self.assertEqual(decisions["M-C"], DECISION_WINNER)
        self.assertEqual(decisions["M-A"], DECISION_STALE_SEQ)
        self.assertEqual(decisions["M-B"], DECISION_STALE_SEQ)


class VisibilityAndDisplayTests(unittest.TestCase):
    def test_future_cancel_not_visible_until_receipt(self):
        cancel = make_message("M-LATE-CANCEL", "cancel", seq=5,
                              received="2026-10-12T23:00:00Z",
                              target="2026-10-12T10:00:00")
        series = make_series(start="2026-10-12T10:00:00")
        ds = make_dataset([cancel], series=series)
        engine = ReplayEngine(utc_registry())
        early = engine.day_view(ds, date(2026, 10, 12),
                                as_of=instant("2026-10-12T20:00:00Z"),
                                display_tz="TZ/UTC")
        self.assertEqual(early.sessions[0].status, Status.SCHEDULED)
        late = engine.day_view(ds, date(2026, 10, 12),
                               as_of=instant("2026-10-12T23:30:00Z"),
                               display_tz="TZ/UTC")
        self.assertEqual(late.sessions[0].status, Status.CANCELED)
        self.assertEqual(late.sessions[0].mail_id, "M-LATE-CANCEL")

    def test_default_as_of_is_end_of_query_day_in_display_zone(self):
        cancel = make_message("M-EOD", "cancel", seq=1,
                              received="2026-10-12T23:30:00Z",
                              target="2026-10-12T10:00:00")
        series = make_series(start="2026-10-12T10:00:00")
        ds = make_dataset([cancel], series=series, viewer_tz="TZ/UTC")
        view = ReplayEngine(utc_registry()).day_view(
            ds, date(2026, 10, 12), display_tz="TZ/UTC",
        )
        self.assertEqual(view.as_of, instant("2026-10-12T23:59:59Z"))
        self.assertEqual(view.sessions[0].status, Status.CANCELED)

    def test_display_timezone_moves_session_across_query_date(self):
        # Event wall 2026-10-19 23:30 at UTC -> Shanghai (+8) is 2026-10-20 07:30.
        registry = TimezoneRegistry.from_dict({
            "TZ/UTC": {"rules": [
                {"at_utc": "2020-01-01T00:00:00Z", "offset_minutes": 0, "abbr": "UTC"}]},
            "TZ/Shanghai": {"rules": [
                {"at_utc": "2020-01-01T00:00:00Z", "offset_minutes": 480, "abbr": "CST"}]},
        })
        series = make_series(start="2026-10-19T23:30:00", tz="TZ/UTC")
        ds = make_dataset([], series=series, registry=registry,
                          viewer_tz="TZ/Shanghai")
        engine = ReplayEngine(registry)
        oct19 = engine.day_view(ds, date(2026, 10, 19),
                               as_of=instant("2026-10-20T12:00:00Z"),
                               display_tz="TZ/Shanghai")
        self.assertEqual(oct19.sessions, [])
        oct20 = engine.day_view(ds, date(2026, 10, 20),
                                as_of=instant("2026-10-20T12:00:00Z"),
                                display_tz="TZ/Shanghai")
        self.assertEqual(len(oct20.sessions), 1)
        self.assertEqual(oct20.sessions[0].display.wall.isoformat(),
                         "2026-10-20T07:30:00")


if __name__ == "__main__":
    unittest.main()
