"""Deterministic bipartite maximum matching used by the review solver."""

from __future__ import annotations

from collections import deque
from typing import Sequence


def hopcroft_karp(
    adjacency: Sequence[Sequence[int]],
    right_count: int,
) -> tuple[list[int], list[int]]:
    """Return maximum matching as ``(pair_left, pair_right)``.

    ``pair_left[u]`` is the right vertex matched to left vertex ``u`` or ``-1``;
    ``pair_right[v]`` is the left vertex matched to right vertex ``v`` or ``-1``.
    The implementation is standard Hopcroft--Karp and does not depend on third
    party packages.
    """
    left_count = len(adjacency)
    pair_left = [-1] * left_count
    pair_right = [-1] * right_count
    distance = [0] * left_count
    infinity = 10**18

    def bfs() -> int:
        queue: deque[int] = deque()
        for u in range(left_count):
            if pair_left[u] == -1:
                distance[u] = 0
                queue.append(u)
            else:
                distance[u] = infinity

        shortest_free_right = infinity
        while queue:
            u = queue.popleft()
            if distance[u] >= shortest_free_right:
                continue
            for v in adjacency[u]:
                matched_left = pair_right[v]
                if matched_left == -1:
                    shortest_free_right = distance[u] + 1
                elif distance[matched_left] == infinity:
                    distance[matched_left] = distance[u] + 1
                    queue.append(matched_left)
        return shortest_free_right

    def dfs(u: int, shortest: int) -> bool:
        for v in adjacency[u]:
            matched_left = pair_right[v]
            if matched_left == -1:
                if distance[u] + 1 != shortest:
                    continue
                pair_left[u] = v
                pair_right[v] = u
                return True
            if distance[matched_left] == distance[u] + 1 and dfs(matched_left, shortest):
                pair_left[u] = v
                pair_right[v] = u
                return True
        distance[u] = infinity
        return False

    while True:
        shortest = bfs()
        if shortest == infinity:
            break
        for u in range(left_count):
            if pair_left[u] == -1 and dfs(u, shortest):
                pass

    return pair_left, pair_right


def matching_pairs(pair_left: Sequence[int]) -> tuple[tuple[int, int], ...]:
    return tuple((u, v) for u, v in enumerate(pair_left) if v != -1)
