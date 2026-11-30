"""Tree construction: happy path, creation order, same-beat finish, pruning."""

import unittest

from scopegroup import (
    CleanupDone,
    Created,
    ErrorTree,
    Raised,
    ScopeClosed,
    aggregate_events,
)

from _helpers import Boom, CleanupBoom, Timeout


def finish(node_id):
    return CleanupDone(node_id=node_id)


class BuildTreeTests(unittest.TestCase):
    def test_all_success_returns_none(self):
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            finish("t1"),
            finish("t2"),
        ]
        tree, agg = aggregate_events(events)
        self.assertIsNone(tree)
        self.assertTrue(agg.is_finished("t1"))
        self.assertTrue(agg.is_closed("root"))

    def test_single_bare_error_is_flattened(self):
        err = Boom("one")
        events = [
            Created("t1", "root"),
            Raised("t1", err),
            finish("t1"),
        ]
        tree, agg = aggregate_events(events)
        # A group with one bare leaf must not leave a wrapper layer.
        self.assertIs(tree, err)
        self.assertEqual(agg.owner_of(err), "t1")

    def test_two_sibling_same_beat_ordered_by_creation(self):
        # t1 is created first but its failure event arrives last ("same beat").
        e1 = Boom("first-created")
        e2 = Timeout("second-created")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            Raised("t2", e2),
            finish("t2"),
            Raised("t1", e1),
            finish("t1"),
        ]
        tree, _ = aggregate_events(events)
        expected = ErrorTree("root", [e1, e2])
        self.assertEqual(tree, expected)
        self.assertEqual(tree.leaves(), [e1, e2])

    def test_reverse_finish_order_still_creation_order(self):
        errors = [Boom(str(i)) for i in range(4)]
        events = [Created(f"t{i}", "root") for i in range(4)]
        for i in reversed(range(4)):
            events.append(Raised(f"t{i}", errors[i]))
            events.append(finish(f"t{i}"))
        tree, _ = aggregate_events(events)
        self.assertEqual(tree.leaves(), errors)

    def test_nested_scope_group_keeps_identity(self):
        a = Boom("a")
        b = Timeout("b")
        events = [
            Created("s1", "root", is_scope=True),
            Created("t1", "s1"),
            Created("t2", "s1"),
            Created("t3", "root"),
            Raised("t1", a),
            finish("t1"),
            Raised("t2", b),
            finish("t2"),
            ScopeClosed("s1"),
            finish("t3"),
        ]
        tree, agg = aggregate_events(events)
        expected = ErrorTree("root", [ErrorTree("s1", [a, b])])
        self.assertEqual(tree, expected)
        # The nested group survives because it has two leaves.
        self.assertEqual(agg.owner_of(a), "t1")
        self.assertEqual(agg.owner_of(b), "t2")

    def test_nested_scope_single_leaf_flattens_then_root_groups(self):
        a = Boom("a")
        b = Timeout("b")
        events = [
            Created("s1", "root", is_scope=True),
            Created("t1", "s1"),
            Raised("t1", a),
            finish("t1"),
            ScopeClosed("s1"),
            Created("t2", "root"),
            Raised("t2", b),
            finish("t2"),
        ]
        tree, _ = aggregate_events(events)
        # s1 had a single bare leaf -> flattened, so root owns both leaves
        # directly, still in creation order (s1 subtree before t2).
        expected = ErrorTree("root", [a, b])
        self.assertEqual(tree, expected)

    def test_empty_subtrees_leave_no_wrapper(self):
        err = Boom("x")
        events = [
            Created("s1", "root", is_scope=True),
            Created("t1", "s1"),
            finish("t1"),
            ScopeClosed("s1"),
            Created("t2", "root"),
            Raised("t2", err),
            finish("t2"),
        ]
        tree, _ = aggregate_events(events)
        # s1 contributes nothing; only t2's bare leaf survives.
        self.assertIs(tree, err)

    def test_multiple_errors_on_one_task_keep_event_order(self):
        e1 = Boom("first")
        e2 = Boom("second")
        events = [
            Created("t1", "root"),
            Raised("t1", e1),
            Raised("t1", e2),
            finish("t1"),
        ]
        tree, _ = aggregate_events(events)
        # A task never creates its own wrapper: both leaves live in the
        # enclosing scope's group, in event order.
        expected = ErrorTree("root", [e1, e2])
        self.assertEqual(tree, expected)

    def test_cleanup_error_stays_in_owning_subtree(self):
        body = Boom("body")
        cleanup = CleanupBoom("cleanup")
        other = Timeout("sibling")
        events = [
            Created("t1", "root"),
            Created("t2", "root"),
            Raised("t1", body),
            CleanupDone("t1", error=cleanup),
            Raised("t2", other),
            finish("t2"),
        ]
        tree, agg = aggregate_events(events)
        # t1's body error and its cleanup error stay together in the enclosing
        # scope's group (tasks introduce no wrapper), before t2's leaf;
        # ownership of each leaf is still attributed to its task.
        expected = ErrorTree("root", [body, cleanup, other])
        self.assertEqual(tree, expected)
        self.assertEqual(agg.owner_of(cleanup), "t1")
        self.assertEqual(agg.owner_of(body), "t1")
        self.assertEqual(agg.owner_of(other), "t2")

    def test_cleanup_only_error_is_bare_leaf(self):
        cleanup = CleanupBoom("only cleanup failed")
        events = [
            Created("t1", "root"),
            CleanupDone("t1", error=cleanup),
        ]
        tree, agg = aggregate_events(events)
        self.assertIs(tree, cleanup)
        self.assertEqual(agg.owner_of(cleanup), "t1")

    def test_creation_order_observable(self):
        events = [
            Created("a", "root"),
            Created("s", "root", is_scope=True),
            Created("b", "s"),
            finish("a"),
            finish("b"),
            ScopeClosed("s"),
        ]
        _, agg = aggregate_events(events)
        self.assertEqual(agg.creation_order("root"), 0)
        self.assertEqual(agg.creation_order("a"), 1)
        self.assertEqual(agg.creation_order("s"), 2)
        self.assertEqual(agg.creation_order("b"), 3)
        self.assertEqual(agg.descendants("root"), ["a", "s", "b"])


if __name__ == "__main__":
    unittest.main()
