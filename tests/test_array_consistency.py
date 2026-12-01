"""Tests for the rule that one signature variable is instantiated
consistently everywhere it occurs -- including inside array constructors
(e.g. ``T[]``) and in scalar parameter positions (``T``)."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import (
    Array,
    Call,
    ConversionGraph,
    Placeholder,
    ResolutionStatus,
    Signature,
    SignatureDefinitionError,
    TypeResolver,
    TypeSystem,
)

from synthetic_data import (
    ARR_ARR_FLT,
    ARR_ARR_INT,
    ARR_BOOL,
    ARR_FLT,
    ARR_INT,
    BOOL,
    FLT,
    INT,
)


def array_graph() -> ConversionGraph:
    return ConversionGraph([
        (INT, FLT, 1),        # #1 scalar widening
        (ARR_INT, ARR_FLT, 2),  # #2 element-wise-ish array widening declared explicitly
        (BOOL, INT, 1),        # #3
        (ARR_ARR_INT, ARR_ARR_FLT, 3),  # #4 nested array widening
    ])


def array_system(depth: int = 1) -> TypeSystem:
    return TypeSystem((INT, FLT, BOOL), array_depth=depth)


HAS = Signature.parse("array_contains", ["T[]", "T"], "bool", sig_id="has")
PUSH = Signature.parse("array_push", ["T[]", "T"], "T[]", sig_id="push")
DEEP = Signature.parse("deep", ["T[][]", "T[]"], "T", sig_id="deep")


class TestArrayVariableConsistency(unittest.TestCase):
    def test_pinned_array_anchors_shared_variable_across_array_and_scalar(self):
        # ?arr is fixed to int[]; ?elem is free.  The only zero-cost choice is
        # T = int: T[] = int[] for the first parameter and T = int for the
        # second -- the same instantiation on both sides of the array ctor.
        resolver = TypeResolver(array_system(), array_graph(), [HAS])
        q = Call("array_contains", [Placeholder("arr", source_type=ARR_INT),
                                   Placeholder("elem")])
        result = resolver.resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 0)
        sol = result.unique_solution
        cr = sol.calls[0]
        self.assertEqual(cr.signature.sig_id, "has")
        self.assertEqual(cr.variable, "T")
        self.assertEqual(cr.instantiation, INT)
        self.assertEqual(cr.substitution, (("T", INT),))
        self.assertEqual(cr.formal_types, (ARR_INT, INT))
        self.assertEqual(cr.return_type, BOOL)
        self.assertEqual(sol.placeholder_types["arr"], ARR_INT)
        self.assertEqual(sol.placeholder_types["elem"], INT)
        self.assertEqual(sol.conversions, ())

    def test_shared_t_drives_array_and_scalar_conversions_together(self):
        # Both placeholders pinned: arr=int[], elem=float.  Choosing T=float
        # converts the array argument int[] -> float[] (cost 2, edge #2) and
        # matches the scalar exactly; T=int is infeasible because float -> int
        # does not exist in the graph.
        resolver = TypeResolver(array_system(), array_graph(), [HAS])
        q = Call("array_contains", [Placeholder("arr", source_type=ARR_INT),
                                   Placeholder("elem", source_type=FLT)])
        result = resolver.resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 2)
        sol = result.unique_solution
        cr = sol.calls[0]
        self.assertEqual(cr.instantiation, FLT)
        self.assertEqual(cr.formal_types, (ARR_FLT, FLT))
        self.assertEqual(sol.placeholder_types, {"arr": ARR_INT, "elem": FLT})
        self.assertEqual(len(sol.conversions), 1)
        ins = sol.conversions[0]
        self.assertEqual((ins.from_type, ins.to_type), (ARR_INT, ARR_FLT))
        self.assertEqual(ins.path_numbers, (2,))
        self.assertEqual(ins.cost, 2)

    def test_nested_array_levels_share_one_instantiation(self):
        # deep(T[][], T[]) -> T with a pinned int[][] and int[] pair.
        system = TypeSystem((INT, FLT, BOOL), array_depth=2)
        resolver = TypeResolver(system, array_graph(), [DEEP])
        q = Call("deep", [Placeholder("a", source_type=ARR_ARR_INT),
                          Placeholder("b", source_type=ARR_INT)])
        result = resolver.resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        self.assertEqual(result.best_cost, 0)
        cr = result.unique_solution.calls[0]
        self.assertEqual(cr.instantiation, INT)
        self.assertEqual([str(t) for t in cr.formal_types], ["int[][]", "int[]"])
        self.assertEqual(str(cr.return_type), "int")

    def test_free_array_query_retains_ambiguity_but_every_solution_is_consistent(self):
        # Neither placeholder is pinned.  The candidate universe includes the
        # generated scalar/one-level array types plus the nested-array graph
        # endpoints, so five zero-cost consistent instantiations exist
        # (T = bool/float/int and T = float[]/int[] where T[] nests one more
        # level); all must be retained as distinct optimal solutions.
        resolver = TypeResolver(array_system(), array_graph(), [HAS])
        q = Call("array_contains", [Placeholder("arr"), Placeholder("elem")])
        result = resolver.resolve(q)
        self.assertIs(result.status, ResolutionStatus.AMBIGUOUS)
        self.assertEqual(result.best_cost, 0)
        t_values = sorted(str(s.calls[0].instantiation) for s in result.solutions)
        self.assertEqual(t_values, ["bool", "float", "float[]", "int", "int[]"])
        self.assertEqual(len(result.solutions), 5)
        for sol in result.solutions:
            cr = sol.calls[0]
            tau = cr.instantiation
            # The core invariant: formal array parameter is exactly Array(T),
            # and the scalar parameter is exactly T.
            self.assertEqual(cr.formal_types[0], Array(tau))
            self.assertEqual(cr.formal_types[1], tau)
            self.assertEqual(sol.placeholder_types["arr"], Array(tau))
            self.assertEqual(sol.placeholder_types["elem"], tau)

    def test_array_return_signature_instantiation(self):
        # push(T[], T) -> T[] with pinned int[] and int gives int[] return.
        resolver = TypeResolver(array_system(), array_graph(), [PUSH])
        q = Call("array_push", [Placeholder("arr", source_type=ARR_INT),
                                Placeholder("elem", source_type=INT)])
        result = resolver.resolve(q)
        self.assertIs(result.status, ResolutionStatus.UNIQUE)
        cr = result.unique_solution.calls[0]
        self.assertEqual(cr.instantiation, INT)
        self.assertEqual(cr.return_type, ARR_INT)
        self.assertEqual(cr.formal_types, (ARR_INT, INT))

    def test_multiple_type_variables_rejected(self):
        from type_resolver.types import Var

        bad = Signature("bad", (Var("T"), Var("U")), Var("T"), sig_id="bad")
        with self.assertRaises(SignatureDefinitionError):
            TypeResolver(array_system(), array_graph(), [bad])


if __name__ == "__main__":
    unittest.main()
