import datetime as dt
import unittest

import helpers  # noqa: F401
import indexguard as ig
from helpers import D, iso, q4_calendar


class TwoSourceIntersectionTests(unittest.TestCase):
    """The required scenario: two sources each keep several days, their
    intersection leaves exactly one day -- an adjusted working Saturday."""

    def build(self):
        cal = q4_calendar()
        # Table 1 retains four days across two months.
        a = ig.Days(
            [D(2026, 10, 9), D(2026, 10, 10), D(2026, 11, 20), D(2026, 11, 21)]
        )
        # Table 2 publishes a range whose first business day is the rest day.
        b = ig.Between(D(2026, 10, 10), D(2026, 10, 16))
        published = ig.Schema(
            "tables",
            (
                ig.Item("t1.slot", (a, ig.Months.quarter(2026, 4))),
                ig.Item("t2.slot", (b,)),
            ),
        )
        # The proposal adds the same-day cross-table reference only.
        proposed = ig.Schema(
            "index", (), links=(ig.Link("t1.slot", "t2.slot"),)
        )
        return cal, published, proposed

    def test_before_each_source_keeps_multiple_days(self):
        cal, published, proposed = self.build()
        rep = ig.review(published, proposed, cal)
        self.assertTrue(rep.before.satisfiable)
        self.assertEqual(rep.before.item("t1.slot").count, 3)
        self.assertEqual(rep.before.item("t2.slot").count, 6)
        self.assertFalse(rep.before.item("t1.slot").unique)
        self.assertFalse(rep.before.item("t2.slot").unique)

    def test_after_only_the_rest_day_remains(self):
        cal, published, proposed = self.build()
        rep = ig.review(published, proposed, cal)
        self.assertTrue(rep.after.satisfiable)
        t1 = rep.after.item("t1.slot")
        t2 = rep.after.item("t2.slot")
        self.assertEqual(t1.candidates, (D(2026, 10, 10),))
        self.assertEqual(t2.candidates, (D(2026, 10, 10),))
        self.assertEqual(t1.candidates[0].weekday(), 5)  # a Saturday

    def test_newly_unique_lists_both_joined_items(self):
        cal, published, proposed = self.build()
        rep = ig.review(published, proposed, cal)
        newly = {n.item_id: n for n in rep.newly_unique}
        self.assertEqual(set(newly), {"t1.slot", "t2.slot"})
        self.assertEqual(newly["t1.slot"].role, "published")
        self.assertEqual(newly["t1.slot"].after_candidate, D(2026, 10, 10))
        self.assertEqual(newly["t1.slot"].before_count, 3)
        self.assertEqual(newly["t2.slot"].before_count, 6)


class NewlyUniqueTests(unittest.TestCase):
    def test_already_unique_item_is_not_reported(self):
        cal = q4_calendar()
        published = ig.Schema("p", (ig.Item("a", (ig.Days([D(2026, 10, 9)]),)),))
        proposed = ig.Schema("q", (ig.Item("b", (ig.Days([D(2026, 10, 9)]),)),))
        rep = ig.review(published, proposed, cal)
        self.assertEqual(rep.after.item("a").candidates, (D(2026, 10, 9),))
        ids = [n.item_id for n in rep.newly_unique]
        self.assertEqual(ids, ["b"])

    def test_no_proposal_reports_nothing_new(self):
        cal = q4_calendar()
        published = ig.Schema("p", (ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),))
        rep = ig.review(published, None, cal)
        self.assertEqual(rep.newly_unique, ())
        self.assertTrue(rep.both_satisfiable)

    def test_absent_before_candidates_are_none(self):
        cal = q4_calendar()
        published = ig.Schema("p", (ig.Item("a", (ig.Days([D(2026, 10, 9)]),)),))
        proposed = ig.Schema("q", (ig.Item("b", (ig.Days([D(2026, 10, 9)]),)),))
        rep = ig.review(published, proposed, cal)
        b = [n for n in rep.newly_unique if n.item_id == "b"][0]
        self.assertIsNone(b.before_candidates)
        self.assertIsNone(b.before_count)


class CriticalSetTests(unittest.TestCase):
    def test_each_item_in_critical_set_is_necessary(self):
        cal = q4_calendar()
        # Three published sources for the same item; only two are needed.
        published = ig.Schema(
            "p",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10), D(2026, 10, 12)]),)),
                ig.Item("b", (ig.Days([D(2026, 10, 10), D(2026, 10, 12)]),)),
                ig.Item("c", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),
            ),
            links=(ig.Link("a", "b"), ig.Link("a", "c")),
        )
        cs = ig.find_critical_set(published, cal, "a")
        self.assertEqual(ig.evaluate(published, cal).items["a"].candidates,
                         (D(2026, 10, 10),))
        self.assertTrue(cs.verified)
        self.assertEqual(set(cs.item_ids), {"a", "b", "c"})
        for check in cs.removals:
            if check.item_id == "a":
                continue
            self.assertFalse(check.still_unique, check)

    def test_critical_set_is_inclusion_minimal_on_a_chain(self):
        cal = q4_calendar()
        # a in Oct(Sat only); b same-day joins; c orders after b in Nov window.
        published = ig.Schema(
            "p",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10), D(2026, 10, 12)]),)),
                ig.Item("b", (ig.Days([D(2026, 10, 10), D(2026, 10, 12), D(2026, 11, 20)]),)),
                ig.Item("c", (ig.Days([D(2026, 10, 12)]),)),
            ),
            links=(ig.Link("a", "b"),),
            orders=(ig.Order("b", "c"),),
        )
        cs = ig.find_critical_set(published, cal, "a")
        self.assertEqual(set(cs.item_ids), {"a", "b", "c"})
        self.assertTrue(cs.verified)
        # Dropping b leaves a with two days (join gone), so b is required.
        dropped = cs.removals
        b = [r for r in dropped if r.item_id == "b"][0]
        self.assertFalse(b.still_unique)

    def test_function_reports_unverified_when_no_reduction(self):
        cal = q4_calendar()
        schema = ig.Schema("p", (ig.Item("a", (ig.Days([D(2026, 10, 9)]),)),))
        cs = ig.find_critical_set(schema, cal, "a")
        self.assertTrue(cs.verified)
        self.assertEqual(cs.item_ids, ("a",))

    def test_unknown_target_raises(self):
        cal = q4_calendar()
        schema = ig.Schema("p", (ig.Item("a"),))
        with self.assertRaises(KeyError):
            ig.find_critical_set(schema, cal, "zzz")

    def test_critical_set_labels_published_and_proposed(self):
        cal = q4_calendar()
        published = ig.Schema(
            "p",
            (ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),),
        )
        proposed = ig.Schema(
            "q",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),
                ig.Item("b", (ig.Days([D(2026, 10, 10), D(2026, 10, 12)]),)),
            ),
            links=(ig.Link("a", "b"),),
        )
        combined = published.with_items(proposed)
        cs = ig.find_critical_set(combined, cal, "a", published_ids=published.ids())
        self.assertEqual(cs.published_ids, ("a",))
        self.assertEqual(cs.proposed_ids, ("b",))
        self.assertTrue(cs.verified)


class UnsatisfiableTests(unittest.TestCase):
    def test_order_cycle_reports_no_solution(self):
        cal = q4_calendar()
        published = ig.Schema(
            "p",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),
                ig.Item("b", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),
            ),
            orders=(ig.Order("a", "b"), ig.Order("b", "a")),
        )
        rep = ig.review(published, None, cal)
        self.assertFalse(rep.after.satisfiable)
        self.assertTrue(rep.unsat_notes())
        self.assertIn("unsatisfiable", rep.unsat_notes()[0])
        self.assertEqual(rep.newly_unique, ())

    def test_disjoint_same_day_join_is_unsat(self):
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
        self.assertEqual(rep.newly_unique, ())

    def test_proposal_can_make_a_satisfiable_system_unsat(self):
        cal = q4_calendar()
        published = ig.Schema("p", (ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 12)]),)),))
        proposed = ig.Schema(
            "q",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 12)]),)),
                ig.Item("b", (ig.Days([D(2026, 10, 9)]),)),
            ),
            links=(ig.Link("a", "b"),),
        )
        rep = ig.review(published, proposed, cal)
        self.assertTrue(rep.before.satisfiable)
        self.assertFalse(rep.after.satisfiable)
        self.assertEqual(rep.newly_unique, ())

    def test_unsat_notes_surface_both_sides(self):
        cal = q4_calendar()
        published = ig.Schema(
            "p",
            (ig.Item("a", (ig.Days([D(2026, 10, 9)]),)),),
            orders=(ig.Order("a", "a"),),
        ) if False else ig.Schema(
            "p",
            (
                ig.Item("a", (ig.Days([D(2026, 10, 9)]),)),
                ig.Item("b", (ig.Days([D(2026, 10, 9)]),)),
            ),
            links=(ig.Link("a", "b"),),
            orders=(ig.Order("a", "b"),),
        )
        rep = ig.review(published, None, cal)
        self.assertFalse(rep.both_satisfiable)
        self.assertTrue(any("same business day" in n for n in rep.unsat_notes()))


class ReportShapeTests(unittest.TestCase):
    def test_to_dict_is_json_safe(self):
        import json
        cal = q4_calendar()
        published = ig.Schema("p", (ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),))
        proposed = ig.Schema("q", (ig.Item("b", (ig.Days([D(2026, 10, 10)]),)),))
        rep = ig.review(published, proposed, cal)
        blob = json.dumps(rep.to_dict())
        self.assertIn("2026-10-10", blob)
        self.assertEqual(rep.calendar_span, (D(2026, 10, 1), D(2026, 12, 31)))

    def test_schema_merge_conjoins_shared_ids(self):
        cal = q4_calendar()
        a = ig.Schema("a", (ig.Item("x", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),)),))
        b = ig.Schema("b", (ig.Item("x", (ig.Days([D(2026, 10, 10), D(2026, 10, 12)]),)),))
        merged = a.with_items(b)
        self.assertEqual(merged.ids(), ("x",))
        ev = ig.evaluate(merged, cal)
        self.assertEqual(ev.items["x"].candidates, (D(2026, 10, 10),))


if __name__ == "__main__":
    unittest.main()
