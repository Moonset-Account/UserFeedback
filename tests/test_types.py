"""Tests for the reference inheritance tree, LCA and type parsing."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stackmap.errors import ProgramSpecError
from stackmap.model import parse_descriptor, _build_hierarchy
from stackmap.types import (
    INT,
    RefType,
    TypeHierarchy,
    TypeJoinError,
    join_types,
    parse_type,
)
from support import ARRAY_LIST, ABSTRACT_LIST, LINKED_LIST, PARENTS, TREE, WIDGET


class TestHierarchy(unittest.TestCase):
    def test_lca_finds_nearest_common_parent(self):
        self.assertEqual(TREE.lca_name("java/util/ArrayList", "java/util/LinkedList"),
                         "java/util/AbstractList")
        self.assertEqual(TREE.lca_name("java/util/ArrayList", "java/util/ArrayList"),
                         "java/util/ArrayList")
        self.assertEqual(
            TREE.lca_name("java/io/FileNotFoundException", "java/lang/RuntimeException"),
            "java/lang/Exception",
        )
        # A type and its ancestor join to the ancestor.
        self.assertEqual(TREE.lca_name("com/example/Button", "com/example/Widget"),
                         "com/example/Widget")

    def test_assignability_follows_single_inheritance(self):
        self.assertTrue(TREE.is_assignable(ARRAY_LIST, ABSTRACT_LIST))
        self.assertTrue(TREE.is_assignable(ARRAY_LIST, RefType("java/lang/Object")))
        self.assertTrue(TREE.is_assignable(WIDGET, WIDGET))
        self.assertFalse(TREE.is_assignable(ABSTRACT_LIST, ARRAY_LIST))
        self.assertFalse(TREE.is_assignable(INT, RefType("java/lang/Object")))
        self.assertFalse(TREE.is_assignable(RefType("java/lang/Object"), INT))
        self.assertTrue(TREE.is_assignable(INT, INT))

    def test_cycle_is_rejected(self):
        with self.assertRaises(ProgramSpecError):
            TypeHierarchy({"a": "b", "b": "a"})

    def test_two_roots_violates_single_tree(self):
        with self.assertRaises(ProgramSpecError):
            TypeHierarchy({"a": None, "b": None})

    def test_lenient_hierarchy_allows_disconnected_roots_but_lca_fails(self):
        h = TypeHierarchy({"a": None, "b": None}, strict_tree=False)
        with self.assertRaises(ProgramSpecError):
            h.lca_name("a", "b")

    def test_parent_map_accepts_pair_sequence(self):
        from stackmap.model import _build_hierarchy

        h = _build_hierarchy([["x", "y"], ["y", None]])
        self.assertEqual(h.lca_name("x", "y"), "y")


class TestJoinTypes(unittest.TestCase):
    def test_int_join(self):
        self.assertEqual(join_types(INT, INT, TREE), INT)

    def test_ref_join_is_lca(self):
        joined = join_types(ARRAY_LIST, LINKED_LIST, TREE)
        self.assertEqual(joined, ABSTRACT_LIST)

    def test_int_ref_join_conflicts(self):
        with self.assertRaises(TypeJoinError):
            join_types(INT, ARRAY_LIST, TREE)
        with self.assertRaises(TypeJoinError):
            join_types(ARRAY_LIST, INT, TREE)


class TestParsing(unittest.TestCase):
    def test_parse_type_strings(self):
        self.assertEqual(parse_type("int"), INT)
        self.assertEqual(parse_type("java/lang/Foo"), RefType("java/lang/Foo"))
        self.assertIs(parse_type(INT), INT)

    def test_parse_type_mapping(self):
        self.assertEqual(parse_type({"ref": "a/b"}), RefType("a/b"))
        self.assertEqual(parse_type({"int": True}), INT)

    def test_descriptor_parsing(self):
        args, result = parse_descriptor("(ILjava/lang/String;)Ljava/util/List;")
        self.assertEqual(args, (INT, RefType("java/lang/String")))
        self.assertEqual(result, RefType("java/util/List"))

    def test_void_descriptor(self):
        args, result = parse_descriptor("(Ljava/lang/Object;I)V")
        self.assertEqual(args, (RefType("java/lang/Object"), INT))
        self.assertIsNone(result)

    def test_bad_descriptor(self):
        with self.assertRaises(ProgramSpecError):
            parse_descriptor("(I")


if __name__ == "__main__":
    unittest.main(verbosity=2)
