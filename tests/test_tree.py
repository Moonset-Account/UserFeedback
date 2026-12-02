"""Merkle 树与封存根登记册测试。"""

import unittest

from merkle_range import (
    EMPTY_ROOT,
    RootRegistry,
)
from merkle_range.tree import build_tree, root_digest
from tests.factories import build_setup, key, make_row


class TreeTests(unittest.TestCase):
    def test_empty_tree_uses_fixed_empty_root(self):
        self.assertIsNone(build_tree([]))
        self.assertEqual(len(EMPTY_ROOT), 32)

    def test_duplicate_composite_key_rejected(self):
        rows = [make_row("k", 1), make_row("k", 1, value=2)]
        with self.assertRaises(ValueError):
            build_tree(rows)

    def test_same_business_key_rows_are_distinct_leaves(self):
        rows = [make_row("dup", i) for i in range(5)]
        tree = build_tree(rows)
        self.assertEqual(tree.leaf_count, 5)
        self.assertEqual(tree.min_key, key("dup", 0))
        self.assertEqual(tree.max_key, key("dup", 4))

    def test_tree_sorted_by_business_key_then_row_number(self):
        rows = [
            make_row("b", 9),
            make_row("a", 3),
            make_row("a", 1),
            make_row("b", 2),
        ]
        tree = build_tree(rows)
        leaves = []

        def walk(node):
            if hasattr(node, "left"):
                walk(node.left)
                walk(node.right)
            else:
                leaves.append(node.key)

        walk(tree)
        self.assertEqual(
            leaves,
            [
                key("a", 1),
                key("a", 3),
                key("b", 2),
                key("b", 9),
            ],
        )

    def test_deterministic_root_across_builds(self):
        rows = [make_row("k%d" % i, i) for i in range(7)]
        self.assertEqual(root_digest(build_tree(list(rows))),
                         root_digest(build_tree(list(reversed(rows)))))

    def test_root_changes_when_any_row_changes(self):
        rows = [make_row("k%d" % i, i) for i in range(6)]
        d0 = root_digest(build_tree(rows))
        mutated = [make_row("k3", 3, value=999) if r.business_key == "k3" else r
                   for r in rows]
        self.assertNotEqual(d0, root_digest(build_tree(mutated)))

    def test_registry_seal_and_lookup(self):
        _, registry, _ = build_setup([make_row("k", 1)], version=1)
        seal = registry.get(1)
        self.assertEqual(seal.version, 1)
        self.assertTrue(registry.contains(1, seal.root))
        self.assertFalse(registry.contains(1, b"\x00" * 32))
        with self.assertRaises(Exception):
            registry.get(99)

    def test_registry_rejects_version_reuse(self):
        _, registry, _ = build_setup([make_row("k", 1)], version=1)
        with self.assertRaises(ValueError):
            registry.seal(1, EMPTY_ROOT, "2026-12-03T01:00:00Z")

    def test_registry_rejects_bad_seal_shapes(self):
        registry = RootRegistry()
        with self.assertRaises(ValueError):
            registry.seal(1, b"short", "2026-12-03T00:00:00Z")
        with self.assertRaises(ValueError):
            registry.seal(0, EMPTY_ROOT, "2026-12-03T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
