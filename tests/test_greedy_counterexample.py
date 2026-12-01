"""The required cross-check: a query where independent greedy resolution of
the left and right subtrees assigns the shared placeholder two different
source types and therefore leaves the shared parameter untypable, while the
whole-expression global optimizer finds the consistent optimum.

Query (local synthetic data, see tests/synthetic_data.py):

    combine( as_int(?p), as_float(?p) )

Conversion graph (costs): int -> float = 1 (#1), int -> text = 10 (#2),
float -> text = 10 (#3), bool -> int = 1 (#4).
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import (
    GreedySharedParameterConflict,
    ResolutionStatus,
    greedy_resolve_by_subtrees,
)

from synthetic_data import (
    FLT,
    INT,
    canonical_graph,
    canonical_query,
    canonical_resolver,
    canonical_system,
    calls_by_key,
)


class TestGreedyCounterexample(unittest.TestCase):
    def setUp(self):
        self.resolver = canonical_resolver()
        self.query = canonical_query()

    def test_global_resolver_finds_consistent_joint_optimum(self):
        result = self.resolver.resolve(self.query)
        self.assertIs(
            result.status,
            ResolutionStatus.UNIQUE,
            msg=f"diagnostics={result.diagnostics}",
        )
        # Joint optimum: ?p stays int; the right subtree's float parameter
        # receives one int -> float conversion of cost 1.
        self.assertEqual(result.best_cost, 1)
        sol = result.unique_solution
        self.assertEqual(sol.placeholder_types, {"p": INT})

        calls = calls_by_key(sol)
        self.assertEqual(calls["root"].signature.sig_id, "combine:int-float")
        self.assertEqual(calls["root.arg0"].signature.sig_id, "as_int:int")
        self.assertEqual(calls["root.arg1"].signature.sig_id, "as_float:float")

        self.assertEqual(len(sol.conversions), 1)
        ins = sol.conversions[0]
        # Inserted at the as_float argument boundary (the placeholder inside
        # the right subtree).
        self.assertEqual(ins.key, "root.arg1.arg0")
        self.assertEqual((ins.from_type, ins.to_type), (INT, FLT))
        self.assertEqual(ins.cost, 1)
        self.assertEqual(ins.path_numbers, (1,))

        # The report must show the actually selected numbered route.
        report = sol.render_report()
        self.assertIn("int --#1(1)--> float", report)

    def test_each_subtree_greedy_alone_picks_incompatible_types(self):
        # Left subtree alone: as_int(?p) -> best local binding ?p = int, 0.
        left = self.resolver.resolve(canonical_query().args[0])
        self.assertIs(left.status, ResolutionStatus.UNIQUE)
        self.assertEqual(left.best_cost, 0)
        self.assertEqual(left.solutions[0].placeholder_types["p"], INT)

        # Right subtree alone: as_float(?p) -> best local binding ?p = float, 0.
        right = self.resolver.resolve(canonical_query().args[1])
        self.assertIs(right.status, ResolutionStatus.UNIQUE)
        self.assertEqual(right.best_cost, 0)
        self.assertEqual(right.solutions[0].placeholder_types["p"], FLT)

        # The two locally-greedy bindings cannot be merged for one shared ?p.
        with self.assertRaises(GreedySharedParameterConflict) as ctx:
            greedy_resolve_by_subtrees(self.resolver, self.query)
        bindings = ctx.exception.bindings
        self.assertIn("p", bindings)
        conflict = bindings["p"]
        self.assertEqual(conflict["first_source_type"], INT)
        # The conflicting right-subtree binding is recorded with its arg index.
        self.assertIn((1, FLT), conflict["conflicting_subtrees"])

    def test_greedy_helper_succeeds_when_bindings_agree(self):
        # Pin ?p = int from the start: both subtree greedies agree on int
        # (the right one simply pays the int->float conversion), so the merge
        # succeeds and the pinned global resolution equals the optimum.
        from type_resolver import Placeholder

        p = Placeholder("p", source_type=INT)
        query = canonical_query(p)
        result = greedy_resolve_by_subtrees(self.resolver, query)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 1)
        self.assertEqual(result.solutions[0].placeholder_types["p"], INT)

    def test_naive_merge_without_global_search_would_be_inconsistent(self):
        # Explicitly reproduce the naive algorithm in the test: independently
        # optimize each direct argument subtree, then union placeholder
        # bindings.  It produces a contradiction rather than a resolution.
        bindings: dict[str, object] = {}
        conflict = False
        for arg in self.query.args:
            sub = self.resolver.resolve(arg)
            for name, typ in sub.solutions[0].placeholder_types.items():
                if name in bindings and bindings[name] != typ:
                    conflict = True
                bindings.setdefault(name, typ)
        self.assertTrue(conflict)
        self.assertEqual(bindings, {"p": INT})  # first write wins in the naive merge

        # The contradiction is visible globally too: pinning p=float makes the
        # left as_int subtree infeasible (no float -> int route), while
        # p=int is the unique feasible global assignment at cost 1.
        pin_int = self.resolver.resolve(self.query, placeholder_types={"p": INT})
        self.assertIs(pin_int.status, ResolutionStatus.UNIQUE)
        self.assertEqual(pin_int.best_cost, 1)
        pin_float = self.resolver.resolve(self.query, placeholder_types={"p": FLT})
        self.assertIs(pin_float.status, ResolutionStatus.NO_FEASIBLE)
        self.assertTrue(any("float -> int" in d for d in pin_float.diagnostics))

    def test_fixture_graph_and_system_are_synthetic_and_self_contained(self):
        # Guard against accidental dependence on anything external.
        g = canonical_graph()
        self.assertEqual([e.number for e in g.edges], [1, 2, 3, 4])
        system = canonical_system()
        self.assertEqual([str(t) for t in system.candidate_types()], ["int", "float", "text"])


if __name__ == "__main__":
    unittest.main()
