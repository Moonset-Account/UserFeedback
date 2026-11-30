"""Cancellation semantics, root-cause de-duplication and interleaving."""

import unittest

from scopegroup import (
    CleanupDone,
    Created,
    ErrorTree,
    ExternalCancellation,
    ExternalCancel,
    Raised,
    ScopeClosed,
    ScopeAggregator,
    aggregate_events,
)
from scopegroup.events import Created as CreatedEvent

from _helpers import Boom, CleanupBoom, Timeout


def finish(node_id):
    return CleanupDone(node_id=node_id)


class CancellationTests(unittest.TestCase):
    def test_internal_cancellation_is_absorbed_and_attributed(self):
        # t1 fails; t2 and t3 are still error-free when the scope closes,
        # so they are *internally* cancelled and must not produce leaves.
        err = Boom("sibling failure")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            Created("t3", "root"),
            Raised("t1", err),
            finish("t1"),
            finish("t2"),
            finish("t3"),
        ]
        tree, agg = aggregate_events(events)
        self.assertIs(tree, err)  # no extra wrapper, no cancelled leaves
        leaves = tree.leaves() if isinstance(tree, ErrorTree) else [tree]
        self.assertNotIn(
            ExternalCancellation, [type(leaf) for leaf in leaves]
        )
        for cancelled_id in ("t2", "t3"):
            record = agg.internal_cancellation(cancelled_id)
            self.assertIsNotNone(record)
            self.assertIs(record.cause, err)
            self.assertFalse(agg.externally_cancelled(cancelled_id))
        self.assertIsNone(agg.internal_cancellation("t1"))

    def test_external_cancellation_is_a_leaf(self):
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            ExternalCancel("t1"),
            finish("t1"),
            finish("t2"),
        ]
        tree, agg = aggregate_events(events)
        self.assertIsInstance(tree, ExternalCancellation)
        self.assertTrue(agg.externally_cancelled("t1"))
        self.assertEqual(agg.owner_of(tree), "t1")
        # t2 was never externally cancelled; no internal record either since
        # external cancellation is a normal termination path here.
        self.assertFalse(agg.externally_cancelled("t2"))

    def test_external_cancel_then_sibling_failure(self):
        ext_target = None
        body = Boom("body")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            ExternalCancel("t1"),  # observed first -> leaf lives on t1
            Raised("t2", body),
            finish("t1"),
            finish("t2"),
        ]
        tree, agg = aggregate_events(events)
        ext_leaf = tree.errors[0]
        self.assertIsInstance(ext_leaf, ExternalCancellation)
        ext_target = ext_leaf
        self.assertEqual(
            tree, ErrorTree("root", [ext_target, body])
        )
        self.assertEqual(agg.owner_of(ext_target), "t1")
        self.assertEqual(agg.owner_of(body), "t2")

    def test_scope_wide_external_cancel_single_root_cause(self):
        # The same external cancel reaches the scope and two children, all
        # sharing one cause token: exactly one leaf must exist.
        token = object()
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            ExternalCancel("root", cause=token),
            ExternalCancel("t1", cause=token),
            ExternalCancel("t2", cause=token),
            finish("t1"),
            finish("t2"),
        ]
        tree, agg = aggregate_events(events)
        self.assertIsInstance(tree, ExternalCancellation)
        self.assertEqual(agg.owner_of(tree), "root")
        for node_id in ("t1", "t2"):
            self.assertTrue(agg.externally_cancelled(node_id))

    def test_distinct_external_cancels_are_distinct_leaves(self):
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            ExternalCancel("t1"),  # no shared token -> distinct causes
            ExternalCancel("t2"),
            finish("t1"),
            finish("t2"),
        ]
        tree, agg = aggregate_events(events)
        self.assertIsInstance(tree, ErrorTree)
        self.assertEqual(len(tree.leaves()), 2)
        self.assertTrue(
            all(isinstance(leaf, ExternalCancellation) for leaf in tree.leaves())
        )

    def test_same_exception_object_is_one_root_cause(self):
        shared = Boom("propagated twice")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            Raised("t1", shared),
            Raised("t2", shared),  # same object, delivered again
            finish("t1"),
            finish("t2"),
        ]
        tree, agg = aggregate_events(events)
        self.assertIs(tree, shared)
        # First arrival owns the root cause.
        self.assertEqual(agg.owner_of(shared), "t1")

    def test_same_cleanup_error_object_deduped(self):
        shared = CleanupBoom("same cleanup failure object")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            CleanupDone("t1", error=shared),
            CleanupDone("t2", error=shared),
        ]
        tree, _ = aggregate_events(events)
        self.assertIs(tree, shared)

    def test_interleaved_failure_cancel_cleanup_stable(self):
        # Three siblings with body failure, cleanup failure and external
        # cancellation interleaved; creation order must still dominate.
        body = Boom("body")
        cleanup_err = CleanupBoom("cleanup")
        t2_body = Timeout("t2 body")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            Created("t3", "root"),
            ExternalCancel("t3"),
            Raised("t1", body),
            CleanupDone("t1"),
            Raised("t2", t2_body),
            CleanupDone("t2", error=cleanup_err),
            CleanupDone("t3"),
        ]
        tree, agg = aggregate_events(events)
        external_leaf = tree.errors[3]
        self.assertEqual(
            tree,
            ErrorTree(
                "root",
                [
                    body,
                    t2_body,
                    cleanup_err,
                    external_leaf,
                ],
            ),
        )
        self.assertIsInstance(tree.errors[3], ExternalCancellation)
        self.assertEqual(agg.owner_of(cleanup_err), "t2")
        self.assertTrue(agg.externally_cancelled("t3"))

    def test_nested_scope_internal_cancel_attributed_to_inner_failure(self):
        inner_err = Boom("inner")
        events = [
            Created("outer", "root", is_scope=True),
            Created("inner", "outer", is_scope=True),
            Created("t1", "inner"),
            Created("t2", "inner"),
            Raised("t1", inner_err),
            CleanupDone("t1"),
            CleanupDone("t2"),  # error-free -> internally cancelled
            ScopeClosed("inner"),
            ScopeClosed("outer"),
        ]
        tree, agg = aggregate_events(events)
        self.assertIs(tree, inner_err)
        record = agg.internal_cancellation("t2")
        self.assertIsNotNone(record)
        self.assertIs(record.cause, inner_err)

    def test_cleanup_failure_triggers_internal_cancel_of_siblings(self):
        cleanup_err = CleanupBoom("cleanup failed")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            CleanupDone("t1", error=cleanup_err),
            CleanupDone("t2"),  # still error-free at close
        ]
        tree, agg = aggregate_events(events)
        self.assertIs(tree, cleanup_err)
        record = agg.internal_cancellation("t2")
        self.assertIsNotNone(record)
        self.assertIs(record.cause, cleanup_err)


class IncrementalApiTests(unittest.TestCase):
    def test_manual_root_scope_and_partial_results(self):
        agg = ScopeAggregator()
        agg.feed(CreatedEvent(node_id="root", parent_id=None, is_scope=True))
        agg.feed(CreatedEvent(node_id="s1", parent_id="root", is_scope=True))
        agg.feed(CreatedEvent(node_id="t1", parent_id="s1"))
        err = Boom("nested")
        agg.feed(Raised("t1", err))
        agg.feed(CleanupDone("t1"))
        agg.feed(ScopeClosed("s1"))
        # Before root closure, reading the result must complain.
        with self.assertRaises(Exception):
            agg.result()
        agg.feed(ScopeClosed("root"))
        self.assertIs(agg.result(), err)
        self.assertEqual(agg.result("s1"), err)


if __name__ == "__main__":
    unittest.main()
