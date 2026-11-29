import unittest

from _helpers import ArchiveTestCase, book, manifest, page, receipt

from receipt_archive import check_manifest


class MidnightWindowTests(ArchiveTestCase):
    def test_crossing_midnight_uses_registration_locale(self):
        """22:00 -> 02:00 is a 4-hour span in the paper's own locale."""

        data = manifest(
            [book("A", [page("1", ["x"])])],
            [receipt("R", ["x"], "2026-11-30 22:00", "2026-12-01 02:00")],
            confirmed_receipts={"R": "2026-12-01T01:30:00+08:00"},
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R"), ("A:1",))

    def test_end_before_start_means_next_local_day(self):
        data = manifest(
            [book("A", [page("1", ["x"])])],
            [receipt("R", ["x"], "2026-11-30 22:00", "02:00")],
            confirmed_receipts={"R": "2026-12-01T01:00:00+08:00"},
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)

        archive = self.build(data)
        window = archive.receipts["R"].window
        self.assertEqual(window.duration.total_seconds(), 4 * 3600)
        self.assertTrue(window.crossed_midnight)
        # A bare clock reading borrows the start's date, so the end lands on
        # 2026-12-01 02:00 local.
        self.assertEqual(window.end_local.isoformat(), "2026-12-01T02:00:00")
        # The same clock reading several days later is far outside the span.
        from datetime import timedelta

        self.assertFalse(window.contains(window.start_utc + timedelta(days=2)))

    def test_locale_changes_the_verdict(self):
        """A fixed instant sits inside a Shanghai span but outside a UTC one."""

        common = dict(
            books=[book("A", [page("1", ["x"])], default_locale="Asia/Shanghai")],
            receipts=[receipt("R", ["x"], "2026-11-30 22:00", "2026-12-01 02:00")],
            confirmed_receipts={"R": "2026-11-30T16:00:00+00:00"},
        )
        shanghai = self.build(common)
        self.assertTrue(shanghai.receipts["R"].window.contains(
            __import__("datetime").datetime.fromisoformat("2026-11-30T16:00:00+00:00")
        ))

        # Repoint the same wall-clock window at UTC: 16:00Z is now past 02:00Z.
        utc_receipt = receipt(
            "R", ["x"], "2026-11-30 22:00", "2026-12-01 02:00", locale="UTC"
        )
        utc_data = manifest(
            [book("A", [page("1", ["x"])], default_locale="UTC")],
            [utc_receipt],
            confirmed_receipts={"R": "2026-11-30T16:00:00+00:00"},
        )
        report = check_manifest(utc_data)
        self.assertFalse(report.feasible)
        self.assertEqual(report.failed_receipts(), ("R",))

    def test_equal_bounds_mean_a_full_day_and_bad_text_rejected(self):
        from receipt_archive import ParseError

        same = manifest(
            [book("A", [page("1", ["x"])])],
            [receipt("R", ["x"], "2026-01-01 10:00", "2026-01-01 10:00")],
        )
        # Equal readings denote a full local day, so this is legal, not zero.
        window = self.build(same).receipts["R"].window
        self.assertEqual(window.duration.total_seconds(), 24 * 3600)

        with self.assertRaises(ParseError):
            self.build(
                manifest(
                    [book("A", [page("1", ["x"])])],
                    [receipt("R", ["x"], "2026-01-01 10:00", "not-a-time")],
                )
            )

    def test_offset_style_locale(self):
        data = manifest(
            [book("A", [page("1", ["x"])], default_locale="+08:00")],
            [receipt("R", ["x"], "2026-11-30 22:00", "2026-12-01 02:00", locale="+08:00")],
            confirmed_receipts={"R": "2026-11-30T23:30:00+08:00"},
        )
        self.assertTrue(check_manifest(data).feasible)

    def test_dst_transition_is_real_time_not_clock_time(self):
        """New York falls back at 2026-11-01 02:00: a 22:00->02:00 span is 5h."""

        data = manifest(
            [book("A", [page("1", ["x"])], default_locale="America/New_York")],
            [
                receipt(
                    "R",
                    ["x"],
                    "2026-10-31 22:00",
                    "2026-11-01 02:00",
                    locale="America/New_York",
                )
            ],
        )
        window = self.build(data).receipts["R"].window
        self.assertEqual(window.duration.total_seconds(), 5 * 3600)
        self.assertTrue(window.crossed_midnight)

    def test_offset_bound_rejected(self):
        from receipt_archive import ParseError

        with self.assertRaises(ParseError):
            self.build(
                manifest(
                    [book("A", [page("1", ["x"])])],
                    [receipt("R", ["x"], "2026-11-30T22:00+08:00", "2026-12-01 02:00")],
                )
            )


if __name__ == "__main__":
    unittest.main()
