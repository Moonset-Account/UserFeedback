"""Independent brute-force oracle used by the optimality tests.

This is test-only infrastructure (not part of the shipped public API).
It solves the same formal problem with a deliberately separate, simple
exhaustive implementation: enumerate every canonical fragment multiset per
word (no bottleneck cap scan, no memoization) and then DFS over the product
of word choices, tracking codeword budget and per-vector word support.
"""

from __future__ import annotations

from itertools import product
from typing import Any, Mapping, Sequence


class OracleBudgetExceeded(Exception):
    pass


def partition_multisets(
    target: Sequence[int], max_pieces: int
) -> list[tuple[tuple[int, ...], ...]]:
    """All canonical multisets of at most ``max_pieces`` positive vectors
    whose componentwise sum is ``target``."""
    target_t = tuple(int(x) for x in target)
    width = len(target_t)
    sub_vectors = [
        vector
        for vector in product(*(range(value + 1) for value in target_t))
        if sum(vector) > 0
    ]
    found: set[tuple[tuple[int, ...], ...]] = set()
    chosen: list[tuple[int, ...]] = []

    def search(start: int, slots: int, residual: list[int]) -> None:
        if all(value == 0 for value in residual):
            if chosen:
                found.add(tuple(chosen))
            return
        if slots == 0:
            return
        for index in range(start, len(sub_vectors)):
            fragment = sub_vectors[index]
            if any(fragment[c] > residual[c] for c in range(width)):
                continue
            for c in range(width):
                residual[c] -= fragment[c]
            chosen.append(fragment)
            search(index, slots - 1, residual)
            chosen.pop()
            for c in range(width):
                residual[c] += fragment[c]

    search(0, max_pieces, list(target_t))
    return [
        tuple(sorted(option, key=lambda v: (sum(v), v))) for option in found
    ]


def brute_optimum(
    word_vectors: Mapping[str, Sequence[int]],
    codeword_count: int,
    max_expansion: int,
    min_words_per_vector: int,
    node_budget: int = 400_000,
) -> tuple[Any, str]:
    """Return ``(best_bottleneck_or_None, status)`` where status is ``"ok"``
    or ``"budget"`` (search space too large for this oracle)."""
    rows = [tuple(int(x) for x in word_vectors[w]) for w in word_vectors]
    active = [row for row in rows if sum(row) > 0]

    if not active:
        return 0, "ok"
    if min_words_per_vector > len(active):
        return None, "ok"
    if len(active) > codeword_count:
        return None, "ok"

    options = [partition_multisets(row, max_expansion) for row in active]
    if any(not opts for opts in options):
        return None, "ok"

    best: int | None = None
    nodes = 0

    def dfs(
        pos: int,
        pieces_used: int,
        masks: dict[tuple[int, ...], int],
        bottleneck: int,
    ) -> None:
        nonlocal best, nodes
        nodes += 1
        if nodes > node_budget:
            raise OracleBudgetExceeded()
        if pos == len(active):
            if all(mask.bit_count() >= min_words_per_vector for mask in masks.values()):
                if best is None or bottleneck < best:
                    best = bottleneck
            return
        for option in options[pos]:
            piece_count = len(option)
            if pieces_used + piece_count > codeword_count:
                continue
            new_masks = dict(masks)
            for vector in set(option):
                new_masks[vector] = new_masks.get(vector, 0) | (1 << pos)
            new_bottleneck = max(
                bottleneck, max(sum(vector) for vector in option)
            )
            dfs(pos + 1, pieces_used + piece_count, new_masks, new_bottleneck)

    try:
        dfs(0, 0, {}, 0)
    except OracleBudgetExceeded:
        return "SKIP", "budget"
    return best, "ok"
