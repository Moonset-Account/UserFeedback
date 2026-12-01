"""Tests for nested call expressions and whole-tree conversion cost
aggregation, including a placeholder shared between a nested call and an
outer argument."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import (
    Call,
    ConversionGraph,
    Placeholder,
    ResolutionStatus,
    Signature,
    TypeResolver,
    TypeSystem,
)

from synthetic_data import (
    CANONICAL_EDGES,
    FLT,
    INT,
    TXT,
    calls_by_key,
    conversions_by_key,
)


def nested_resolver(signatures, edges=CANONICAL_EDGES):
    return TypeResolver(TypeSystem((INT, FLT, TXT), array_depth=0),
                        ConversionGraph(edges), signatures)


class TestNestedInterleaving(unittest.TestCase):
    def test_nested_return_is_converted_at_outer_boundary(self):
        # combine2(convert_int(?p), ?p): the inner call returns int; the
        # outer first formal is float, so one int->float conversion is
        # inserted at the outer argument boundary.  The same ?p is also the
        # outer second argument (formal int) and must keep one source type.
        sigs = [
            Signature.parse("convert_int", ["int"], "int", var=None, sig_id="ci"),
            Signature.parse("combine2", ["float", "int"], "text", var=None, sig_id="c2"),
        ]
        p = Placeholder("p")
        q = Call("combine2", [Call("convert_int", [p]), p])
        result = nested_resolver(sigs).resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 1)
        sol = result.unique_solution
        self.assertEqual(sol.placeholder_types["p"], INT)

        calls = calls_by_key(sol)
        self.assertEqual(set(calls), {"root", "root.arg0"})
        self.assertEqual(calls["root"].signature.sig_id, "c2")
        self.assertEqual(calls["root.arg0"].signature.sig_id, "ci")
        # Inner call result type feeds the outer argument.
        self.assertEqual(calls["root.arg0"].return_type, INT)
        self.assertEqual(calls["root"].formal_types, (FLT, INT))

        convs = conversions_by_key(sol)
        # The outer first-arg boundary is keyed by the inner call's path.
        self.assertIn("root.arg0", convs)
        ins = convs["root.arg0"]
        self.assertEqual((ins.from_type, ins.to_type), (INT, FLT))
        self.assertEqual(ins.path_numbers, (1,))
        # The shared placeholder at the outer second position is exact int.
        self.assertNotIn("root.arg1", convs)
        self.assertEqual(len(sol.conversions), 1)

    def test_deep_chain_sums_every_inserted_conversion(self):
        # a(b(c(?p:int))) with a:text(b:float(c:int -> int)):
        #   c(?p:int)            exact
        #   b's float param      int -> float   edge #1 cost 1
        #   a's text param       float -> text edge #3 cost 10
        sigs = [
            Signature.parse("c", ["int"], "int", var=None, sig_id="C"),
            Signature.parse("b", ["float"], "float", var=None, sig_id="B"),
            Signature.parse("a", ["text"], "text", var=None, sig_id="A"),
        ]
        q = Call("a", [Call("b", [Call("c", [Placeholder("p", source_type=INT)])])])
        result = nested_resolver(sigs).resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 11)
        sol = result.unique_solution

        convs = conversions_by_key(sol)
        self.assertEqual(set(convs), {"root.arg0", "root.arg0.arg0"})
        outer = convs["root.arg0"]            # a's argument: b returns float -> text
        inner = convs["root.arg0.arg0"]       # b's argument: c returns int -> float
        self.assertEqual(outer.path_numbers, (3,))
        self.assertEqual(outer.cost, 10)
        self.assertEqual(inner.path_numbers, (1,))
        self.assertEqual(inner.cost, 1)
        # Traversal order is deepest-first, and the total is the real sum.
        self.assertEqual([cv.cost for cv in sol.conversions], [1, 10])
        self.assertEqual(sum(cv.cost for cv in sol.conversions), 11)
        paths = sol.conversion_paths()
        self.assertEqual([p.numbers for p in paths], [(1,), (3,)])

    def test_nested_overload_choice_changes_global_cost(self):
        # The inner function has two overloads; choosing the float-returning
        # one avoids the outer int->float conversion but its own placeholder
        # must be float-typed, conflicting with the shared outer ?p:int
        # position... instead of forcing a conflict, the global search picks
        # the jointly cheapest assignment and reports it.
        sigs = [
            Signature.parse("inner", ["int"], "int", var=None, sig_id="inner-int"),
            Signature.parse("inner", ["float"], "float", var=None, sig_id="inner-float"),
            Signature.parse("outer", ["float"], "text", var=None, sig_id="outer-f"),
        ]
        p = Placeholder("p")
        q = Call("outer", [Call("inner", [p])])
        result = nested_resolver(sigs).resolve(q)
        # Enumerate the meaningful minima:
        #  p=int, inner-int -> returns int -> outer needs int->float cost1 = 1
        #  p=float, inner-float -> returns float -> outer exact = 0
        #  p=int, inner-float -> p int -> float cost1 inside inner, outer exact = 1
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 0)
        sol = result.unique_solution
        self.assertEqual(sol.placeholder_types["p"], FLT)
        calls = calls_by_key(sol)
        self.assertEqual(calls["root.arg0"].signature.sig_id, "inner-float")
        self.assertEqual(calls["root"].signature.sig_id, "outer-f")
        self.assertEqual(sol.conversions, ())

    def test_multiple_placeholders_interleaved_in_two_branches(self):
        # root(x(?a), y(?b)) where each branch has its own placeholder but
        # conversions cross levels; total cost is the sum of both branches.
        sigs = [
            Signature.parse("x", ["int"], "float", var=None, sig_id="X"),
            Signature.parse("y", ["float"], "text", var=None, sig_id="Y"),
            Signature.parse("root", ["float", "text"], "text", var=None, sig_id="R"),
        ]
        q = Call("root", [
            Call("x", [Placeholder("a", source_type=INT)]),   # x returns float exact for root.a
            Call("y", [Placeholder("b", source_type=INT)]),    # y converts int->float (cost1), returns text exact for root.b
        ])
        result = nested_resolver(sigs).resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        # Only y's internal int->float insertion costs 1.
        self.assertEqual(result.best_cost, 1)
        sol = result.unique_solution
        self.assertEqual(sol.placeholder_types, {"a": INT, "b": INT})
        self.assertEqual(len(sol.conversions), 1)
        self.assertEqual(sol.conversions[0].path_numbers, (1,))


if __name__ == "__main__":
    unittest.main()
