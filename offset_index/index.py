"""Core implementation of the acyclic weighted-state offset index.

Local residual model
--------------------
Every state owns a *subtree minimum*: the smallest terminal offset reachable
inside its own trie subtree.  The root's minimum is the common base.  Weights
are purely relative and stored on the edges / states:

    increment(p, c, byte) = minimum(c) - minimum(p)          (always >= 0)
    terminal_tail(s)      = terminal(s) - minimum(s)         (always >= 0,
                                                               0 if non-key)

so a key's full offset is reconstructed as

    root_base + sum(increments along the byte path) + terminal_tail.

This pushes the smallest offset reachable below each non-empty prefix onto
the edge that enters the prefix, as early as possible, while every increment
and tail value stays non-negative.

Two-phase construction
----------------------
Phase 1 - ordered trie.  Keys arrive in lexicographic byte order and are
inserted into a plain trie (only prefix states are shared); structurally
identical suffixes with different absolute offsets must not be conflated
before their residuals are known.

Phase 2a - subtree minima via a postorder tree walk, fixing every edge
increment and terminal tail.

Phase 2b - weighted interning.  States are interned bottom-up with exactly
the sharing rule required by the problem:

    signature(s) = (terminal_tail(s),
                    [(byte, target_state, increment) ...]).

A state is shared only when its terminal tail and every byte edge's target
and increment coincide.  When two states share a signature their subtree
minima are equal too (structural induction: the minimum equals the own
terminal value if present, otherwise the smallest
``increment + child minimum``), so redirecting a parent edge onto the
canonical representative preserves the edge's stored increment and leaves
every weight valid and non-negative.  The constant offset between two
identical suffix branches lives entirely on the parent-specific edges that
enter the shared suffix, which is why such suffixes converge; a single
differing tail or increment forbids the merge.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Optional

_FORMAT = "weighted-dawg-offset-index/v1"
_INF = 10**100


@dataclass
class _Edge:
    """A byte-labelled edge whose increment is fixed at finalization."""

    target: "_BuildState"
    delta: int


class _BuildState:
    """Mutable trie state used while the index is being built."""

    __slots__ = ("edges", "terminal", "minimum")

    def __init__(self) -> None:
        self.edges: dict[int, _Edge] = {}  # byte -> outgoing edge
        self.terminal: Optional[int] = None
        self.minimum: int = _INF

    def tail(self) -> int:
        """Terminal tail relative to this state's subtree minimum."""
        if self.terminal is None:
            return 0
        return self.terminal - self.minimum

    def signature_key(self):
        """Terminal component of a sharing signature.

        A non-terminal state and a terminal state with a zero tail must stay
        distinct, so presence of a terminal value is encoded explicitly.
        """
        if self.terminal is None:
            return None
        return self.tail()


class OffsetIndex:
    """Builder/lookup structure for a sorted read-only directory.

    Insert keys strictly in lexicographic byte order with non-negative
    integer offsets, then call :meth:`finish` (or use :meth:`build`).  After
    finishing, the index supports exact lookup, prefix enumeration and
    serialization; it can no longer be extended.
    """

    def __init__(self) -> None:
        self._root = _BuildState()
        self._last_word: Optional[bytes] = None
        self._finished = False
        self._count = 0

    # ------------------------------------------------------------------ build

    @classmethod
    def build(cls, items) -> "OffsetIndex":
        """Build from an iterable of strictly ordered ``(bytes, offset)``."""
        idx = cls()
        for key, offset in items:
            idx.add(key, offset)
        idx.finish()
        return idx

    def add(self, key: bytes, offset: int) -> None:
        """Insert one ``(key, offset)`` pair in lexicographic byte order."""
        if self._finished:
            raise ValueError("index is finished and read-only")
        if not isinstance(key, bytes):
            raise TypeError("key must be bytes")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if self._last_word is not None and key <= self._last_word:
            if key == self._last_word:
                raise ValueError(f"duplicate key: {key!r}")
            raise ValueError(
                "keys must be added in strict byte order: "
                f"{key!r} follows {self._last_word!r}"
            )

        state = self._root
        for b in key:
            edge = state.edges.get(b)
            if edge is None:
                child = _BuildState()
                state.edges[b] = _Edge(child, 0)
                state = child
            else:
                state = edge.target

        if state.terminal is not None:  # defensive; distinct keys prevent this
            raise ValueError(f"duplicate key: {key!r}")
        state.terminal = offset
        self._last_word = key
        self._count += 1

    def finish(self) -> "OffsetIndex":
        """Compute residuals and intern states; seal the index read-only."""
        if self._finished:
            return self
        self._compute_minima_and_deltas()
        self._intern_weighted()
        self._finished = True
        return self

    def _compute_minima_and_deltas(self) -> None:
        """Postorder tree walk fixing minima, edge increments and tails."""
        def visit(st: _BuildState) -> int:
            if st.minimum is not _INF:
                return st.minimum
            best = st.terminal if st.terminal is not None else _INF
            for edge in st.edges.values():
                best = min(best, visit(edge.target))
            st.minimum = best
            # Increment = child subtree minimum - this state's minimum.
            for edge in st.edges.values():
                edge.delta = edge.target.minimum - best
            return best

        visit(self._root)

    def _intern_weighted(self) -> None:
        """Bottom-up interning on (tail, byte edges -> (target, increment))."""
        # Preorder DFS lists parents before children; reversing gives a
        # child-first postorder over the tree.
        order: list[_BuildState] = []
        seen: set[int] = set()
        stack = [self._root]
        while stack:
            st = stack.pop()
            if id(st) in seen:
                continue
            seen.add(id(st))
            order.append(st)
            for edge in st.edges.values():
                if id(edge.target) not in seen:
                    stack.append(edge.target)

        registry: dict[tuple, _BuildState] = {}
        representative: dict[int, _BuildState] = {}

        def rep_of(st: _BuildState) -> _BuildState:
            return representative.get(id(st), st)

        for st in reversed(order):
            # Canonicalize edge targets first; the stored increment is part
            # of the signature and is carried over unchanged.
            local_edges = tuple(
                (b, rep_of(edge.target), edge.delta)
                for b, edge in sorted(st.edges.items())
            )
            signature = (st.signature_key(), local_edges)
            if st is self._root:
                representative[id(st)] = st
                continue
            existing = registry.get(signature)
            if existing is not None:
                representative[id(st)] = existing
            else:
                registry[signature] = st
                representative[id(st)] = st

        # Redirect every edge onto the canonical representative.
        for st in order:
            for b, edge in st.edges.items():
                edge.target = rep_of(edge.target)

    # ----------------------------------------------------------------- lookup

    def _base(self) -> int:
        return 0 if self._count == 0 else self._root.minimum

    def get(self, key: bytes) -> Optional[int]:
        """Return the offset stored at ``key``, or ``None`` if absent."""
        if not isinstance(key, bytes):
            raise TypeError("key must be bytes")
        state = self._root
        total = self._base()
        for b in key:
            edge = state.edges.get(b)
            if edge is None:
                return None
            total += edge.delta
            state = edge.target
        if state.terminal is None:
            return None
        return total + state.tail()

    def __contains__(self, key: bytes) -> bool:
        return self.get(key) is not None

    def find_state(self, prefix: bytes):
        """Return an opaque state handle for ``prefix``, or ``None``."""
        if not isinstance(prefix, bytes):
            raise TypeError("prefix must be bytes")
        state = self._root
        for b in prefix:
            edge = state.edges.get(b)
            if edge is None:
                return None
            state = edge.target
        return state

    def items(self, prefix: bytes = b"") -> Iterator[tuple[bytes, int]]:
        """Yield every ``(key, offset)`` under ``prefix`` in byte order.

        From an intermediate state, accumulation restarts at that state's
        subtree minimum: the edge entering the prefix already pushed the
        smallest reachable offset onto the path.
        """
        if not isinstance(prefix, bytes):
            raise TypeError("prefix must be bytes")
        state = self._root
        accumulated = self._base()
        for b in prefix:
            edge = state.edges.get(b)
            if edge is None:
                return
            accumulated += edge.delta
            state = edge.target
        yield from self._enumerate(state, prefix, accumulated)

    def _enumerate(
        self, state: _BuildState, prefix: bytes, accumulated: int
    ) -> Iterator[tuple[bytes, int]]:
        if state.terminal is not None:
            yield prefix, accumulated + state.tail()
        for b, edge in sorted(state.edges.items()):
            yield from self._enumerate(
                edge.target, prefix + bytes([b]), accumulated + edge.delta
            )

    def keys(self, prefix: bytes = b"") -> Iterator[bytes]:
        for key, _ in self.items(prefix):
            yield key

    def values(self, prefix: bytes = b"") -> Iterator[int]:
        for _, value in self.items(prefix):
            yield value

    def __iter__(self) -> Iterator[bytes]:
        return self.keys()

    def __len__(self) -> int:
        return self._count

    def states(self) -> list:
        """All distinct reachable states (root first), for inspection."""
        seen: set[int] = set()
        out: list = []
        stack = [self._root]
        while stack:
            st = stack.pop()
            if id(st) in seen:
                continue
            seen.add(id(st))
            out.append(st)
            for edge in st.edges.values():
                if id(edge.target) not in seen:
                    stack.append(edge.target)
        return out

    def state_count(self) -> int:
        """Number of distinct reachable states, including the root."""
        return len(self.states())

    # ---------------------------------------------------------- serialization

    def to_dict(self) -> dict:
        """Canonical, reproducible JSON-compatible representation."""
        root = self._root
        ids: dict[int, int] = {id(root): 0}
        order: list = [root]
        stack = [root]
        while stack:
            st = stack.pop()
            for b in sorted(st.edges, reverse=True):
                child = st.edges[b].target
                if id(child) not in ids:
                    ids[id(child)] = len(order)
                    order.append(child)
                    stack.append(child)

        nodes = []
        for st in order:
            edges = [
                {
                    "byte": b,
                    "target": ids[id(edge.target)],
                    "delta": edge.delta,
                }
                for b, edge in sorted(st.edges.items())
            ]
            node = {"edges": edges}
            if st.terminal is not None:
                node["tail"] = st.tail()
            nodes.append(node)

        return {
            "format": _FORMAT,
            "count": self._count,
            "base": self._base(),
            "root_tail": root.tail(),
            "nodes": nodes,
        }

    def save(self, path: str | os.PathLike) -> None:
        """Write the canonical representation to ``path`` as JSON."""
        data = self.to_dict()
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(
                data, fh, ensure_ascii=False, separators=(",", ":"), sort_keys=True
            )
            fh.write("\n")

    @classmethod
    def load(cls, path: str | os.PathLike) -> "LoadedOffsetIndex":
        """Reload an index previously written with :meth:`save`."""
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: Mapping) -> "LoadedOffsetIndex":
        """Reconstruct a read-only index from a serialized representation."""
        if not isinstance(data, Mapping) or data.get("format") != _FORMAT:
            raise ValueError("unrecognized index format")
        count = int(data["count"])
        base = int(data["base"])
        root_tail = int(data.get("root_tail", 0))
        raw_nodes = data["nodes"]

        states = [_LoadedState() for _ in raw_nodes]
        # Two-stage wiring: targets are node ids, so edges can only be linked
        # once every state object exists.  Equal suffixes sharing one node id
        # stay physically shared after loading.
        for node_id, node in enumerate(raw_nodes):
            st = states[node_id]
            st.terminal = int(node["tail"]) if "tail" in node else None
            st.edges = {
                int(edge["byte"]): _LoadedEdge(
                    states[int(edge["target"])], int(edge["delta"])
                )
                for edge in node["edges"]
            }
        return LoadedOffsetIndex(states[0], base, root_tail, count)


@dataclass
class _LoadedEdge:
    target: "_LoadedState"
    delta: int


class _LoadedState:
    """Immutable state reconstructed from disk (relative weights only)."""

    __slots__ = ("edges", "terminal")

    def __init__(self) -> None:
        self.edges: dict[int, _LoadedEdge] = {}
        self.terminal: Optional[int] = None  # stored as a relative tail

    def tail(self) -> int:
        return self.terminal if self.terminal is not None else 0


class LoadedOffsetIndex:
    """Read-only index reconstructed from a serialized file.

    Offers the same lookup/enumeration surface as a finished
    :class:`OffsetIndex` and re-serializes byte-for-byte identically.
    """

    def __init__(self, root: _LoadedState, base: int, root_tail: int, count: int):
        self._root = root
        self._base_value = base
        self._root_tail = root_tail
        self._count = count
        self._finished = True

    def _base(self) -> int:
        return self._base_value

    def get(self, key: bytes) -> Optional[int]:
        if not isinstance(key, bytes):
            raise TypeError("key must be bytes")
        state = self._root
        total = self._base_value
        for b in key:
            edge = state.edges.get(b)
            if edge is None:
                return None
            total += edge.delta
            state = edge.target
        if state.terminal is None:
            return None
        return total + state.tail()

    def __contains__(self, key: bytes) -> bool:
        return self.get(key) is not None

    def find_state(self, prefix: bytes):
        if not isinstance(prefix, bytes):
            raise TypeError("prefix must be bytes")
        state = self._root
        for b in prefix:
            edge = state.edges.get(b)
            if edge is None:
                return None
            state = edge.target
        return state

    def items(self, prefix: bytes = b"") -> Iterator[tuple[bytes, int]]:
        """Enumerate from an intermediate state, accumulating from the root.

        The accumulated value at the prefix is its entry level (base plus
        every entering increment), i.e. the subtree minimum pushed onto the
        prefix path.
        """
        if not isinstance(prefix, bytes):
            raise TypeError("prefix must be bytes")
        state = self._root
        accumulated = self._base_value
        for b in prefix:
            edge = state.edges.get(b)
            if edge is None:
                return
            accumulated += edge.delta
            state = edge.target
        yield from self._enumerate(state, prefix, accumulated)

    def _enumerate(
        self, state: _LoadedState, prefix: bytes, accumulated: int
    ) -> Iterator[tuple[bytes, int]]:
        if state.terminal is not None:
            yield prefix, accumulated + state.tail()
        for b, edge in sorted(state.edges.items()):
            yield from self._enumerate(
                edge.target, prefix + bytes([b]), accumulated + edge.delta
            )

    def keys(self, prefix: bytes = b"") -> Iterator[bytes]:
        for key, _ in self.items(prefix):
            yield key

    def values(self, prefix: bytes = b"") -> Iterator[int]:
        for _, value in self.items(prefix):
            yield value

    def __iter__(self) -> Iterator[bytes]:
        return self.keys()

    def __len__(self) -> int:
        return self._count

    def states(self) -> list:
        seen: set[int] = set()
        out: list = []
        stack = [self._root]
        while stack:
            st = stack.pop()
            if id(st) in seen:
                continue
            seen.add(id(st))
            out.append(st)
            for edge in st.edges.values():
                if id(edge.target) not in seen:
                    stack.append(edge.target)
        return out

    def state_count(self) -> int:
        return len(self.states())

    def to_dict(self) -> dict:
        root = self._root
        ids: dict[int, int] = {id(root): 0}
        order: list = [root]
        stack = [root]
        while stack:
            st = stack.pop()
            for b in sorted(st.edges, reverse=True):
                child = st.edges[b].target
                if id(child) not in ids:
                    ids[id(child)] = len(order)
                    order.append(child)
                    stack.append(child)

        nodes = []
        for st in order:
            edges = [
                {"byte": b, "target": ids[id(edge.target)], "delta": edge.delta}
                for b, edge in sorted(st.edges.items())
            ]
            node = {"edges": edges}
            if st.terminal is not None:
                node["tail"] = st.terminal
            nodes.append(node)

        return {
            "format": _FORMAT,
            "count": self._count,
            "base": self._base_value,
            "root_tail": self._root_tail,
            "nodes": nodes,
        }

    def save(self, path: str | os.PathLike) -> None:
        data = self.to_dict()
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(
                data, fh, ensure_ascii=False, separators=(",", ":"), sort_keys=True
            )
            fh.write("\n")

    @classmethod
    def load(cls, path: str | os.PathLike) -> "LoadedOffsetIndex":
        return OffsetIndex.load(path)
