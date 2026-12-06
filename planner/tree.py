"""Rooted tree model and input parsing.

Three input layouts are accepted:

1. ``{"nodes": [{"id": "a", "parent": null}, ...]}``
2. ``{"root": "r", "children": {"r": ["a", "b"], ...}}``
3. ``{"parents": {"r": null, "a": "r", ...}}``

The tree is validated eagerly: exactly one root, every parent reference must
resolve, and every node must be reachable from the root (which also rejects
cycles and detached components).  All traversals are iterative so deep trees
do not hit Python's recursion limit.
"""

from __future__ import annotations

from typing import Any, Mapping

from .common import PlannerError


class Tree:
    """Validated rooted tree with precomputed subtree leaves and ancestors."""

    def __init__(self, parent: Mapping[str, str | None]):
        if not parent:
            raise PlannerError("tree must contain at least one node")

        self.parent: dict[str, str | None] = dict(parent)
        roots = [node for node, p in self.parent.items() if p is None]
        if len(roots) != 1:
            raise PlannerError(
                f"expected exactly one root node, found {sorted(roots)!r}"
            )
        self.root: str = roots[0]

        for node, p in self.parent.items():
            if p is not None and p not in self.parent:
                raise PlannerError(
                    f"node {node!r} references unknown parent {p!r}"
                )

        self.children: dict[str, list[str]] = {node: [] for node in self.parent}
        for node, p in self.parent.items():
            if p is not None:
                self.children[p].append(node)

        # Iterative preorder traversal; reversed preorder is a valid postorder
        # because every descendant always appears after its ancestor.
        preorder: list[str] = []
        seen: set[str] = set()
        stack: list[str] = [self.root]
        while stack:
            node = stack.pop()
            if node in seen:  # defensive: parent-map cycles cannot reach here
                raise PlannerError(f"cycle detected at node {node!r}")
            seen.add(node)
            preorder.append(node)
            for child in reversed(self.children[node]):
                stack.append(child)

        unreachable = set(self.parent) - seen
        if unreachable:
            raise PlannerError(
                "nodes unreachable from root (detached component or cycle): "
                f"{sorted(unreachable)!r}"
            )

        self.preorder: list[str] = preorder
        self.index: dict[str, int] = {node: i for i, node in enumerate(preorder)}

        self.depth: dict[str, int] = {self.root: 0}
        # Strict ancestors only (the node itself is handled separately).
        self.ancestors: dict[str, frozenset[str]] = {self.root: frozenset()}
        for node in preorder[1:]:
            p = self.parent[node]
            assert p is not None
            self.depth[node] = self.depth[p] + 1
            self.ancestors[node] = self.ancestors[p] | {p}

        self.leaves: list[str] = [
            node for node in preorder if not self.children[node]
        ]
        self.leaf_set: set[str] = set(self.leaves)

        self.subtree_leaves: dict[str, frozenset[str]] = {}
        for node in reversed(preorder):
            if not self.children[node]:
                self.subtree_leaves[node] = frozenset({node})
            else:
                collected: set[str] = set()
                for child in self.children[node]:
                    collected |= self.subtree_leaves[child]
                self.subtree_leaves[node] = frozenset(collected)

    def is_ancestor_or_self(self, ancestor: str, node: str) -> bool:
        """True iff ``ancestor`` lies on the root-to-``node`` path."""

        return ancestor == node or ancestor in self.ancestors[node]

    def order_key(self, node: str) -> int:
        return self.index[node]


def build_tree(spec: Any) -> Tree:
    """Construct a :class:`Tree` from one of the supported JSON layouts."""

    if not isinstance(spec, Mapping):
        raise PlannerError("tree spec must be an object")

    if isinstance(spec.get("nodes"), list):
        parent: dict[str, str | None] = {}
        for entry in spec["nodes"]:
            if not isinstance(entry, Mapping) or "id" not in entry:
                raise PlannerError("each node entry requires an 'id' field")
            node_id = str(entry["id"])
            if node_id in parent:
                raise PlannerError(f"duplicate node id {node_id!r}")
            raw_parent = entry.get("parent")
            parent[node_id] = None if raw_parent is None else str(raw_parent)
        return Tree(parent)

    if isinstance(spec.get("children"), Mapping):
        children = spec["children"]
        all_ids: set[str] = set(children)
        for kids in children.values():
            if not isinstance(kids, list):
                raise PlannerError("tree.children values must be lists")
            all_ids.update(str(kid) for kid in kids)
        child_ids = {
            str(kid) for kids in children.values() for kid in kids
        }
        parent = {node: None for node in all_ids}
        for raw_parent, kids in children.items():
            for kid in kids:
                parent[str(kid)] = str(raw_parent)
        root = spec.get("root")
        if root is not None:
            root = str(root)
            if root not in parent:
                raise PlannerError(f"declared root {root!r} is not a node")
            parent[root] = None
        else:
            inferred = [node for node in all_ids if node not in child_ids]
            if len(inferred) != 1:
                raise PlannerError(
                    "cannot infer a unique root from children map; "
                    f"candidates: {sorted(inferred)!r}"
                )
        return Tree(parent)

    if isinstance(spec.get("parents"), Mapping):
        parent = {
            str(node): (None if p is None else str(p))
            for node, p in spec["parents"].items()
        }
        return Tree(parent)

    raise PlannerError(
        "unrecognized tree layout: provide 'nodes', 'children' or 'parents'"
    )
