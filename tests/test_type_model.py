"""Tests for the type algebra and string parsing."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import Array, Scalar, TypeSystem, Var, array_depth, parse_type, substitute, type_vars
from type_resolver.errors import QueryShapeError


class TestTypeModel(unittest.TestCase):
    def test_parse_scalar(self):
        self.assertEqual(parse_type("int"), Scalar("int"))
        self.assertEqual(str(parse_type("text")), "text")

    def test_parse_array_construction(self):
        t = parse_type("int[]")
        self.assertIsInstance(t, Array)
        self.assertEqual(t, Array(Scalar("int")))
        self.assertEqual(str(t), "int[]")

    def test_parse_nested_arrays(self):
        t = parse_type("int[][]")
        self.assertEqual(t, Array(Array(Scalar("int"))))
        self.assertEqual(str(t), "int[][]")
        self.assertEqual(array_depth(t), 2)
        self.assertEqual(array_depth(Scalar("int")), 0)

    def test_parse_type_variable(self):
        self.assertEqual(parse_type("T", {"T"}), Var("T"))
        self.assertEqual(parse_type("T[]", {"T"}), Array(Var("T")))
        # Without declaring T as a variable it is just a named scalar.
        self.assertEqual(parse_type("T"), Scalar("T"))

    def test_parse_invalid(self):
        with self.assertRaises(ValueError):
            parse_type("")
        with self.assertRaises(ValueError):
            parse_type("int!!")
        with self.assertRaises(ValueError):
            parse_type("[]")

    def test_value_equality_and_hash(self):
        self.assertEqual(Array(Scalar("int")), Array(Scalar("int")))
        self.assertNotEqual(Array(Scalar("int")), Array(Scalar("float")))
        self.assertEqual(len({Array(Scalar("int")), Array(Scalar("int")), Scalar("int")}), 2)

    def test_substitute_consistent_everywhere(self):
        sig_type = parse_type("T[]", {"T"})
        self.assertEqual(substitute(sig_type, {"T": Scalar("int")}), Array(Scalar("int")))
        # T itself instantiated to an array type -> nested construction.
        nested = parse_type("T[][]", {"T"})
        got = substitute(nested, {"T": Array(Scalar("int"))})
        self.assertEqual(str(got), "int[][][]")
        self.assertEqual(type_vars(parse_type("T[]", {"T"})), ("T",))
        self.assertEqual(type_vars(Scalar("int")), ())

    def test_type_system_candidate_universe(self):
        system = TypeSystem([Scalar("int"), Scalar("float")], array_depth=0)
        self.assertEqual(system.candidate_types(), (Scalar("int"), Scalar("float")))

        system1 = TypeSystem([Scalar("int"), Scalar("float")], array_depth=1)
        candidates = system1.candidate_types()
        self.assertIn(Scalar("int"), candidates)
        self.assertIn(Array(Scalar("int")), candidates)
        self.assertIn(Array(Scalar("float")), candidates)
        self.assertEqual(len(candidates), 4)  # 2 scalars + 2 one-level arrays

        system2 = TypeSystem([Scalar("int")], array_depth=2)
        keys = [str(t) for t in system2.candidate_types()]
        self.assertEqual(keys, ["int", "int[]", "int[][]"])

    def test_type_system_extra_types_and_dedup(self):
        extra = Array(Scalar("int"))
        system = TypeSystem([Scalar("int")], array_depth=1, extra_types=[extra])
        keys = [str(t) for t in system.candidate_types()]
        self.assertEqual(keys.count("int[]"), 1)

    def test_type_system_validation(self):
        with self.assertRaises(QueryShapeError):
            TypeSystem([], array_depth=1)
        with self.assertRaises(QueryShapeError):
            TypeSystem([Scalar("int")], array_depth=-1)


if __name__ == "__main__":
    unittest.main()
