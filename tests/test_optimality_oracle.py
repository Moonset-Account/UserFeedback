"""Independent optimality cross-check for the single-add alignment family.

A small, separately-written Dijkstra over ``(level, scale_exp)`` rule states
computes the cheapest alignment cost for two ciphertext leaves.  The
production planner must agree on feasibility and on the exact minimum cost
across a matrix of level/scale combinations, including a two-rule chained
path and impossible alignment.
"""

import heapq
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_precheck import precheck

import fixtures as fx


def oracle_distances(ruleset, start):
    """Naive independent shortest-path distances over rule states."""
    dist = {start: 0.0}
    pq = [(0.0, start)]
    while pq:
        d, state = heapq.heappop(pq)
        if d > dist.get(state, float("inf")) + 1e-12:
            continue
        level, exp = state
        edges = []
        for r in ruleset.down_rules:
            if r.from_level == level:
                edges.append(((r.to_level, exp), r.cost))
        for r in ruleset.scale_rules:
            if r.at_level == level and (r.from_exp is None or r.from_exp == exp):
                edges.append(((level, r.to_exp), r.cost))
        for nxt, w in edges:
            nd = d + w
            if nd < dist.get(nxt, float("inf")):
                dist[nxt] = nd
                heapq.heappush(pq, (nd, nxt))
    return dist


CATALOG = fx.rules(
    down=[fx.down("d32", 3, 2, 4.0)],
    scale=[fx.scale("s10_12", 3, 12, 1.0, from_exp=10, round_half=0.0)],
)

ROOTS = [(3, 10), (3, 12), (2, 10), (2, 12)]


class TestOracleAgreement(unittest.TestCase):
    def _case(self, r1, r2):
        (l1, e1), (l2, e2) = r1, r2
        req = fx.request(
            [fx.ct("a", l1, e1, 1.0, 0.0), fx.ct("b", l2, e2, 1.0, 0.0),
             fx.add("align", "a", "b")],
            ["align"], CATALOG, tolerance={"align": 1.0},
        )
        da = oracle_distances(CATALOG, r1)
        db = oracle_distances(CATALOG, r2)
        common = set(da) & set(db)
        oracle_cost = min(da[s] + db[s] for s in common) if common else None

        res = precheck(req)
        if oracle_cost is None:
            self.assertFalse(res.feasible,
                             msg=f"roots {r1},{r2}: oracle says impossible but planner feasible")
            self.assertEqual(res.failure.reason, "alignment_unreachable")
        else:
            self.assertTrue(res.feasible, msg=res.failure)
            self.assertAlmostEqual(res.plan.cost, oracle_cost, places=9,
                                   msg=f"roots {r1},{r2}: planner {res.plan.cost} "
                                       f"vs oracle {oracle_cost}")
            self.assertTrue(res.plan.valid)

    def test_matrix(self):
        # Explicit expectations pin the oracle behaviour too.
        expected = {
            ((3, 10), (3, 10)): 0.0,
            ((3, 10), (2, 10)): 4.0,
            ((3, 10), (3, 12)): 1.0,
            ((3, 12), (2, 12)): 4.0,
            ((3, 10), (2, 12)): 5.0,  # scale then down chain
            ((3, 12), (3, 10)): 1.0,
            ((2, 10), (2, 12)): None,  # no bridge at level 2
            ((2, 10), (3, 12)): None,
        }
        for (r1, r2), want in expected.items():
            with self.subTest(r1=r1, r2=r2):
                da = oracle_distances(CATALOG, r1)
                db = oracle_distances(CATALOG, r2)
                common = set(da) & set(db)
                got = min(da[s] + db[s] for s in common) if common else None
                if want is None:
                    self.assertIsNone(got)
                else:
                    self.assertAlmostEqual(got, want, places=9)
                self._case(r1, r2)

    def test_all_root_pairs_agree(self):
        for r1 in ROOTS:
            for r2 in ROOTS:
                with self.subTest(r1=r1, r2=r2):
                    self._case(r1, r2)


if __name__ == "__main__":
    unittest.main()
