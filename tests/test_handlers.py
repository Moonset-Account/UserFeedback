"""Handler split/drain/reraise semantics and malformed-stream detection."""

import unittest

from scopegroup import (
    CleanupDone,
    Created,
    ErrorTree,
    ExternalCancellation,
    ExternalCancel,
    MalformedEventStream,
    Raised,
    ScopeClosed,
    ScopeAggregator,
    aggregate_events,
    drain,
    reraise,
    split_tree,
)

from _helpers import Boom, CleanupBoom, Timeout


def finish(node_id):
    return CleanupDone(node_id=node_id)


def build_mixed_tree():
    # root
    #   t1 -> Boom
    #   s1 (scope)
    #     t2 -> Timeout
    #     t3 -> CleanupBoom (cleanup failure)
    #   t4 -> ExternalCancellation
    boom = Boom("boom")
    timeout = Timeout("timeout")
    cleanup = CleanupBoom("cleanup")
    events = [
        Created("t1", "root"),
        Created("s1", "root", is_scope=True),
        Created("t2", "s1"),
        Created("t3", "s1"),
        Created("t4", "root"),
        Raised("t1", boom),
        finish("t1"),
        Raised("t2", timeout),
        finish("t2"),
        CleanupDone("t3", error=cleanup),
        ExternalCancel("t4"),
        finish("t4"),
        ScopeClosed("s1"),
    ]
    tree, agg = aggregate_events(events)
    return tree, agg, boom, timeout, cleanup


class SplitTests(unittest.TestCase):
    def test_split_by_category_preserves_topology(self):
        tree, _, boom, timeout, cleanup = build_mixed_tree()
        matched, remaining = split_tree(
            tree, lambda e: isinstance(e, (Timeout, CleanupBoom))
        )
        # Matched side keeps the root->s1 nesting topology; s1 still has two
        # leaves so its wrapper survives, while the root wrapper survives
        # because it contains a nested group (not a singleton bare leaf).
        self.assertEqual(
            matched,
            ErrorTree("root", [ErrorTree("s1", [timeout, cleanup])]),
        )
        # Remaining side: root keeps boom and the external cancellation,
        # s1 disappears entirely (empty wrapper pruned).
        self.assertEqual(
            remaining,
            ErrorTree("root", [boom, remaining.errors[1]]),
        )
        self.assertIsInstance(remaining.errors[1], ExternalCancellation)

    def test_split_everything_and_nothing(self):
        tree, _, boom, _, _ = build_mixed_tree()
        all_matched, nothing = split_tree(tree, lambda e: True)
        self.assertEqual(all_matched, tree)
        self.assertIsNone(nothing)

        none_matched, all_remaining = split_tree(tree, lambda e: False)
        self.assertIsNone(none_matched)
        self.assertEqual(all_remaining, tree)

    def test_split_bare_leaf(self):
        err = Boom("alone")
        events = [Created("t1", "root"), Raised("t1", err), finish("t1")]
        tree, _ = aggregate_events(events)
        self.assertIs(tree, err)
        matched, remaining = split_tree(tree, lambda e: isinstance(e, Boom))
        self.assertIs(matched, err)
        self.assertIsNone(remaining)

    def test_split_none(self):
        self.assertEqual(split_tree(None, lambda e: True), (None, None))

    def test_split_flattens_singleton_groups(self):
        # t1 Boom, t2 Timeout: taking only Boom leaves t2's single leaf,
        # which must be returned as a bare leaf rather than a root wrapper.
        boom = Boom("b")
        timeout = Timeout("t")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            Raised("t1", boom),
            finish("t1"),
            Raised("t2", timeout),
            finish("t2"),
        ]
        tree, _ = aggregate_events(events)
        matched, remaining = split_tree(tree, lambda e: isinstance(e, Boom))
        self.assertIs(matched, boom)
        self.assertIs(remaining, timeout)

    def test_drain_invokes_handler_and_returns_remaining(self):
        tree, _, boom, timeout, cleanup = build_mixed_tree()
        taken = []
        remaining = drain(
            tree,
            lambda e: isinstance(e, CleanupBoom),
            handler=lambda leaves: taken.extend(leaves),
        )
        self.assertEqual(taken, [cleanup])
        # Cleanup leaf removed from s1's subtree; s1 still holds the timeout,
        # and the nested topology is retained.
        s1 = remaining.errors[1]
        self.assertIsInstance(s1, ErrorTree)
        self.assertEqual(s1.owner_id, "s1")
        self.assertEqual(s1.leaves(), [timeout])

    def test_drain_without_handler(self):
        tree, _, _, _, _ = build_mixed_tree()
        remaining = drain(tree, lambda e: isinstance(e, ExternalCancellation))
        self.assertNotIn(
            ExternalCancellation,
            [type(leaf) for leaf in remaining.leaves()],
        )

    def test_reraise_none_is_noop(self):
        reraise(None)  # must not raise

    def test_reraise_bare_leaf(self):
        err = Boom("x")
        with self.assertRaises(Boom):
            reraise(err)

    def test_reraise_tree_as_exception_group(self):
        boom = Boom("b")
        timeout = Timeout("t")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            Raised("t1", boom),
            finish("t1"),
            Raised("t2", timeout),
            finish("t2"),
        ]
        tree, _ = aggregate_events(events)
        with self.assertRaises(ExceptionGroup) as ctx:
            reraise(tree)
        group = ctx.exception
        self.assertEqual(group.exceptions, (boom, timeout))
        self.assertEqual(group.message, "structured errors under 'root'")

    def test_reraise_nested_tree_preserves_nesting(self):
        tree, _, _, timeout, cleanup = build_mixed_tree()
        with self.assertRaises(ExceptionGroup) as ctx:
            reraise(tree)
        group = ctx.exception
        # Second entry is the nested group for scope s1.
        nested = group.exceptions[1]
        self.assertIsInstance(nested, ExceptionGroup)
        self.assertEqual(nested.exceptions, (timeout, cleanup))

    def test_typical_handle_some_reraise_rest_flow(self):
        tree, _, boom, timeout, _ = build_mixed_tree()
        # Handler takes all timeouts, rest must be re-raised.
        taken = []
        remaining = drain(
            tree,
            lambda e: isinstance(e, Timeout),
            handler=lambda leaves: taken.extend(leaves),
        )
        self.assertEqual(taken, [timeout])
        with self.assertRaises(ExceptionGroup) as ctx:
            reraise(remaining)

        def all_leaves(exc):
            out = []
            for entry in exc.exceptions:
                if isinstance(entry, ExceptionGroup):
                    out.extend(all_leaves(entry))
                else:
                    out.append(entry)
            return out

        leaf_types = [type(leaf) for leaf in all_leaves(ctx.exception)]
        self.assertNotIn(Timeout, leaf_types)
        self.assertIn(Boom, leaf_types)
        self.assertIn(CleanupBoom, leaf_types)
        self.assertIn(ExternalCancellation, leaf_types)


class MalformedStreamTests(unittest.TestCase):
    def test_unknown_parent(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        with self.assertRaises(MalformedEventStream):
            agg.feed(Created("t1", "ghost"))

    def test_duplicate_node_id(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        agg.feed(Created("t1", "root"))
        with self.assertRaises(MalformedEventStream):
            agg.feed(Created("t1", "root"))

    def test_root_must_be_scope(self):
        agg = ScopeAggregator()
        with self.assertRaises(MalformedEventStream):
            agg.feed(Created("root", None, is_scope=False))

    def test_task_missing_cleanup_before_close(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        agg.feed(Created("t1", "root"))
        with self.assertRaises(MalformedEventStream):
            agg.feed(ScopeClosed("root"))

    def test_nested_scope_not_closed(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        agg.feed(Created("s1", "root", is_scope=True))
        with self.assertRaises(MalformedEventStream):
            agg.feed(ScopeClosed("root"))

    def test_duplicate_cleanup(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        agg.feed(Created("t1", "root"))
        agg.feed(CleanupDone("t1"))
        with self.assertRaises(MalformedEventStream):
            agg.feed(CleanupDone("t1"))

    def test_cleanup_on_scope_rejected(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        with self.assertRaises(MalformedEventStream):
            agg.feed(CleanupDone("root"))

    def test_scope_closed_on_task_rejected(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        agg.feed(Created("t1", "root"))
        with self.assertRaises(MalformedEventStream):
            agg.feed(ScopeClosed("t1"))

    def test_raised_on_unknown_node(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        with self.assertRaises(MalformedEventStream):
            agg.feed(Raised("ghost", Boom("x")))

    def test_unknown_event_type(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        with self.assertRaises(MalformedEventStream):
            agg.feed(object())

    def test_result_before_close_rejected(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        with self.assertRaises(MalformedEventStream):
            agg.result()

    def test_owner_of_unknown_error(self):
        agg = ScopeAggregator()
        agg.feed(Created("root", None, is_scope=True))
        agg.feed(ScopeClosed("root"))
        with self.assertRaises(MalformedEventStream):
            agg.owner_of(Boom("not in tree"))


if __name__ == "__main__":
    unittest.main()
