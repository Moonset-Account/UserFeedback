"""Tests for overload selection, global placeholder identity, and the
distinction between "no feasible signature" and "multiple optimal solutions"."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import (
    AmbiguousResolutionError,
    Call,
    ConversionGraph,
    NoFeasibleSignatureError,
    Placeholder,
    ResolutionStatus,
    Scalar,
    Signature,
    TypeResolver,
    TypeSystem,
    literal,
)
from type_resolver.errors import QueryShapeError

from synthetic_data import (
    CANONICAL_EDGES,
    FLT,
    INT,
    TXT,
    canonical_graph,
    canonical_system,
)


def resolver_with(signatures, edges=None, system=None):
    return TypeResolver(
        system or TypeSystem((INT, FLT, TXT), array_depth=0),
        ConversionGraph(edges if edges is not None else CANONICAL_EDGES),
        signatures,
    )


class TestBasicSelection(unittest.TestCase):
    def test_exact_match_pinned_source_cost_zero(self):
        sigs = [
            Signature.parse("f", ["int"], "int", var=None, sig_id="f-int"),
            Signature.parse("f", ["float"], "float", var=None, sig_id="f-float"),
        ]
        r = resolver_with(sigs).resolve(Call("f", [Placeholder("p", source_type=INT)]))
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.best_cost, 0)
        sol = r.solutions[0]
        self.assertEqual(sol.placeholder_types, {"p": INT})
        self.assertEqual([c.signature.sig_id for c in sol.calls], ["f-int"])
        self.assertEqual(sol.calls[0].formal_types, (INT,))
        self.assertEqual(sol.calls[0].actual_types, (INT,))
        self.assertEqual(sol.conversions, ())  # identical types: no insertion

    def test_conversion_selected_when_only_overload_needs_it(self):
        sigs = [Signature.parse("f", ["float"], "float", var=None, sig_id="f-float")]
        r = resolver_with(sigs).resolve(Call("f", [Placeholder("p", source_type=INT)]))
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.best_cost, 1)
        cv = r.solutions[0].conversions
        self.assertEqual(len(cv), 1)
        ins = cv[0]
        self.assertEqual(ins.from_type, INT)
        self.assertEqual(ins.to_type, FLT)
        self.assertEqual(ins.cost, 1)
        self.assertEqual(ins.path_numbers, (1,))
        self.assertEqual(ins.key, "root.arg0")

    def test_free_placeholder_takes_cheapest_source_type(self):
        # Only the int overload exists and int is in the candidate universe:
        # the resolver chooses p=int with zero conversions rather than any
        # other candidate requiring a missing/expensive route.
        sigs = [Signature.parse("f", ["int"], "int", var=None, sig_id="f-int")]
        r = resolver_with(sigs).resolve(Call("f", [Placeholder("p")]))
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.solutions[0].placeholder_types["p"], INT)
        self.assertEqual(r.best_cost, 0)

    def test_placeholder_candidate_override(self):
        sigs = [Signature.parse("f", ["float"], "float", var=None, sig_id="f-float")]
        p = Placeholder("p", candidates=(FLT, TXT))
        r = resolver_with(sigs).resolve(Call("f", [p]))
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.solutions[0].placeholder_types["p"], FLT)
        self.assertEqual(r.best_cost, 0)

    def test_same_placeholder_name_is_one_global_type(self):
        # f(?p, ?p) with a concrete int/int overload: both occurrences must
        # share the single assigned source type.
        sigs = [Signature.parse("pair", ["int", "int"], "int", var=None, sig_id="PI")]
        p = Placeholder("p", source_type=INT)
        r = resolver_with(sigs).resolve(Call("pair", [p, p]))
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.best_cost, 0)
        cr = r.solutions[0].calls[0]
        self.assertEqual(cr.actual_types, (INT, INT))
        self.assertEqual(cr.formal_types, (INT, INT))


class TestAmbiguityVsNoFeasible(unittest.TestCase):
    def test_equal_cost_distinct_signatures_and_types_are_ambiguous(self):
        sigs = [
            Signature.parse("pair", ["int", "int"], "int", var=None, sig_id="PI"),
            Signature.parse("pair", ["float", "float"], "float", var=None, sig_id="PF"),
        ]
        p = Placeholder("p")
        r = resolver_with(sigs).resolve(Call("pair", [p, p]))
        self.assertIs(r.status, ResolutionStatus.AMBIGUOUS)
        self.assertEqual(r.best_cost, 0)
        self.assertEqual(len(r.solutions), 2)
        chosen_ids = sorted(c.calls[0].signature.sig_id for c in r.solutions)
        self.assertEqual(chosen_ids, ["PF", "PI"])
        bindings = {tuple(s.placeholder_types.items())[0]: s for s in r.solutions}
        self.assertIn(("p", INT), bindings)
        self.assertIn(("p", FLT), bindings)
        # The convenience accessor must refuse to collapse ambiguity.
        with self.assertRaises(AmbiguousResolutionError):
            r.unique_solution

    def test_unknown_function_is_no_feasible(self):
        sigs = [Signature.parse("f", ["int"], "int", var=None, sig_id="f")]
        r = resolver_with(sigs).resolve(Call("missing", [Placeholder("p")]))
        self.assertIs(r.status, ResolutionStatus.NO_FEASIBLE)
        self.assertEqual(r.solutions, [])
        self.assertIsNone(r.best_cost)
        self.assertTrue(any("missing" in d for d in r.diagnostics))
        with self.assertRaises(NoFeasibleSignatureError):
            r.unique_solution

    def test_missing_conversion_path_is_no_feasible(self):
        # p is pinned to text; no edge leaves text in the canonical graph,
        # and the only overload wants int.
        sigs = [Signature.parse("f", ["int"], "int", var=None, sig_id="f-int")]
        r = resolver_with(sigs).resolve(Call("f", [Placeholder("p", source_type=TXT)]))
        self.assertIs(r.status, ResolutionStatus.NO_FEASIBLE)
        self.assertEqual(r.solutions, [])
        self.assertTrue(any("text -> int" in d for d in r.diagnostics), r.diagnostics)

    def test_ambiguous_result_still_returns_all_optima(self):
        sigs = [
            Signature.parse("pair", ["int", "int"], "int", var=None, sig_id="PI"),
            Signature.parse("pair", ["float", "float"], "float", var=None, sig_id="PF"),
        ]
        r = resolver_with(sigs).resolve(Call("pair", [Placeholder("p"), Placeholder("p")]))
        # Deterministic ordering by fingerprint: stable across calls.
        r2 = resolver_with(sigs).resolve(Call("pair", [Placeholder("p"), Placeholder("p")]))
        self.assertEqual([s.fingerprint for s in r.solutions],
                         [s.fingerprint for s in r2.solutions])
        self.assertIsNotNone(r.best())

    def test_conflicting_placeholder_hints_are_query_shape_error(self):
        sigs = [Signature.parse("f", ["int"], "int", var=None, sig_id="f")]
        q = Call("f", [Placeholder("p", source_type=INT), Placeholder("p", source_type=FLT)])
        with self.assertRaises(QueryShapeError):
            resolver_with(sigs).resolve(q)

    def test_pin_unknown_placeholder_is_query_shape_error(self):
        sigs = [Signature.parse("f", ["int"], "int", var=None, sig_id="f")]
        with self.assertRaises(QueryShapeError):
            resolver_with(sigs).resolve(
                Call("f", [Placeholder("p")]),
                placeholder_types={"ghost": INT},
            )


class TestFunctionalAPI(unittest.TestCase):
    def test_resolve_expression_with_string_types(self):
        from type_resolver import resolve_expression

        graph = ConversionGraph([("int", "float", 1)])
        sigs = [Signature.parse("f", ["float"], "float", var=None, sig_id="F")]
        result = resolve_expression(
            Call("f", [Placeholder("p", source_type=INT)]),
            builtin_types=[INT, FLT],
            graph=graph,
            signatures=sigs,
            array_depth=0,
        )
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 1)


class TestTypedLiterals(unittest.TestCase):
    def test_typed_literal_selects_exact_overload_without_placeholder(self):
        sigs = [
            Signature.parse("f", ["int"], "int", var=None, sig_id="f-int"),
            Signature.parse("f", ["float"], "float", var=None, sig_id="f-float"),
        ]
        q = Call("f", [literal(1, INT)])
        r = resolver_with(sigs).resolve(q)
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.best_cost, 0)
        self.assertEqual(r.solutions[0].calls[0].signature.sig_id, "f-int")
        self.assertEqual(r.solutions[0].calls[0].actual_types, (INT,))

    def test_typed_literal_inserted_conversion(self):
        sigs = [Signature.parse("f", ["float"], "float", var=None, sig_id="f-float")]
        q = Call("f", [literal(1, INT)])
        r = resolver_with(sigs).resolve(q)
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.best_cost, 1)
        ins = r.solutions[0].conversions[0]
        self.assertEqual((ins.from_type, ins.to_type), (INT, FLT))
        self.assertEqual(ins.path_numbers, (1,))

    def test_placeholder_shared_by_three_occurrences_keeps_one_type(self):
        # f(?p, ?p, ?p) with one concrete int triple: a single global source
        # type must serve all three positions.
        sigs = [Signature.parse("triple", ["int", "int", "int"], "int",
                                var=None, sig_id="T3")]
        p = Placeholder("p", source_type=INT)
        q = Call("triple", [p, p, p])
        r = resolver_with(sigs).resolve(q)
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        cr = r.unique_solution.calls[0]
        self.assertEqual(cr.actual_types, (INT, INT, INT))
        self.assertEqual(r.unique_solution.placeholder_types, {"p": INT})

    def test_graph_endpoint_types_join_candidate_universe(self):
        # "decimal" is not declared as a builtin but appears as a graph
        # endpoint and as the only overload's parameter type; a free
        # placeholder can therefore be assigned decimal and match exactly.
        decimal = Scalar("decimal")
        graph = ConversionGraph([(INT, FLT, 1), (decimal, INT, 2)])
        system = TypeSystem((INT, FLT), array_depth=0)
        sigs = [Signature.parse("d", ["decimal"], "decimal", var=None, sig_id="D")]
        resolver = TypeResolver(system, graph, sigs)
        self.assertIn(decimal, resolver.candidate_types())
        r = resolver.resolve(Call("d", [Placeholder("p")]))
        self.assertIs(r.status, ResolutionStatus.UNIQUE)
        self.assertEqual(r.best_cost, 0)
        self.assertEqual(r.unique_solution.placeholder_types["p"], decimal)


if __name__ == "__main__":
    unittest.main()
