"""Matching semantics of composite child keys."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refconstraints import (  # noqa: E402
    ChildRow,
    ConstraintViolation,
    ParentRow,
    RefConstraints,
    Transaction,
)


def store(*parents, children=()):
    s = RefConstraints(key_columns=("k1", "k2"))
    for key in parents:
        s.add_parent(key)
    for key in children:
        # Fixture loading: these matching tests deliberately seed children
        # without validating support so the matcher can be probed directly.
        s.seed_child(key)
    return s


class AllEmptyKeyTests(unittest.TestCase):
    def test_all_empty_key_is_immediately_satisfied_without_parents(self):
        s = store(children=[(None, None)])
        self.assertEqual(s.support_count((None, None)), -1)
        self.assertTrue(s.check((None, None)))
        self.assertEqual(s.unsupported_children(), ())

    def test_all_empty_key_matches_nothing_but_needs_nothing(self):
        s = store((1, "a"))
        self.assertEqual(s.matching_parents((None, None)), ())
        self.assertEqual(s.explain((None, None)),
                         "satisfied immediately: all key columns are empty")

    def test_all_empty_child_never_appears_in_commit_failures(self):
        s = store((1, "a"), children=[(None, None)])
        tx = s.transaction()
        tx.delete_parents_by_key([(1, "a")])
        result = tx.commit()
        self.assertTrue(result.committed)
        self.assertEqual(result.unsupported, ())

    def test_all_empty_key_is_distinct_from_partial_key(self):
        s = store(children=[(None, None), (1, None)])
        # The all-empty child is free; the partial child has no support.
        self.assertEqual([u.key for u in s.unsupported_children()], [(1, None)])
        self.assertEqual(s.child_rows()[1].key, (1, None))
        self.assertFalse(s.check((1, None)))


class PartialKeyTests(unittest.TestCase):
    def test_partial_key_matches_only_non_empty_columns(self):
        s = store((1, "a"), (1, "b"), (2, "a"))
        self.assertEqual(s.support_count((1, None)), 2)
        self.assertEqual(s.support_count((None, "a")), 2)
        self.assertEqual(s.support_count((1, "a")), 1)
        self.assertEqual(s.support_count((2, None)), 1)

    def test_partial_key_requires_at_least_one_parent_row(self):
        s = store((2, "a"))
        self.assertEqual(s.support_count((1, None)), 0)
        self.assertFalse(s.check((1, None)))
        self.assertTrue(
            s.explain((1, None)).startswith("no support: no parent row matches")
        )

    def test_partial_key_with_two_known_columns_needs_both(self):
        s = RefConstraints(key_columns=("a", "b", "c"))
        s.add_parent((1, 2, "x"))
        s.add_parent((1, 3, "y"))
        self.assertEqual(s.support_count((1, None, "x")), 1)
        self.assertEqual(s.support_count((1, None, "z")), 0)
        self.assertEqual(s.support_count((None, 3, None)), 1)

    def test_parent_empty_column_does_not_equal_non_empty_child_value(self):
        s = store((None, "a"), (1, None))
        # child (1, 'a'): column 0 value 1 must equal parent col 0 (None is
        # stored, so no match); column 1 value 'a' must equal parent col 1.
        self.assertEqual(s.support_count((1, "a")), 0)
        # child (1, None): parent (1, None) matches.
        self.assertEqual(s.support_count((1, None)), 1)

    def test_multiple_alternatives_all_counted(self):
        s = store((1, "a"), (1, "b"), (1, "c"))
        self.assertEqual(len(s.matching_parents((1, None))), 3)
        self.assertEqual(
            s.explain((1, None)),
            "supported by 3 parent row(s) on non-empty column(s) [0]",
        )

    def test_arity_is_enforced(self):
        s = RefConstraints(key_columns=("k1", "k2"))
        with self.assertRaises(ConstraintViolation):
            s.add_parent((1, 2, 3))
        with self.assertRaises(ConstraintViolation):
            s.check((1,))

    def test_string_is_not_a_composite_key(self):
        s = RefConstraints()
        with self.assertRaises(ConstraintViolation):
            s.add_parent("ab")


class FullKeyTests(unittest.TestCase):
    def test_full_key_requires_exact_parent_key(self):
        s = store((1, "a"), (1, "b"))
        self.assertTrue(s.check((1, "a")))
        self.assertTrue(s.check((1, "b")))
        self.assertFalse(s.check((1, "c")))
        self.assertEqual(
            s.explain((1, "c")),
            "no support: no parent row holds this complete composite key",
        )

    def test_full_key_is_not_widened_by_partial_parent(self):
        s = store((1, None))
        self.assertFalse(s.check((1, "a")))
        self.assertTrue(s.check((1, None)))


class ReadModelTests(unittest.TestCase):
    def test_views_expose_id_key_payload(self):
        s = store((1, "a"), children=[(1, None)])
        parents = s.parent_rows()
        children = s.child_rows()
        self.assertIsInstance(parents[0], ParentRow)
        self.assertIsInstance(children[0], ChildRow)
        self.assertEqual(parents[0].key, (1, "a"))
        self.assertEqual(children[0].key, (1, None))

    def test_mapping_rows_and_payloads(self):
        s = RefConstraints(
            key_columns=("grp", "alt"),
            parents=[{"grp": 1, "alt": "a", "payload": {"n": 1}}],
            children=[{"grp": 1, "alt": None, "payload": {"name": "c"}}],
        )
        self.assertEqual(s.parent_rows()[0].payload, {"n": 1})
        self.assertEqual(s.child_rows()[0].payload, {"name": "c"})
        self.assertEqual(s.support_count((1, None)), 1)

    def test_returned_views_are_immutable_copies(self):
        s = store((1, "a"))
        with self.assertRaises(Exception):
            s.parent_rows()[0].payload = {"x": 1}
        # And a payload dict handed to the store is copied on the way in/out.
        payload = {"n": 1}
        s2 = RefConstraints(key_columns=("k1", "k2"))
        s2.add_parent((1, "a"), payload)
        payload["n"] = 99
        self.assertEqual(s2.parent_rows()[0].payload, {"n": 1})

    def test_unhashable_key_parts_are_freezable(self):
        s = RefConstraints()
        s.add_parent((1, [1, 2]))
        self.assertEqual(s.support_count((1, None)), 1)


if __name__ == "__main__":
    unittest.main()
