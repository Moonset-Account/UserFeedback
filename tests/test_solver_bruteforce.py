"""Cross-check the constraint solver against brute-force enumeration.

The solver projects each item's candidates using a greedy earliest-value
witness.  For small systems we can enumerate every assignment instead, so these
tests catch any subtle mistake in the projection or the link/order handling.
"""

import datetime as dt
import itertools
import random
import unittest

import helpers  # noqa: F401
import indexguard as ig
from helpers import D


def brute_force(schema, calendar):
    """Return (satisfiable, {item_id: set of feasible indices})."""
    ids = schema.ids()
    domains = {i: list(schema.by_id(i).domain(calendar)) for i in ids}
    feasible = {i: set() for i in ids}
    any_solution = False
    for combo in itertools.product(*(domains[i] for i in ids)):
        assign = dict(zip(ids, combo))
        ok = True
        for link in schema.links:
            present = [i for i in link.item_ids if i in assign]
            if len({assign[i] for i in present}) > 1:
                ok = False
                break
        if ok:
            for o in schema.orders:
                if o.first in assign and o.second in assign:
                    if not assign[o.first] < assign[o.second]:
                        ok = False
                        break
        if ok:
            any_solution = True
            for i in ids:
                feasible[i].add(assign[i])
    return any_solution, feasible


class BruteForceAgreementTests(unittest.TestCase):
    def random_schema(self, rng, n_items):
        cal = ig.BusinessCalendar.weekdays(D(2026, 10, 1), D(2026, 10, 20))
        n = len(cal)
        items = []
        for k in range(n_items):
            picks = sorted(rng.sample(range(n), rng.randint(1, 4)))
            items.append(ig.Item(f"i{k}", (ig.Days([cal.date_at(p) for p in picks]),)))
        links = []
        orders = []
        # At most one link and one order, to keep the enumeration tractable.
        if n_items >= 2 and rng.random() < 0.5:
            a, b = rng.sample(range(n_items), 2)
            links.append(ig.Link(f"i{a}", f"i{b}"))
        if n_items >= 2 and rng.random() < 0.5:
            a, b = rng.sample(range(n_items), 2)
            orders.append(ig.Order(f"i{a}", f"i{b}"))
        return cal, ig.Schema("rand", tuple(items), tuple(links), tuple(orders))

    def test_random_systems_match_enumeration(self):
        rng = random.Random(20261130)
        for trial in range(300):
            cal, schema = self.random_schema(rng, rng.randint(1, 4))
            expected_sat, expected = brute_force(schema, cal)
            got = ig.evaluate(schema, cal)
            self.assertEqual(got.satisfiable, expected_sat, f"trial {trial}: {schema}")
            if not expected_sat:
                continue
            for item_id in schema.ids():
                got_idx = {cal.index_of(d) for d in got.items[item_id].candidates}
                self.assertEqual(
                    got_idx,
                    expected[item_id],
                    f"trial {trial}: item {item_id} of {schema}",
                )

    def test_random_chains_match_enumeration(self):
        rng = random.Random(7)
        for trial in range(120):
            cal = ig.BusinessCalendar.weekdays(D(2026, 10, 1), D(2026, 10, 12))
            n = len(cal)
            n_items = rng.randint(2, 3)
            items = []
            for k in range(n_items):
                picks = sorted(rng.sample(range(n), rng.randint(1, 3)))
                items.append(ig.Item(f"i{k}", (ig.Days([cal.date_at(p) for p in picks]),)))
            orders = tuple(
                ig.Order(f"i{k}", f"i{k + 1}") for k in range(n_items - 1)
            )
            schema = ig.Schema("chain", tuple(items), (), orders)
            expected_sat, expected = brute_force(schema, cal)
            got = ig.evaluate(schema, cal)
            self.assertEqual(got.satisfiable, expected_sat, f"trial {trial}")
            if expected_sat:
                for item_id in schema.ids():
                    got_idx = {cal.index_of(d) for d in got.items[item_id].candidates}
                    self.assertEqual(got_idx, expected[item_id], f"trial {trial}")


if __name__ == "__main__":
    unittest.main()
