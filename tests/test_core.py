import datetime as dt
import unittest

import helpers  # noqa: F401  (adds the package root to sys.path)
import indexguard as ig
from helpers import D, iso, q4_calendar


class CalendarTests(unittest.TestCase):
    def test_weekdays_includes_adjusted_working_saturday(self):
        cal = q4_calendar()
        self.assertIn(D(2026, 10, 10), cal)
        self.assertEqual(D(2026, 10, 10).weekday(), 5)  # a Saturday
        self.assertNotIn(D(2026, 10, 11), cal)
        self.assertEqual(len(cal), 67)

    def test_span_and_ordering(self):
        cal = q4_calendar()
        self.assertEqual(cal.span, (D(2026, 10, 1), D(2026, 12, 31)))
        days = cal.days
        self.assertEqual(days, tuple(sorted(days)))
        self.assertLess(cal.index_of(D(2026, 10, 10)), cal.index_of(D(2026, 10, 12)))

    def test_next_business_skips_plain_weekend_but_keeps_rest_day(self):
        cal = q4_calendar()
        # Thursday 10-08 -> adjusted Saturday 10-10 is one step away.
        self.assertEqual(cal.next_business(D(2026, 10, 9), 1), D(2026, 10, 10))
        # Friday 10-09 -> Sunday 10-11 is not in the calendar at all.
        self.assertEqual(cal.next_business(D(2026, 10, 10), 1), D(2026, 10, 12))
        self.assertEqual(cal.next_business(D(2026, 10, 4)), D(2026, 10, 5))

    def test_all_days_and_mapping_constructors(self):
        cal = ig.BusinessCalendar.all_days(D(2026, 10, 9), D(2026, 10, 12))
        self.assertEqual(len(cal), 4)
        self.assertIn(D(2026, 10, 11), cal)  # a plain Sunday

        mapped = ig.BusinessCalendar.from_mapping(
            {
                "regular": ["2026-10-09", "2026-10-12"],
                "extra_working_days": ["2026-10-10"],
            }
        )
        self.assertEqual(
            iso(mapped.days), ["2026-10-09", "2026-10-10", "2026-10-12"]
        )

    def test_rejects_empty_and_reversed_calendars(self):
        with self.assertRaises(ig.CalendarError):
            ig.BusinessCalendar([])
        with self.assertRaises(ig.CalendarError):
            ig.BusinessCalendar.weekdays(D(2026, 10, 9), D(2026, 10, 1))
        cal = q4_calendar()
        with self.assertRaises(ig.CalendarError):
            cal.next_business(D(2026, 12, 31), 1)
        with self.assertRaises(ig.CalendarError):
            cal.index_of(D(2026, 10, 11))  # not a business day

    def test_non_dates_rejected(self):
        with self.assertRaises(ig.IndexGuardError):
            ig.BusinessCalendar(["2026-10-09"])


class SourceTests(unittest.TestCase):
    def test_months_quarter_window(self):
        q4 = ig.Months.quarter(2026, 4)
        self.assertTrue(q4.accepts(D(2026, 10, 1)))
        self.assertTrue(q4.accepts(D(2026, 12, 31)))
        self.assertFalse(q4.accepts(D(2026, 9, 30)))
        self.assertFalse(q4.accepts(D(2027, 1, 1)))

        q1 = ig.Months.quarter(2026, 1)
        self.assertTrue(q1.accepts(D(2026, 3, 31)))
        self.assertFalse(q1.accepts(D(2026, 4, 1)))

    def test_between_is_inclusive(self):
        b = ig.Between(D(2026, 10, 5), D(2026, 10, 16))
        self.assertTrue(b.accepts(D(2026, 10, 5)))
        self.assertTrue(b.accepts(D(2026, 10, 16)))
        self.assertFalse(b.accepts(D(2026, 10, 17)))

    def test_weekdays_and_days(self):
        w = ig.Weekdays(5, 6)
        self.assertTrue(w.accepts(D(2026, 10, 10)))
        self.assertFalse(w.accepts(D(2026, 10, 12)))
        days = ig.Days([D(2026, 10, 9), D(2026, 10, 10)])
        self.assertTrue(days.accepts(D(2026, 10, 10)))
        self.assertFalse(days.accepts(D(2026, 10, 12)))

    def test_bad_source_arguments(self):
        with self.assertRaises(ig.BadConstraintError):
            ig.Between(D(2026, 10, 16), D(2026, 10, 5))
        with self.assertRaises(ig.BadConstraintError):
            ig.Weekdays()
        with self.assertRaises(ig.BadConstraintError):
            ig.Weekdays(7)
        with self.assertRaises(ig.BadConstraintError):
            ig.Months.quarter(2026, 5)
        with self.assertRaises(ig.BadConstraintError):
            ig.Months(2026, [13])


class ItemDomainTests(unittest.TestCase):
    def test_item_without_sources_spans_the_calendar(self):
        cal = q4_calendar()
        item = ig.Item("any")
        self.assertEqual(len(item.domain(cal)), len(cal))

    def test_conjunctive_sources(self):
        cal = q4_calendar()
        item = ig.Item("x", (ig.Between(D(2026, 10, 1), D(2026, 10, 31)),
                             ig.Weekdays(0, 1, 2, 3, 4)))
        got = [cal.date_at(i) for i in item.domain(cal)]
        self.assertTrue(all(d.weekday() < 5 for d in got))
        self.assertTrue(all(d.month == 10 for d in got))
        self.assertNotIn(D(2026, 10, 10), got)

    def test_duplicate_item_ids_rejected(self):
        with self.assertRaises(ig.BadConstraintError):
            ig.Schema("s", (ig.Item("a"), ig.Item("a")))

    def test_link_and_order_validation(self):
        with self.assertRaises(ig.BadConstraintError):
            ig.Link("only-one")
        with self.assertRaises(ig.BadConstraintError):
            ig.Order("a", "a")


if __name__ == "__main__":
    unittest.main()
