"""Tests for typeless NULL deferral and outer expected-type propagation."""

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
    NULL,
    NullLiteral,
    Placeholder,
    ResolutionStatus,
    Signature,
    TypeResolver,
    TypeSystem,
)

from synthetic_data import FLT, INT


def null_graph():
    return ConversionGraph([(INT, FLT, 1)])  # edge #1


def null_system():
    return TypeSystem((INT, FLT), array_depth=0)


ID = Signature.parse("id", ["T"], "T", sig_id="id-T")
PAIR = Signature.parse("pair", ["T", "T"], "T", sig_id="pair-T")


class TestNullDeferral(unittest.TestCase):
    def test_null_adapts_to_expected_outer_type(self):
        # id(NULL) embedded in a context expecting float: T is decided by the
        # outer expectation (T=float, zero cost everywhere).
        resolver = TypeResolver(null_system(), null_graph(), [ID])
        result = resolver.resolve(Call("id", [NULL]), expected_return=FLT)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 0)
        sol = result.unique_solution
        cr = sol.calls[0]
        self.assertEqual(cr.instantiation, FLT)
        self.assertEqual(cr.formal_types, (FLT,))
        self.assertEqual(cr.actual_types, (None,))  # null has no source type
        self.assertIsNone(sol.expected_conversion)  # return already float
        deferred = [cv for cv in sol.conversions if cv.deferred_null]
        self.assertEqual(len(deferred), 1)
        self.assertEqual(deferred[0].from_type, None)
        self.assertEqual(deferred[0].to_type, FLT)
        self.assertEqual(deferred[0].cost, 0)
        self.assertEqual(deferred[0].path, None)

    def test_null_without_outer_expectation_is_ambiguous(self):
        # Nothing anchors T: every candidate instantiation is a zero-cost
        # optimum, so the ambiguity is retained instead of guessing.
        resolver = TypeResolver(null_system(), null_graph(), [ID])
        result = resolver.resolve(Call("id", [NULL]))
        self.assertIs(result.status, ResolutionStatus.AMBIGUOUS)
        self.assertEqual(result.best_cost, 0)
        self.assertEqual(len(result.solutions), 2)
        self.assertEqual(
            sorted(str(s.calls[0].instantiation) for s in result.solutions),
            ["float", "int"],
        )
        for sol in result.solutions:
            self.assertTrue(all(cv.deferred_null for cv in sol.conversions))

    def test_placeholder_anchor_decides_shared_t_for_null(self):
        # pair(NULL, ?p:int): the placeholder fixes the shared T via the
        # cheapest global assignment; T=int wins at cost 0 over T=float
        # which would insert int->float for ?p (cost 1).
        resolver = TypeResolver(null_system(), null_graph(), [PAIR])
        q = Call("pair", [NULL, Placeholder("p", source_type=INT)])
        result = resolver.resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 0)
        sol = result.unique_solution
        self.assertEqual(sol.calls[0].instantiation, INT)
        self.assertEqual(sol.calls[0].formal_types, (INT, INT))
        deferred = [cv for cv in sol.conversions if cv.deferred_null]
        self.assertEqual(len(deferred), 1)
        self.assertEqual(deferred[0].to_type, INT)
        real = [cv for cv in sol.conversions if not cv.deferred_null]
        self.assertEqual(real, [])

    def test_outer_expectation_can_tie_conversion_at_different_boundaries(self):
        # pair(NULL, ?p:int) with outer expected float.  Two equal-cost
        # (cost 1) global solutions exist:
        #   T=int  -> convert the id/pair RETURN int -> float at $expected
        #   T=float -> convert ?p int -> float at the argument boundary
        # Both insert exactly one numbered int->float conversion; the
        # differing instantiated types force ambiguity to be retained.
        resolver = TypeResolver(null_system(), null_graph(), [PAIR])
        q = Call("pair", [NULL, Placeholder("p", source_type=INT)])
        result = resolver.resolve(q, expected_return=FLT)
        self.assertIs(result.status, ResolutionStatus.AMBIGUOUS)
        self.assertEqual(result.best_cost, 1)
        t_values = sorted(str(s.calls[0].instantiation) for s in result.solutions)
        self.assertEqual(t_values, ["float", "int"])
        for sol in result.solutions:
            real = [cv for cv in sol.conversions if not cv.deferred_null]
            self.assertEqual(len(real), 1)
            self.assertEqual(real[0].path_numbers, (1,))
            self.assertEqual(real[0].from_type, INT)
            self.assertEqual(real[0].to_type, FLT)
            self.assertEqual(sum(cv.cost for cv in sol.conversions), 1)

    def test_bare_null_root_with_expected_type(self):
        resolver = TypeResolver(null_system(), null_graph(), [])
        result = resolver.resolve(NullLiteral(), expected_return=INT)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 0)
        ins = result.unique_solution.expected_conversion
        self.assertIsNotNone(ins)
        self.assertTrue(ins.deferred_null)
        self.assertEqual(ins.key, "$expected")
        self.assertEqual(ins.to_type, INT)


if __name__ == "__main__":
    unittest.main()
