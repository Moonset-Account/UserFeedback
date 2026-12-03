"""Minimal commit-graph primitives used by the regression locator.

A commit is identified by its name.  ``parents`` lists the parent commit
names.  The graph is a DAG (merge graph) and is capped at twelve commits,
matching the task statement.
"""

from __future__ import annotations

MAX_COMMITS = 12

FAIL = "fail"
PASS = "pass"
OUTCOMES = (FAIL, PASS)


class CommitGraph:
    """A directed acyclic commit graph with on-demand ancestor sets."""

    def __init__(self) -> None:
        self._parents: dict[str, tuple[str, ...]] = {}
        self._anc: dict[str, frozenset[str]] = {}

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    def add_commit(self, name: str, parents=()) -> "CommitGraph":
        if not isinstance(name, str) or not name:
            raise ValueError("commit names must be non-empty strings")
        if name in self._parents:
            raise ValueError(f"duplicate commit {name!r}")
        self._parents[name] = tuple(parents)
        self._anc = {}
        return self

    @classmethod
    def from_mapping(cls, mapping: dict[str, list[str]]) -> "CommitGraph":
        """Build from ``{commit: [parents...]}`` keeping insertion order."""
        graph = cls()
        for name, parents in mapping.items():
            graph.add_commit(name, parents)
        return graph

    # ------------------------------------------------------------------
    # queries
    # ------------------------------------------------------------------
    @property
    def commits(self) -> tuple[str, ...]:
        return tuple(sorted(self._parents))

    def __len__(self) -> int:
        return len(self._parents)

    def __contains__(self, name: object) -> bool:
        return name in self._parents

    def parents(self, name: str) -> tuple[str, ...]:
        self._check(name)
        return self._parents[name]

    def _check(self, name: str) -> None:
        if name not in self._parents:
            raise ValueError(f"unknown commit {name!r}")

    def ancestors(self, name: str) -> frozenset[str]:
        """Closure of ``name`` plus every ancestor (reflexive-transitive)."""
        self._check(name)
        cached = self._anc.get(name)
        if cached is not None:
            return cached
        seen: set[str] = set()
        stack = [name]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            stack.extend(self._parents[current])
        self._anc[name] = frozenset(seen)
        return self._anc[name]

    def descendants(self, name: str) -> frozenset[str]:
        """All commits that contain ``name`` (including ``name`` itself)."""
        self._check(name)
        result = {other for other in self._parents if name in self.ancestors(other)}
        return frozenset(result)

    def validate(self) -> None:
        """Reject unknown parents, cycles and graphs larger than the cap."""
        if len(self._parents) > MAX_COMMITS:
            raise ValueError(
                f"the task allows at most {MAX_COMMITS} commits, "
                f"got {len(self._parents)}"
            )
        for name, parents in self._parents.items():
            for parent in parents:
                if parent not in self._parents:
                    raise ValueError(f"commit {name!r} has unknown parent {parent!r}")
        # Depth-first search with a recursion stack; a back edge is a cycle.
        WHITE, GREY, BLACK = 0, 1, 2
        colour = {name: WHITE for name in self._parents}

        def visit(node: str) -> None:
            colour[node] = GREY
            for parent in self._parents[node]:
                if colour[parent] == GREY:
                    raise ValueError(f"cycle detected at commit {parent!r}")
                if colour[parent] == WHITE:
                    visit(parent)
            colour[node] = BLACK

        for name in self._parents:
            if colour[name] == WHITE:
                visit(name)
