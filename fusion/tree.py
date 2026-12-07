"""Versioned classification tree.

A :class:`ClassTree` belongs to exactly one version.  Node ids are only
meaningful inside their own version: a different version may reuse the same
node id for a completely different category, and the fusion engine must never
mix them up.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClassNode:
    """A node of a classification tree.

    ``parent is None`` marks the (single) root.  Nodes without children are
    leaf classes; every other node is an internal (parent) class whose
    probability is the sum of the probabilities of the leaves below it.
    """

    node_id: str
    name: str
    parent: str | None = None


class ClassTree:
    """An immutable, versioned classification tree."""

    def __init__(self, version: str, nodes: list[ClassNode] | tuple[ClassNode, ...]):
        if not isinstance(version, str) or not version:
            raise ValueError("version must be a non-empty string")
        nodes = list(nodes)
        if not nodes:
            raise ValueError("tree must contain at least one node")
        ids = [n.node_id for n in nodes]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate node_id in tree")
        by_id = {n.node_id: n for n in nodes}
        for n in nodes:
            if n.parent is not None and n.parent not in by_id:
                raise ValueError(f"node {n.node_id!r} has unknown parent {n.parent!r}")
        roots = [n for n in nodes if n.parent is None]
        if len(roots) != 1:
            raise ValueError("tree must have exactly one root")
        # Cycle check: following parent pointers from any node must terminate.
        for n in nodes:
            seen: set[str] = set()
            cur = n
            while cur.parent is not None:
                if cur.node_id in seen:
                    raise ValueError(f"cycle detected at node {cur.node_id!r}")
                seen.add(cur.node_id)
                cur = by_id[cur.parent]

        children: dict[str, list[str]] = {nid: [] for nid in by_id}
        for n in nodes:
            if n.parent is not None:
                children[n.parent].append(n.node_id)

        self._version = version
        self._by_id = by_id
        self._children = children
        self._root = roots[0].node_id
        # Deterministic leaf ordering (sorted by id).
        self._leaves = tuple(sorted(nid for nid, ch in children.items() if not ch))
        self._leaf_index = {lid: i for i, lid in enumerate(self._leaves)}
        self._subtree_cache: dict[str, tuple[str, ...]] = {}

    @property
    def version(self) -> str:
        return self._version

    @property
    def root(self) -> str:
        return self._root

    @property
    def leaves(self) -> tuple[str, ...]:
        """Leaf class ids in deterministic (sorted) order."""
        return self._leaves

    def leaf_index(self, leaf_id: str) -> int:
        return self._leaf_index[leaf_id]

    def is_leaf(self, node_id: str) -> bool:
        self._require(node_id)
        return not self._children[node_id]

    def name_of(self, node_id: str) -> str:
        self._require(node_id)
        return self._by_id[node_id].name

    def subtree_leaves(self, node_id: str) -> tuple[str, ...]:
        """All leaf ids below ``node_id`` (itself, if it is a leaf)."""
        self._require(node_id)
        cached = self._subtree_cache.get(node_id)
        if cached is not None:
            return cached
        out: list[str] = []
        stack = [node_id]
        while stack:
            cur = stack.pop()
            ch = self._children[cur]
            if not ch:
                out.append(cur)
            else:
                stack.extend(ch)
        result = tuple(sorted(out))
        self._subtree_cache[node_id] = result
        return result

    def _require(self, node_id: str) -> None:
        if node_id not in self._by_id:
            raise KeyError(f"unknown node {node_id!r} in tree version {self._version!r}")

    def __contains__(self, node_id: object) -> bool:
        return node_id in self._by_id

    def __len__(self) -> int:
        return len(self._by_id)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"ClassTree(version={self._version!r}, nodes={len(self._by_id)})"
