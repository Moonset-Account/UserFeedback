"""Boundary and interleaving cases.

These target the parts that are easy to get wrong:

* a quarter boundary (sealed period vs range straddling it),
* an adjusted working day interleaved with a long weekend,
* the minimality contract of a critical set (verify every drop, and verify a
  smaller set really does stop being unique),
* unsatisfiability surfacing rather than silently returning "no candidates".
"""

import datetime as dt
import itertools
import unittest

import helpers  # noqa: F401
import indexguard as ig
from helpers import D, iso, q4_calendar


class QuarterBoundaryTests(unittest.TestCase):
    def test_range_straddling_quarter_is_clipped_by_quarter(self):
        cal = q4_calendar()
        # Range starts in September; the sealed quarter can only show Q4.
        item = ig.Item(
            "x",
            (ig.Between(D(2026, 9, 20), D(2026, 10, 5)), ig.Months.quarter(2026, 4)),
        )
        got = [cal.date_at(i) for i in item.domain(cal)]
        self.assertEqual(iso(got), ["2026-10-01", "2026-10-02", "2026-10-05"])

    def test_quarter_cannot_reach_into_next_quarter(self):
        # A calendar that spans the Q3/Q4 boundary.
        cal = ig.BusinessCalendar.weekdays(D(2026, 9, 28), D(2026, 10, 2))
        q3 = ig.Item("x", (ig.Months.quarter(2026, 3),))
        q4 = ig.Item("y", (ig.Months.quarter(2026, 4),))
        self.assertEqual(iso([cal.date_at(i) for i in q3.domain(cal)]),
                         ["2026-09-28", "2026-09-29", "2026-09-30"])
        self.assertEqual(iso([cal.date_at(i) for i in q4.domain(cal)]),
                         ["2026-10-01", "2026-10-02"])

    def test_year_boundary_does_not_leak(self):
        cal = ig.BusinessCalendar.weekdays(D(2026, 12, 28), D(2027, 1, 8))
        item = ig.Item("x", (ig.Months.quarter(2026, 4), ig.Between(D(2026, 12, 1), D(2027, 1, 31))))
        got = [cal.date_at(i) for i in item.domain(cal)]
        self.assertEqual(iso(got), ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"])


class RestDayInterleavingTests(unittest.TestCase):
    def test_rest_day_sits_between_friday_and_monday(self):
        cal = q4_calendar()
        window = ig.Between(D(2026, 10, 9), D(2026, 10, 12))
        got = [cal.date_at(i) for i in ig.Item("x", (window,)).domain(cal)]
        self.assertEqual(iso(got), ["2026-10-09", "2026-10-10", "2026-10-12"])

    def test_order_can_pick_the_rest_day_only(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9)]),))
        b = ig.Item("b", (ig.Between(D(2026, 10, 9), D(2026, 10, 12)),))
        c = ig.Item("c", (ig.Days([D(2026, 10, 12)]),))
        schema = ig.Schema("s", (a, b, c), orders=(ig.Order("a", "b"), ig.Order("b", "c")))
        ev = ig.evaluate(schema, cal)
        self.assertEqual(iso(ev.items["b"].candidates), ["2026-10-10"])

    def test_rest_day_not_usable_when_calendar_omits_it(self):
        plain = ig.BusinessCalendar.weekdays(D(2026, 10, 1), D(2026, 12, 31))
        item = ig.Item("x", (ig.Between(D(2026, 10, 9), D(2026, 10, 12)),))
        got = [plain.date_at(i) for i in item.domain(plain)]
        self.assertEqual(iso(got), ["2026-10-09", "2026-10-12"])


class CriticalSetMinimalityTests(unittest.TestCase):
    def make(self):
        cal = q4_calendar()
        # a: 3 days; b shares only 10-10 and 10-12 with a;
        # c (an order target) is broad enough that it never binds.
        items = (
            ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10), D(2026, 10, 12)]),)),
            ig.Item("b", (ig.Days([D(2026, 10, 10), D(2026, 10, 12)]),)),
            ig.Item("c", (ig.Days([D(2026, 10, 12)]),)),
        )
        # a,b share a day; a must be earlier than c=10-12, forcing a=b=10-10.
        schema = ig.Schema("s", items, links=(ig.Link("a", "b"),),
                           orders=(ig.Order("a", "c"),))
        return cal, schema

    def test_set_is_unique_and_every_drop_breaks_it(self):
        cal, schema = self.make()
        cs = ig.find_critical_set(schema, cal, "a")
        self.assertTrue(cs.verified)
        self.assertEqual(set(cs.item_ids), {"a", "b", "c"})
        for check in cs.removals:
            if check.item_id == "a":
                continue
            self.assertFalse(check.still_unique)

    def test_brute_force_confirms_no_smaller_support_exists(self):
        cal, schema = self.make()
        cs = ig.find_critical_set(schema, cal, "a")
        target = "a"
        others = [i for i in schema.ids() if i != target]
        for size in range(0, len(others)):
            for combo in itertools.combinations(others, size):
                keep = set(combo) | {target}
                ev = ig.evaluate(schema.subset(keep), cal)
                unique = ev.satisfiable and len(ev.items[target].candidates) == 1
                self.assertFalse(unique, f"{keep} already pins the day")

    def test_unsatisfiable_remainder_counts_as_not_unique(self):
        cal, schema = self.make()
        cs = ig.find_critical_set(schema, cal, "a")
        self.assertTrue(cs.verified)
        # Dropping any single member breaks uniqueness; the note carries the count.
        for r in cs.removals:
            if r.item_id == "a":
                continue
            self.assertFalse(r.still_unique)
            self.assertIn("candidate", r.note)


class UnsatPropagationTests(unittest.TestCase):
    def test_link_to_empty_domain_item_is_unsat(self):
        cal = q4_calendar()
        schema = ig.Schema(
            "s",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 9)]),)),
                ig.Item("b", (ig.Days([]),)),  # empty retained set
            ),
            links=(ig.Link("a", "b"),),
        )
        ev = ig.evaluate(schema, cal)
        self.assertFalse(ev.satisfiable)
        self.assertIn("no business day", ev.reason)

    def test_item_outside_calendar_is_unsat(self):
        cal = q4_calendar()  # Q4 only
        schema = ig.Schema("s", (ig.Item("a", (ig.Days([D(2027, 1, 4)]),)),))
        ev = ig.evaluate(schema, cal)
        self.assertFalse(ev.satisfiable)

    def test_review_reports_unsat_instead_of_empty_lists(self):
        cal = q4_calendar()
        published = ig.Schema(
            "p",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 9)]),)),
                ig.Item("b", (ig.Days([D(2026, 10, 12)]),)),
            ),
            links=(ig.Link("a", "b"),),
        )
        rep = ig.review(published, None, cal)
        self.assertFalse(rep.after.satisfiable)
        self.assertIsNotNone(rep.after.unsatisfiable_note())
        self.assertEqual(rep.newly_unique, ())
        self.assertTrue(rep.unsat_notes())


if __name__ == "__main__":
    unittest.main()
