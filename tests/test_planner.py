"""Offline unit tests for the token issuance planner.

Run with the standard library only::

    python -m unittest discover -s tests -v

The optimality tests contain an independent brute-force solver over all
rotation subsets so that the planner's lexicographic objective is checked
rather than merely re-derived from the implementation.
"""

from __future__ import annotations

import itertools
import random
import unittest

from planner import PlannerError, plan
from planner.tree import build_tree


def chain_tree(depth: int) -> dict:
    """Root r0 -> r1 -> ... -> r(depth-1)."""

    return {
        "nodes": [
            {"id": f"r{i}", "parent": None if i == 0 else f"r{i - 1}"}
            for i in range(depth)
        ]
    }


def sample_tree() -> dict:
    #              root
    #             /    \
    #            a      b
    #           / \     |
    #          a1 a2    b1
    #         / \       / \
    #       a11 a12   b11 b12
    return {
        "nodes": [
            {"id": "root", "parent": None},
            {"id": "a", "parent": "root"},
            {"id": "b", "parent": "root"},
            {"id": "a1", "parent": "a"},
            {"id": "a2", "parent": "a"},
            {"id": "b1", "parent": "b"},
            {"id": "a11", "parent": "a1"},
            {"id": "a12", "parent": "a1"},
            {"id": "b11", "parent": "b1"},
            {"id": "b12", "parent": "b1"},
        ]
    }


ALL_LEAVES = ["a11", "a12", "a2", "b11", "b12"]


def brute_force_optimum(tree_spec, authorized, old_tokens, now=1000):
    """Independent reference solver returning (rotations, new_token_count)."""

    tree = build_tree(tree_spec)
    authorized = set(authorized)

    live_unsafe_nodes: set[str] = set()
    live_safe_tokens: list[tuple[str, str]] = []
    for tok in old_tokens:
        if tok["expires_at"] <= now:
            continue
        leaves = tree.subtree_leaves[tok["node"]]
        if leaves <= authorized:
            live_safe_tokens.append((tok["token_id"], tok["node"]))
        else:
            live_unsafe_nodes.add(tok["node"])

    unsafe_nodes = sorted(live_unsafe_nodes, key=tree.index.get)
    safe_nodes = {
        node
        for node in tree.preorder
        if tree.subtree_leaves[node] <= authorized
    }
    maximal_safe = [
        node
        for node in safe_nodes
        if tree.parent[node] is None or tree.parent[node] not in safe_nodes
    ]

    best: tuple[int, int] | None = None
    for size in range(len(unsafe_nodes) + 1):
        for subset in itertools.combinations(unsafe_nodes, size):
            rotated = set(subset)
            # Validity: every live unsafe node lies in some rotated subtree.
            if not all(
                any(tree.is_ancestor_or_self(r, u) for r in rotated)
                for u in unsafe_nodes
            ):
                continue

            reused_leaves: set[str] = set()
            for _token_id, node in live_safe_tokens:
                if any(tree.is_ancestor_or_self(r, node) for r in rotated):
                    continue  # invalidated by the rotation
                reused_leaves |= tree.subtree_leaves[node]

            new_count = sum(
                1
                for node in maximal_safe
                if tree.subtree_leaves[node] - reused_leaves
            )
            candidate = (len(rotated), new_count)
            if best is None or candidate < best:
                best = candidate
        if best is not None:
            return best
    return best


class TreeParsingTests(unittest.TestCase):
    def test_three_equivalent_layouts(self) -> None:
        nodes_layout = sample_tree()
        children_layout = {
            "root": "root",
            "children": {
                "root": ["a", "b"],
                "a": ["a1", "a2"],
                "b": ["b1"],
                "a1": ["a11", "a12"],
                "b1": ["b11", "b12"],
            },
        }
        parents_layout = {
            "parents": {
                "root": None,
                "a": "root",
                "b": "root",
                "a1": "a",
                "a2": "a",
                "b1": "b",
                "a11": "a1",
                "a12": "a1",
                "b11": "b1",
                "b12": "b1",
            }
        }
        trees = [
            build_tree(spec)
            for spec in (nodes_layout, children_layout, parents_layout)
        ]
        for tree in trees[1:]:
            self.assertEqual(tree.preorder, trees[0].preorder)
            self.assertEqual(tree.leaves, ALL_LEAVES)
            self.assertEqual(
                tree.subtree_leaves["a1"], frozenset({"a11", "a12"})
            )

    def test_rejects_multiple_roots(self) -> None:
        with self.assertRaises(PlannerError):
            build_tree(
                {
                    "nodes": [
                        {"id": "x", "parent": None},
                        {"id": "y", "parent": None},
                    ]
                }
            )

    def test_rejects_dangling_parent(self) -> None:
        with self.assertRaises(PlannerError):
            build_tree({"nodes": [{"id": "x", "parent": "ghost"}]})

    def test_rejects_cycle(self) -> None:
        with self.assertRaises(PlannerError):
            build_tree(
                {
                    "nodes": [
                        {"id": "x", "parent": "y"},
                        {"id": "y", "parent": "x"},
                    ]
                }
            )

    def test_rejects_duplicate_node_id(self) -> None:
        with self.assertRaises(PlannerError):
            build_tree(
                {
                    "nodes": [
                        {"id": "x", "parent": None},
                        {"id": "x", "parent": "x"},
                    ]
                }
            )


class BasicPlanningTests(unittest.TestCase):
    def test_no_old_tokens_uses_maximal_safe_nodes(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                "authorized_leaves": ["a11", "a12", "a2", "b11"],
                "now": 1000,
            }
        )
        self.assertEqual(len(result.rotations), 0)
        # Maximal safe nodes: 'a' (covers a11,a12,a2) and 'b11'.
        nodes = {t.node for t in result.new_tokens}
        self.assertEqual(nodes, {"a", "b11"})
        self.assertEqual(len(result.new_tokens), 2)
        self._assert_table_invariants(result)

    def test_single_root_token_covers_everything_when_fully_authorized(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                "authorized_leaves": ALL_LEAVES,
                "old_tokens": [
                    {"token_id": "root-tok", "node": "root", "expires_at": 2000}
                ],
                "now": 1000,
            }
        )
        self.assertEqual(result.rotations, [])
        self.assertEqual(result.new_tokens, [])
        self.assertEqual([t.token_id for t in result.reused], ["root-tok"])
        self._assert_table_invariants(result)

    def test_safe_live_token_is_reused_and_saves_new_issuance(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                "authorized_leaves": ["a11", "a12", "b11"],
                "old_tokens": [
                    {"token_id": "a1-tok", "node": "a1", "expires_at": 2000}
                ],
                "now": 1000,
            }
        )
        self.assertEqual(result.rotations, [])
        self.assertEqual([t.token_id for t in result.reused], ["a1-tok"])
        # a1's leaves are already covered; remaining maximal safe node is b11.
        self.assertEqual([t.node for t in result.new_tokens], ["b11"])
        self._assert_table_invariants(result)

    def test_expired_token_covers_nothing_and_needs_no_rotation(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                "authorized_leaves": ["a11", "a12"],
                "old_tokens": [
                    # Expired and unsafe (subtree includes unauthorized a2).
                    {"token_id": "stale", "node": "a", "expires_at": 999}
                ],
                "now": 1000,
            }
        )
        self.assertEqual(result.rotations, [])
        self.assertEqual(result.reused, [])
        view = result.old_tokens[0]
        self.assertTrue(view.expired)
        self.assertFalse(view.safe)
        # A new token is still needed at the maximal safe node a1.
        self.assertEqual([t.node for t in result.new_tokens], ["a1"])
        rows = {r.leaf: r for r in result.leaf_rows}
        self.assertEqual(rows["a11"].blocked_expired, ["stale"])
        self.assertEqual(rows["a11"].covered_by_new, ["new-1"])
        self._assert_table_invariants(result)

    def test_expired_boundary_is_strictly_greater_than_now(self) -> None:
        result = plan(
            {
                "tree": chain_tree(2),
                "authorized_leaves": ["r1"],
                "old_tokens": [
                    {"token_id": "boundary", "node": "r0", "expires_at": 1000}
                ],
                "now": 1000,
            }
        )
        # expires_at == now => expired, so no rotation, but no reuse either.
        self.assertEqual(result.rotations, [])
        self.assertTrue(result.old_tokens[0].expired)
        self.assertEqual(result.reused, [])

    def test_iso8601_time_strings_are_supported(self) -> None:
        result = plan(
            {
                "tree": chain_tree(2),
                "authorized_leaves": ["r1"],
                "old_tokens": [
                    {
                        "token_id": "future",
                        "node": "r1",
                        "expires_at": "2030-01-01T00:00:00Z",
                    },
                    {
                        "token_id": "past",
                        "node": "r1",
                        "expires_at": "2000-01-01T00:00:00Z",
                    },
                ],
                "now": "2026-12-07T00:00:00Z",
            }
        )
        by_id = {t.token_id: t for t in result.old_tokens}
        self.assertTrue(by_id["future"].reusable)
        self.assertTrue(by_id["past"].expired)
        self.assertEqual(result.new_tokens, [])


class RotationTests(unittest.TestCase):
    def test_unsafe_live_token_forces_rotation_and_replacement(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                # Revoke b11/b12 so the root token becomes unsafe; the a1
                # token is safe but dies because it sits in root's subtree.
                "authorized_leaves": ["a11", "a12", "a2"],
                "old_tokens": [
                    {"token_id": "root-old", "node": "root", "expires_at": 2000},
                    {"token_id": "a1-old", "node": "a1", "expires_at": 2000},
                ],
                "now": 1000,
            }
        )
        self.assertEqual([r.node for r in result.rotations], ["root"])
        rotation = result.rotations[0]
        self.assertEqual(rotation.invalidates_tokens, ["a1-old", "root-old"])
        self.assertEqual(result.reused, [])
        # Maximal safe node 'a' replaces both tokens with one new token.
        self.assertEqual([t.node for t in result.new_tokens], ["a"])
        self.assertEqual(result.new_tokens[0].generation, 1)
        rows = {r.leaf: r for r in result.leaf_rows}
        self.assertEqual(
            sorted(rows["a11"].blocked_rotated), ["a1-old", "root-old"]
        )
        self.assertEqual(rows["b11"].covered_by_new, [])
        self.assertFalse(rows["b11"].authorized)
        self._assert_table_invariants(result)

    def test_nested_unsafe_tokens_rotate_only_the_topmost(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                # Revoke a12: tokens at root, a and a1 are all unsafe; a2 safe.
                "authorized_leaves": ["a11", "a2", "b11", "b12"],
                "old_tokens": [
                    {"token_id": "t-root", "node": "root", "expires_at": 2000},
                    {"token_id": "t-a", "node": "a", "expires_at": 2000},
                    {"token_id": "t-a1", "node": "a1", "expires_at": 2000},
                    {"token_id": "t-a2", "node": "a2", "expires_at": 2000},
                ],
                "now": 1000,
            }
        )
        self.assertEqual([r.node for r in result.rotations], ["root"])
        self.assertEqual(
            result.rotations[0].invalidates_tokens,
            ["t-a", "t-a1", "t-a2", "t-root"],
        )
        self.assertEqual(result.reused, [])
        new_nodes = [t.node for t in result.new_tokens]
        # Maximal safe nodes under the new authorization: a11, a2, b.
        # Preorder visits a11 (under a1) before a2.
        self.assertEqual(new_nodes, ["a11", "a2", "b"])
        self.assertTrue(all(t.generation == 1 for t in result.new_tokens))
        self._assert_table_invariants(result)

    def test_disjoint_unsafe_tokens_require_two_rotations(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                "authorized_leaves": ["a11", "a12", "b11"],
                "old_tokens": [
                    {"token_id": "t-a", "node": "a", "expires_at": 2000},
                    {"token_id": "t-b", "node": "b", "expires_at": 2000},
                ],
                "now": 1000,
            }
        )
        # a is unsafe (a2 unauthorized), b is unsafe (b12 unauthorized).
        self.assertEqual([r.node for r in result.rotations], ["a", "b"])
        self.assertEqual(result.reused, [])
        new_nodes = [t.node for t in result.new_tokens]
        self.assertEqual(new_nodes, ["a1", "b11"])
        self._assert_table_invariants(result)

    def test_rotation_preserves_safe_token_outside_subtree(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                # Revoking a12 makes the a1 token out of bounds; the b1 token
                # stays safe because both b leaves remain authorized.
                "authorized_leaves": ["a11", "b11", "b12"],
                "old_tokens": [
                    {"token_id": "t-a1", "node": "a1", "expires_at": 2000},
                    {"token_id": "t-b1", "node": "b1", "expires_at": 2000},
                ],
                "now": 1000,
            }
        )
        self.assertEqual([r.node for r in result.rotations], ["a1"])
        self.assertEqual(result.rotations[0].invalidates_tokens, ["t-a1"])
        self.assertEqual([t.token_id for t in result.reused], ["t-b1"])
        # a11 is the maximal safe node replacing the rotated token; the b
        # subtree is fully covered by the reused token and needs nothing new.
        self.assertEqual([t.node for t in result.new_tokens], ["a11"])
        self.assertEqual(result.new_tokens[0].generation, 1)
        self._assert_table_invariants(result)

    def test_empty_authorization_rotates_unsafe_and_issues_nothing(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                "authorized_leaves": [],
                "old_tokens": [
                    {"token_id": "t-root", "node": "root", "expires_at": 2000},
                    {"token_id": "stale", "node": "b", "expires_at": 500},
                ],
                "now": 1000,
            }
        )
        self.assertEqual([r.node for r in result.rotations], ["root"])
        self.assertEqual(result.reused, [])
        self.assertEqual(result.new_tokens, [])
        # Every leaf is unauthorized, so none may have active coverage.
        for row in result.leaf_rows:
            self.assertFalse(row.authorized)
            self.assertEqual(row.covered_by_old, [])
            self.assertEqual(row.covered_by_new, [])
        self._assert_table_invariants(result)

    def test_generation_bumped_only_inside_rotated_subtree(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                # a12 revoked: the a1 token is unsafe and must rotate.
                "authorized_leaves": ["a11", "b11", "b12"],
                "old_tokens": [
                    {"token_id": "t-a1", "node": "a1", "expires_at": 2000},
                ],
                "now": 1000,
            }
        )
        by_node = {t.node: t for t in result.new_tokens}
        # New token inside the rotated subtree carries generation 1...
        self.assertEqual(by_node["a11"].generation, 1)
        # ...the replacement on the untouched b subtree stays generation 0.
        self.assertEqual(by_node["b1"].generation, 0)

    def _assert_table_invariants(self, result) -> None:
        table = {row.leaf: row for row in result.leaf_rows}
        # Re-derive coverage purely from the leaf table.
        for leaf, row in table.items():
            if row.authorized:
                self.assertTrue(
                    row.covered_by_old or row.covered_by_new,
                    f"authorized leaf {leaf} uncovered",
                )
            else:
                self.assertEqual(row.covered_by_old, [])
                self.assertEqual(row.covered_by_new, [])


class ValidationTests(unittest.TestCase):
    def test_unknown_authorized_leaf_rejected(self) -> None:
        with self.assertRaises(PlannerError):
            plan({"tree": sample_tree(), "authorized_leaves": ["ghost"]})

    def test_unknown_token_node_rejected(self) -> None:
        with self.assertRaises(PlannerError):
            plan(
                {
                    "tree": sample_tree(),
                    "old_tokens": [
                        {"token_id": "x", "node": "ghost", "expires_at": 1}
                    ],
                }
            )

    def test_duplicate_token_id_rejected(self) -> None:
        with self.assertRaises(PlannerError):
            plan(
                {
                    "tree": sample_tree(),
                    "old_tokens": [
                        {"token_id": "dup", "node": "a11", "expires_at": 2000},
                        {"token_id": "dup", "node": "a12", "expires_at": 2000},
                    ],
                }
            )

    def test_missing_tree_rejected(self) -> None:
        with self.assertRaises(PlannerError):
            plan({"authorized_leaves": []})

    def test_single_node_tree(self) -> None:
        result = plan({"tree": {"nodes": [{"id": "only", "parent": None}]}})
        self.assertEqual(result.new_tokens, [])
        result2 = plan(
            {
                "tree": {"nodes": [{"id": "only", "parent": None}]},
                "authorized_leaves": ["only"],
            }
        )
        self.assertEqual([t.node for t in result2.new_tokens], ["only"])
        for row in result2.leaf_rows:
            if row.authorized:
                self.assertTrue(row.covered_by_old or row.covered_by_new)


class RandomizedOptimalityTests(unittest.TestCase):
    """Compare the planner against exhaustive enumeration on random trees."""

    def setUp(self) -> None:
        self.rng = random.Random(20261207)

    def _random_request(self) -> tuple[dict, dict]:
        n = self.rng.randint(1, 8)
        nodes = [{"id": "n0", "parent": None}]
        for i in range(1, n):
            nodes.append(
                {"id": f"n{i}", "parent": f"n{self.rng.randrange(i)}"}
            )
        tree_spec = {"nodes": nodes}
        tree = build_tree(tree_spec)

        leaves = tree.leaves
        authorized = {
            leaf for leaf in leaves if self.rng.random() < 0.6
        }
        now = 1000
        old_tokens = []
        token_counter = 0
        for node in tree.preorder:
            if self.rng.random() < 0.6:
                token_counter += 1
                # 30% expired, otherwise live.
                expires = 500 if self.rng.random() < 0.3 else 2000
                old_tokens.append(
                    {
                        "token_id": f"tok{token_counter}",
                        "node": node,
                        "expires_at": expires,
                    }
                )
        request = {
            "tree": tree_spec,
            "authorized_leaves": sorted(authorized),
            "old_tokens": old_tokens,
            "now": now,
        }
        return tree_spec, request

    def test_matches_brute_force_lexicographic_optimum(self) -> None:
        for _ in range(60):
            tree_spec, request = self._random_request()
            result = plan(request)
            expected = brute_force_optimum(
                tree_spec,
                request["authorized_leaves"],
                request["old_tokens"],
                now=request["now"],
            )
            self.assertIsNotNone(expected)
            actual = (len(result.rotations), len(result.new_tokens))
            self.assertEqual(
                actual,
                expected,
                msg=(
                    f"suboptimal plan for request {request!r}: "
                    f"got {actual}, brute force says {expected}"
                ),
            )
            # Independently re-check the leaf table on every random case.
            for row in result.leaf_rows:
                if row.authorized:
                    self.assertTrue(row.covered_by_old or row.covered_by_new)
                else:
                    self.assertEqual(row.covered_by_old, [])
                    self.assertEqual(row.covered_by_new, [])


class SerializationTests(unittest.TestCase):
    def test_output_dict_shape_and_table_completeness(self) -> None:
        result = plan(
            {
                "tree": sample_tree(),
                "authorized_leaves": ["a11", "b11"],
                "old_tokens": [
                    {"token_id": "t-a", "node": "a", "expires_at": 2000}
                ],
                "now": 1000,
            }
        )
        payload = result.to_dict()
        self.assertEqual(
            set(payload),
            {
                "summary",
                "rotations",
                "new_tokens",
                "reused_tokens",
                "old_token_report",
                "leaf_authorization",
            },
        )
        self.assertEqual(payload["summary"]["rotations"], 1)
        self.assertEqual(payload["summary"]["new_tokens"], 2)
        self.assertEqual(payload["summary"]["reused_tokens"], 0)
        self.assertEqual(payload["summary"]["authorized_leaf_count"], 2)

        table = {row["leaf"]: row for row in payload["leaf_authorization"]}
        self.assertEqual(set(table), set(ALL_LEAVES))
        # The unsafe 'a' token shows up as rotated-blocked on every a leaf.
        for leaf in ("a11", "a12", "a2"):
            self.assertEqual(table[leaf]["blocked_rotated"], ["t-a"])
        self.assertTrue(table["a11"]["authorized"])
        self.assertFalse(table["a2"]["authorized"])
        self.assertEqual(table["a2"]["covered_by_new"], [])

        report = {row["token_id"]: row for row in payload["old_token_report"]}
        self.assertFalse(report["t-a"]["safe"])
        self.assertEqual(report["t-a"]["invalidated_by"], "a")
        self.assertEqual(
            report["t-a"]["covered_leaves"], ["a11", "a12", "a2"]
        )


if __name__ == "__main__":
    unittest.main()
