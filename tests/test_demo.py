"""The shipped demo script must actually demonstrate what it claims."""

from __future__ import annotations

import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "examples", "demo_last_two_supports.py")

sys.path.insert(0, ROOT)


def load_demo():
    spec = importlib.util.spec_from_file_location("_demo_last_two_supports", DEMO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DemoScriptTests(unittest.TestCase):
    def setUp(self):
        self.demo = load_demo()

    def test_demo_returns_success(self):
        self.assertEqual(self.demo.main(), 0)

    def test_each_alternate_deletion_alone_commits_against_initial_table(self):
        for parent_id in (0, 1):
            # Fresh initial table for every probe: the point is that each
            # single deletion is checked against its own initial state.
            store, _alt_a, _alt_b, _child = self.demo.build_store()
            self.assertEqual(store.support_count((1, None)), 2)
            probe_tx = store.transaction()
            probe_tx.delete_parent(parent_id)
            self.assertEqual(probe_tx.support_count((1, None)), 1)
            self.assertTrue(probe_tx.commit().committed)

    def test_bulk_delete_of_both_is_rejected_and_rolled_back(self):
        store, alt_a, alt_b, _child = self.demo.build_store()
        initial = self.demo.revision(store)
        tx = store.transaction()
        tx.delete_parents([alt_a, alt_b])
        self.assertEqual(tx.support_count((1, None)), 0)
        result = tx.commit()
        self.assertFalse(result.committed)
        self.assertEqual([u.key for u in result.unsupported], [(1, None)])
        self.assertEqual(self.demo.revision(store), initial)

    def test_bulk_delete_commits_once_a_third_alternative_exists(self):
        # The demo's rejection depends on the child's supports being exactly
        # the two deleted rows; with a third support the same bulk delete is
        # accepted, confirming the check is about final support and not about
        # the delete call itself.
        store, alt_a, alt_b, _child = self.demo.build_store()
        store.add_parent((1, "c"))
        tx = store.transaction()
        tx.delete_parents([alt_a, alt_b])
        result = tx.commit()
        self.assertTrue(result.committed)
        self.assertEqual(store.support_count((1, None)), 1)


if __name__ == "__main__":
    unittest.main()
