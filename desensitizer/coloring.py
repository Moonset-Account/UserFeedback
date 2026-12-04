"""Exact minimum-coloring of the placeholder interference graph.

Two restricted names that are simultaneously visible somewhere in the
expression may never share a placeholder.  Names whose scopes never overlap
may share one.  The minimum number of distinct placeholders is therefore the
chromatic number of the name-level interference graph.

``chromatic_number`` computes it exactly with a DSATUR branch-and-bound
search.  ``brute_force_chromatic`` is an independent exhaustive implementation
used by the test-suite to cross-check the answer on small synthetic graphs.
"""

from __future__ import annotations

from itertools import product
from typing import Dict, FrozenSet, List, Sequence, Set, Tuple


def _valid_coloring(
    nodes: Sequence[str],
    adj: Dict[str, Set[str]],
    colors: Dict[str, int],
) -> bool:
    for u in nodes:
        for v in adj[u]:
            if colors[u] == colors[v]:
                return False
    return True


def chromatic_number(
    nodes: Sequence[str],
    edges: Sequence[Tuple[str, str]],
) -> Tuple[int, Dict[str, int]]:
    """Return ``(chromatic_number, coloring)`` for an undirected graph."""
    node_list = list(nodes)
    adj: Dict[str, Set[str]] = {u: set() for u in node_list}
    for a, b in edges:
        if a == b:
            continue
        adj[a].add(b)
        adj[b].add(a)

    if not node_list:
        return 0, {}

    # Greedy DSATUR-style upper bound.
    greedy: Dict[str, int] = {}
    remaining = set(node_list)
    while remaining:
        best = max(
            remaining,
            key=lambda u: (
                len({greedy[v] for v in adj[u] if v in greedy}),
                len(adj[u]),
            ),
        )
        used = {greedy[v] for v in adj[best] if v in greedy}
        c = 0
        while c in used:
            c += 1
        greedy[best] = c
        remaining.remove(best)
    upper = max(greedy.values()) + 1

    # Clique lower bound via greedy maximal-clique construction.
    clique: Set[str] = set()
    candidates = set(node_list)
    while candidates:
        pick = max(candidates, key=lambda u: len(adj[u]))
        clique.add(pick)
        candidates &= adj[pick]
    lower = len(clique)

    color: Dict[str, int] = {}
    best: Dict[str, int] = dict(greedy)
    best_k = upper
    n = len(node_list)
    # Deterministic order: highest degree first.
    order = sorted(node_list, key=lambda u: (-len(adj[u]), u))

    def backtrack(done: int) -> None:
        nonlocal best_k, best
        if best_k == lower:
            return
        if done == n:
            used = max(color.values()) + 1
            if used < best_k:
                best_k = used
                best = dict(color)
            return
        u = order[done]
        neighbor_colors = {color[v] for v in adj[u] if v in color}
        # Saturation degree pruning: never try a color beyond current best.
        for c in range(best_k):
            if c in neighbor_colors:
                continue
            color[u] = c
            backtrack(done + 1)
            del color[u]

    backtrack(0)
    assert _valid_coloring(node_list, adj, best)
    return best_k, best


def brute_force_chromatic(
    nodes: Sequence[str],
    edges: Sequence[Tuple[str, str]],
) -> int:
    """Exhaustively try every k-coloring; independent check for tests."""
    node_list = list(nodes)
    edge_set: Set[FrozenSet[str]] = {frozenset(e) for e in edges if e[0] != e[1]}
    if not node_list:
        return 0
    for k in range(1, len(node_list) + 1):
        for assignment in product(range(k), repeat=len(node_list)):
            colors = dict(zip(node_list, assignment))
            ok = True
            for a, b in edge_set:
                if colors[a] == colors[b]:
                    ok = False
                    break
            if ok:
                return k
    raise RuntimeError("unreachable")  # pragma: no cover
