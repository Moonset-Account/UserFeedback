import datetime as dt
import unittest

import helpers  # noqa: F401
import indexguard as ig
from helpers import D, iso, q4_calendar


def cand(ev, item_id):
    return iso(ev.items[item_id].candidates)


class LinkTests(unittest.TestCase):
    def test_same_day_join_intersects_domains(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10), D(2026, 11, 20)]),))
        b = ig.Item("b", (ig.Between(D(2026, 10, 5), D(2026, 10, 16)),))
        schema = ig.Schema("joined", (a, b), links=(ig.Link("a", "b"),))
        ev = ig.evaluate(schema, cal)
        self.assertTrue(ev.satisfiable)
        self.assertEqual(cand(ev, "a"), ["2026-10-09", "2026-10-10"])
        self.assertEqual(cand(ev, "a"), cand(ev, "b"))
        self.assertEqual(len(ev.groups), 1)

    def test_link_of_three_items(self):
        cal = q4_calendar()
        items = tuple(
            ig.Item(f"i{n}", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
            for n in range(3)
        )
        schema = ig.Schema("triple", items, links=(ig.Link("i0", "i1", "i2"),))
        ev = ig.evaluate(schema, cal)
        self.assertEqual(len(ev.groups), 1)
        self.assertEqual(len(ev.items["i2"].candidates), 2)

    def test_link_to_missing_item_is_ignored(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9)]),))
        schema = ig.Schema("s", (a,), links=(ig.Link("a", "ghost"),))
        ev = ig.evaluate(schema, cal)
        self.assertTrue(ev.satisfiable)
        self.assertEqual(cand(ev, "a"), ["2026-10-09"])

    def test_link_with_disjoint_domains_is_unsat(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 12)]),))
        schema = ig.Schema("s", (a, b), links=(ig.Link("a", "b"),))
        ev = ig.evaluate(schema, cal)
        self.assertFalse(ev.satisfiable)
        self.assertIn("no business day", ev.reason)


class OrderTests(unittest.TestCase):
    def test_strict_order_shrinks_the_later_item(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        schema = ig.Schema("s", (a, b), orders=(ig.Order("a", "b"),))
        ev = ig.evaluate(schema, cal)
        self.assertEqual(cand(ev, "a"), ["2026-10-09"])
        self.assertEqual(cand(ev, "b"), ["2026-10-10"])

    def test_order_uses_business_day_order_not_calendar_days(self):
        # 10-09 (Fri) < 10-10 (adjusted Sat) < 10-12 (Mon).
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 10)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 9), D(2026, 10, 12)]),))
        schema = ig.Schema("s", (a, b), orders=(ig.Order("b", "a"),))
        ev = ig.evaluate(schema, cal)
        self.assertEqual(cand(ev, "b"), ["2026-10-09"])
        self.assertEqual(cand(ev, "a"), ["2026-10-10"])

    def test_order_cycle_is_unsat(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        schema = ig.Schema("s", (a, b), orders=(ig.Order("a", "b"), ig.Order("b", "a")))
        ev = ig.evaluate(schema, cal)
        self.assertFalse(ev.satisfiable)
        self.assertIn("cannot be satisfied", ev.reason)

    def test_order_conflicting_with_link_is_unsat(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 9)]),))
        schema = ig.Schema("s", (a, b), links=(ig.Link("a", "b"),), orders=(ig.Order("a", "b"),))
        ev = ig.evaluate(schema, cal)
        self.assertFalse(ev.satisfiable)
        self.assertIn("same business day", ev.reason)

    def test_order_makes_all_days_impossible(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 12, 31)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 9)]),))
        schema = ig.Schema("s", (a, b), orders=(ig.Order("a", "b"),))
        ev = ig.evaluate(schema, cal)
        self.assertFalse(ev.satisfiable)

    def test_order_keeps_earliest_feasible_values(self):
        cal = q4_calendar()
        # Both items share [Oct 1 .. Oct 9]; a must strictly precede b.
        window = ig.Between(D(2026, 10, 1), D(2026, 10, 9))
        a = ig.Item("a", (window,))
        b = ig.Item("b", (window,))
        schema = ig.Schema("s", (a, b), orders=(ig.Order("a", "b"),))
        ev = ig.evaluate(schema, cal)
        # Candidates are values with *some* completion, not the greedy witness.
        self.assertEqual(cand(ev, "a"), ["2026-10-01", "2026-10-02", "2026-10-05",
                                         "2026-10-06", "2026-10-07", "2026-10-08"])
        self.assertEqual(cand(ev, "b"), ["2026-10-02", "2026-10-05", "2026-10-06",
                                         "2026-10-07", "2026-10-08", "2026-10-09"])
        self.assertTrue(ev.satisfiable)


class TransitiveClosureTests(unittest.TestCase):
    def test_subset_drops_dangling_orders(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        schema = ig.Schema("s", (a, b), orders=(ig.Order("a", "b"),))
        only_b = schema.subset(["b"])
        ev = ig.evaluate(only_b, cal)
        self.assertEqual(len(ev.items["b"].candidates), 2)

    def test_subset_keeps_internal_orders(self):
        cal = q4_calendar()
        a = ig.Item("a", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        b = ig.Item("b", (ig.Days([D(2026, 10, 9), D(2026, 10, 10)]),))
        schema = ig.Schema("s", (a, b), orders=(ig.Order("a", "b"),))
        only_a = schema.subset(["a"])
        ev = ig.evaluate(only_a, cal)
        self.assertEqual(len(ev.items["a"].candidates), 2)


if __name__ == "__main__":
    unittest.main()
