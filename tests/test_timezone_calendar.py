"""Cross-timezone date bounds, weekend shifts and DST edges.

The spec calls out *跨时区的日期上界* (a civil date bound crossing a timezone),
*周末临时工作日* (a weekend declared a temporary working day) and DST.  A
``hold_through`` date is always a *civil* date in the issuing institution's zone;
which instant that maps to depends on the zone, the calendar, and the UTC offset
in effect on that date.

Rule implemented: the item may move at 00:00 local of the first *working* day
strictly after the ``hold_through`` date.  A closed day pushes that later; a
declared temporary working day pulls it earlier.
"""

from __future__ import annotations

import unittest

import support
from support import D, I

from preservation import (
    STATUS_PRESERVED,
    Calendar,
    Corpus,
    Directive,
    Document,
    Engine,
    Institution,
)


def engine_for(tz, calendar, directives, item="DOC"):
    inst = Institution("ORG", tz, calendar)
    docs = {item: Document(item, "ORG")}
    return Engine(Corpus(docs, {"ORG": inst}, directives))


def hold(through):
    return Directive(
        "H", "preserve", "DOC",
        effective_at=I("2026-01-01T00:00:00+08:00"),
        hold_through=through,
    )


class TimezoneBoundTest(unittest.TestCase):
    def test_civil_date_is_end_of_local_day(self):
        # Shanghai (+08:00): end of Thu 2026-01-15 local is 2026-01-15T16:00Z,
        # and the next day (Fri) is a working day.
        engine = engine_for("Asia/Shanghai", Calendar("C"), [hold(D("2026-01-15"))])
        v = engine.verdict("DOC", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-01-15T16:00:00Z"))

    def test_same_civil_date_means_different_instants_in_other_zone(self):
        # New York (-05:00 in January): end of Thu 2026-01-15 local is
        # 2026-01-16T05:00Z — nine hours later than Shanghai.
        engine = engine_for("America/New_York", Calendar("C"), [hold(D("2026-01-15"))])
        v = engine.verdict("DOC", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-01-16T05:00:00Z"))

    def test_dst_offset_is_used_for_the_bound_date(self):
        # US DST starts Sun 2026-03-08.  A bound on Thu 2026-03-05 ends on
        # Fri 06 00:00 EST (-05:00); a bound on Mon 2026-03-09 ends on
        # Tue 10 00:00 EDT (-04:00).  Same wall-clock hour, different instant.
        before = engine_for("America/New_York", Calendar("C"), [hold(D("2026-03-05"))])
        self.assertEqual(
            before.verdict("DOC", I("2026-03-01T00:00:00+00:00")).earliest_transfer,
            I("2026-03-06T05:00:00Z"),
        )
        after = engine_for("America/New_York", Calendar("C"), [hold(D("2026-03-09"))])
        self.assertEqual(
            after.verdict("DOC", I("2026-03-01T00:00:00+00:00")).earliest_transfer,
            I("2026-03-10T04:00:00Z"),
        )

    def test_recomputation_gives_the_same_instant_months_later(self):
        # The bound is re-derived from the zone name each time, never cached as
        # a fixed offset, so two observations (both while held) agree exactly.
        engine = engine_for("Europe/Berlin", Calendar("C"), [hold(D("2026-03-10"))])
        v_early = engine.verdict("DOC", I("2026-03-01T00:00:00+00:00"))
        v_late = engine.verdict("DOC", I("2026-03-05T00:00:00+00:00"))
        self.assertEqual(v_early.earliest_transfer, v_late.earliest_transfer)
        # Berlin is still +01:00 on 2026-03-10 (EU DST starts 2026-03-29).
        self.assertEqual(v_early.earliest_transfer, I("2026-03-10T23:00:00Z"))


class CalendarShiftTest(unittest.TestCase):
    def test_weekend_shifts_floor_forward(self):
        # hold_through Fri 2026-01-16; Sat/Sun are weekend -> Mon 19 00:00 +08.
        engine = engine_for("Asia/Shanghai", Calendar("C"), [hold(D("2026-01-16"))])
        v = engine.verdict("DOC", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-01-18T16:00:00Z"))

    def test_holiday_after_the_bound_shifts_further(self):
        # hold_through Fri 16; Sat/Sun weekend; Mon 19 a holiday -> Tue 20.
        cal = Calendar("C", holidays=[D("2026-01-19")])
        engine = engine_for("Asia/Shanghai", cal, [hold(D("2026-01-16"))])
        v = engine.verdict("DOC", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-01-19T16:00:00Z"))  # Tue 20 00:00 +08

    def test_weekend_makeup_workday_pulls_floor_earlier(self):
        # hold_through Fri 16; Saturday 17 is a declared makeup working day, so
        # the item is free Sat 00:00 local instead of after the weekend.
        cal = Calendar("C", makeup_workdays=[D("2026-01-17")])
        engine = engine_for("Asia/Shanghai", cal, [hold(D("2026-01-16"))])
        v = engine.verdict("DOC", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-01-16T16:00:00Z"))  # Sat 17 00:00 +08

    def test_extra_closure_extends_floor(self):
        cal = Calendar("C", extra_closures=[D("2026-01-19")])  # Monday closed
        engine = engine_for("Asia/Shanghai", cal, [hold(D("2026-01-16"))])
        v = engine.verdict("DOC", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-01-19T16:00:00Z"))  # Tue 20 00:00 +08

    def test_hold_until_is_absolute_and_ignores_calendar(self):
        directive = Directive(
            "H", "preserve", "DOC",
            effective_at=I("2026-01-01T00:00:00+08:00"),
            hold_until=I("2026-01-17T03:30:00Z"),
        )
        engine = engine_for("Asia/Shanghai", Calendar("C", holidays=[D("2026-01-17")]), [directive])
        v = engine.verdict("DOC", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-01-17T03:30:00Z"))

    def test_two_jurisdictions_combine_keeping_the_latest_instant(self):
        sh = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        ny = Institution("NY", "America/New_York", Calendar("NY", holidays=[D("2026-01-19")]))
        docs = {
            "A": Document("A", "SH"),
            "C": Document("C", "NY", copied_from="A",
                          copy_established_at=I("2026-01-02T00:00:00+08:00")),
        }
        directives = [
            # Shanghai hold ends after Fri 16 -> Mon 19 00:00 +08 = 01-18T16:00Z
            Directive("HA", "preserve", "A",
                      effective_at=I("2026-01-01T00:00:00+08:00"),
                      hold_through=D("2026-01-16")),
            # NY override of the same hold pushes it past NY's Monday holiday:
            # Tue 20 00:00 EST = 01-20T05:00Z, which is later and therefore wins.
            Directive("HB-C", "extend", "A", accessor="C", issuer="NY", target="HA",
                      effective_at=I("2026-01-02T00:00:00-05:00"),
                      hold_through=D("2026-01-16")),
        ]
        engine = Engine(Corpus(docs, {"SH": sh, "NY": ny}, directives))
        v = engine.verdict("C", I("2026-01-05T00:00:00+00:00"))
        self.assertEqual(v.status, STATUS_PRESERVED)
        self.assertEqual(v.earliest_transfer, I("2026-01-20T05:00:00Z"))


if __name__ == "__main__":
    unittest.main()
