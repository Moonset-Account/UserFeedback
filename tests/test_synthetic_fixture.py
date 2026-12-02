"""End-to-end tests against data/synthetic_case.json.

These assert the exact investigator questions from the task:
which sessions show on each queried date, their display times / status /
original mail numbers, the same-sequence ambiguity, the DST overlap flags,
cross-timezone date boundaries, and the seal-point replay transitions that
explain the late old withdrawal.
"""

import json
import unittest
from datetime import date
from pathlib import Path

from replay_invites import ReplayEngine, load_dataset
from replay_invites.model import Status
from replay_invites.serialize import to_jsonable

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "synthetic_case.json"


def at(text):
    from datetime import datetime, timezone
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


class SyntheticFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset = load_dataset(DATA_PATH)
        cls.engine = ReplayEngine.from_dataset(cls.dataset)

    def test_fixture_shape(self):
        self.assertEqual(self.dataset.case_id, "synthetic-replay-001")
        self.assertEqual(set(self.dataset.registry.names()),
                         {"TZ/East", "TZ/EastLate", "TZ/Shanghai"})
        self.assertEqual(len(self.dataset.series), 4)
        self.assertEqual(len(self.dataset.messages), 5)
        self.assertEqual([s.seal_id for s in self.dataset.seals],
                         ["SEAL-1", "SEAL-2", "SEAL-3"])

    def test_oct12_shows_winning_cancellation_with_original_mail(self):
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 12),
            as_of=at("2026-10-12T15:00:00Z"), display_tz="TZ/East",
        )
        self.assertEqual(len(view.sessions), 1)
        session = view.sessions[0]
        self.assertEqual(session.series_id, "SER-A")
        self.assertEqual(session.status, Status.CANCELED)
        self.assertEqual(session.mail_id, "MAIL-1002")
        self.assertEqual(session.display.wall.isoformat(), "2026-10-12T10:00:00")
        self.assertEqual(session.display.abbr, "EDT")
        self.assertEqual(session.display.offset_minutes, -240)

    def test_oct19_headline_view_and_late_old_withdrawal_verdict(self):
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 19),
            as_of=at("2026-10-19T12:00:00Z"), display_tz="TZ/East",
        )
        # The only row actually displayed on Oct 19 (East) is SER-B #1 at 23:30.
        self.assertEqual(len(view.sessions), 1)
        shown = view.sessions[0]
        self.assertEqual(shown.series_id, "SER-B")
        self.assertEqual(shown.mail_id, "MAIL-2001")
        self.assertEqual(shown.display.wall.isoformat(), "2026-10-19T23:30:00")

        # A3 (original Oct 19 10:00) was rescheduled to Oct 20 -> review only.
        a3_reviews = [r for r in view.reviews if "2026-10-19T10:00:00" in r.identity_key]
        self.assertEqual(len(a3_reviews), 1)
        trace = a3_reviews[0].trace
        self.assertEqual(trace.resolution, "effective")
        self.assertEqual(trace.status, Status.SCHEDULED)
        self.assertEqual(trace.effective_mail_id, "MAIL-1003")
        decisions = {e.mail_id: e.decision for e in trace.events}
        self.assertEqual(decisions["MAIL-1003"], "winner")
        self.assertEqual(decisions["MAIL-1004"], "stale_lower_sequence")
        stale_event = next(e for e in trace.events if e.mail_id == "MAIL-1004")
        self.assertEqual(stale_event.seq, 1)
        self.assertEqual(stale_event.received_at, at("2026-10-15T09:30:00Z"))
        self.assertIn("MAIL-1004", trace.explanation)
        self.assertIn("序号门槛", trace.explanation)
        # The full as-of reconstruction also carries the trace.
        full = self.engine.replay(self.dataset, at("2026-10-19T12:00:00Z"))
        a3 = full.trace("SER-A|TZ/East|2026-10-19T10:00:00")
        self.assertIsNotNone(a3)
        self.assertEqual(
            {e.mail_id: e.decision for e in a3.events}["MAIL-1004"],
            "stale_lower_sequence",
        )

    def test_oct20_east_shows_rescheduled_session_with_new_time_and_identity(self):
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 20),
            as_of=at("2026-10-20T12:00:00Z"), display_tz="TZ/East",
        )
        by_identity = {s.identity_key: s for s in view.sessions}
        a3_key = "SER-A|TZ/East|2026-10-19T10:00:00"
        self.assertIn(a3_key, by_identity)
        a3 = by_identity[a3_key]
        self.assertEqual(a3.status, Status.SCHEDULED)
        self.assertEqual(a3.mail_id, "MAIL-1003")
        self.assertEqual(a3.display.wall.isoformat(), "2026-10-20T14:00:00")
        self.assertEqual(a3.display.utc, at("2026-10-20T18:00:00Z"))
        self.assertEqual(a3.original_wall.isoformat(), "2026-10-19T10:00:00")
        # B2 also lives on Oct 20 at 23:30.
        b2_key = "SER-B|TZ/East|2026-10-20T23:30:00"
        self.assertIn(b2_key, by_identity)
        self.assertEqual(by_identity[b2_key].mail_id, "MAIL-2001")
        # Sorted by absolute start.
        self.assertEqual([s.identity_key for s in view.sessions],
                         [a3_key, b2_key])

    def test_oct20_shanghai_crosses_date_boundary(self):
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 20),
            as_of=at("2026-10-20T12:00:00Z"), display_tz="TZ/Shanghai",
        )
        # B1's East wall Oct 19 23:30 (EDT) == Shanghai Oct 20 11:30.
        self.assertEqual(len(view.sessions), 1)
        b1 = view.sessions[0]
        self.assertIn("2026-10-19T23:30:00", b1.identity_key)
        self.assertEqual(b1.display.wall.isoformat(), "2026-10-20T11:30:00")
        self.assertEqual(b1.display.offset_minutes, 480)
        # A3's rescheduled slot Oct 20 14:00 EDT == Shanghai Oct 21 02:00,
        # so it must not be a Shanghai-Oct-20 row.
        self.assertFalse(any("2026-10-19T10:00:00" in s.identity_key
                             for s in view.sessions))
        full = self.engine.replay(self.dataset, at("2026-10-20T12:00:00Z"))
        a3 = full.trace("SER-A|TZ/East|2026-10-19T10:00:00")
        self.assertEqual(a3.effective_mail_id, "MAIL-1003")

    def test_oct26_same_sequence_conflict_is_undetermined_with_both_mails(self):
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 26),
            as_of=at("2026-10-26T12:00:00Z"), display_tz="TZ/East",
        )
        self.assertEqual(len(view.sessions), 1)
        session = view.sessions[0]
        self.assertEqual(session.status, Status.UNDETERMINED)
        self.assertEqual(set(session.mail_ids), {"MAIL-1005", "MAIL-1006"})
        candidates = {c.mail_id: c for c in session.candidates}
        self.assertEqual(candidates["MAIL-1005"].status, Status.SCHEDULED)
        self.assertEqual(candidates["MAIL-1005"].display.wall.isoformat(),
                         "2026-10-26T15:00:00")
        self.assertEqual(candidates["MAIL-1006"].status, Status.CANCELED)
        self.assertEqual(candidates["MAIL-1006"].display.wall.isoformat(),
                         "2026-10-26T10:00:00")
        self.assertEqual(session.trace.resolution, "ambiguous_same_seq")

    def test_nov1_overlap_early_and_late_flags_change_display(self):
        c_occ = self.engine.occurrences(next(s for s in self.dataset.series
                                             if s.series_id == "SER-C"))[0]
        d_occ = self.engine.occurrences(next(s for s in self.dataset.series
                                             if s.series_id == "SER-D"))[0]
        self.assertEqual(c_occ.original_wall.isoformat(), "2026-11-01T01:30:00")
        self.assertEqual(c_occ.pass_label, "early")
        self.assertEqual(c_occ.start_utc, at("2026-11-01T05:30:00Z"))
        self.assertEqual(d_occ.pass_label, "late")
        self.assertEqual(d_occ.start_utc, at("2026-11-01T06:30:00Z"))

        view = self.engine.day_view(
            self.dataset, date(2026, 11, 1),
            as_of=at("2026-11-01T12:00:00Z"), display_tz="TZ/Shanghai",
        )
        by_series = {s.series_id: s for s in view.sessions}
        self.assertEqual(set(by_series), {"SER-C", "SER-D"})
        self.assertEqual(by_series["SER-C"].display.wall.isoformat(),
                         "2026-11-01T13:30:00")
        self.assertEqual(by_series["SER-D"].display.wall.isoformat(),
                         "2026-11-01T14:30:00")

    def test_seal_timeline_shows_visibility_then_suppression_then_ambiguity(self):
        snaps = self.engine.seal_timeline(self.dataset)
        self.assertEqual([s.seal_id for s in snaps], ["SEAL-1", "SEAL-2", "SEAL-3"])

        def row(snap, identity_suffix):
            return next(r for r in snap.summary_rows()
                        if r["identity"].endswith(identity_suffix))

        a3_suffix = "SER-A|TZ/East|2026-10-19T10:00:00"
        a4_suffix = "SER-A|TZ/East|2026-10-26T10:00:00"

        s1_a3 = row(snaps[0], a3_suffix)
        self.assertEqual(s1_a3["effective_mail_id"], "MAIL-1003")
        self.assertEqual(s1_a3["decisions"]["MAIL-1004"], "not_yet_received")
        # MAIL-1002 targets A2, so it must not appear on A3's decision row.
        self.assertNotIn("MAIL-1002", s1_a3["decisions"])

        s2_a3 = row(snaps[1], a3_suffix)
        self.assertEqual(s2_a3["decisions"]["MAIL-1004"], "stale_lower_sequence")
        self.assertEqual(s2_a3["effective_mail_id"], "MAIL-1003")
        # SER-B main invitation arrives between SEAL-1 and SEAL-2.
        b1_suffix = "SER-B|TZ/East|2026-10-19T23:30:00"
        self.assertEqual(row(snaps[0], b1_suffix)["resolution"], "not_visible")
        self.assertEqual(row(snaps[1], b1_suffix)["effective_mail_id"], "MAIL-2001")

        s3_a4 = row(snaps[2], a4_suffix)
        self.assertEqual(s3_a4["resolution"], "ambiguous_same_seq")
        self.assertEqual(s3_a4["decisions"]["MAIL-1005"],
                         "same_sequence_body_conflict")
        self.assertEqual(s3_a4["decisions"]["MAIL-1006"],
                         "same_sequence_body_conflict")

    def test_all_views_serialize_to_json(self):
        for query, tz, when in [
            (date(2026, 10, 12), "TZ/East", "2026-10-12T15:00:00Z"),
            (date(2026, 10, 19), "TZ/East", "2026-10-19T12:00:00Z"),
            (date(2026, 10, 20), "TZ/East", "2026-10-20T12:00:00Z"),
            (date(2026, 10, 20), "TZ/Shanghai", "2026-10-20T12:00:00Z"),
            (date(2026, 10, 26), "TZ/East", "2026-10-26T12:00:00Z"),
            (date(2026, 11, 1), "TZ/Shanghai", "2026-11-01T12:00:00Z"),
        ]:
            view = self.engine.day_view(self.dataset, query, as_of=at(when),
                                       display_tz=tz)
            text = json.dumps(view.to_dict(), ensure_ascii=False)
            self.assertIn("query_date", text)
            json.dumps(to_jsonable(view), ensure_ascii=False)

    def test_reported_text_explains_stale_withdrawal_for_oct19(self):
        from replay_invites import render_day_view
        view = self.engine.day_view(
            self.dataset, date(2026, 10, 19),
            as_of=at("2026-10-19T12:00:00Z"), display_tz="TZ/East",
        )
        text = render_day_view(view)
        self.assertIn("MAIL-1004", text)
        self.assertIn("MAIL-1003", text)
        self.assertIn("后来收到的旧", text)
        # Chinese report renders the decision label rather than the code.
        self.assertIn("旧序号被压制", text)
        self.assertIn("序号门槛失败", text)


if __name__ == "__main__":
    unittest.main()
