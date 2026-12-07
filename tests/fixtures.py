"""Synthetic named fixtures for the test suite (all data local and integer)."""

from __future__ import annotations

import random

from blocksolve.system import BlockSystem


def chain_system():
    """n=3 scalar chain 0->1->2 with known exact answers."""
    blocks = [
        [[[2]], [[1]], None],
        [None, [[3]], [[1]]],
        [None, None, [[4]]],
    ]
    rhs = [[[1]], [[2]], [[3]]]
    return BlockSystem(blocks, rhs)


def recompute_system():
    """Minimal recomputation fixture (exhaustively found on n<=5).

    Edges: 0->1, 0->3, 1->2, 1->4, 2->3.
    K=3 optimum = 6 solves (block 3 solved twice); K=4 optimum = 5.
    Two RHS columns; column 0 has integer solution x=(1,2,3,4,5).
    """
    blocks = [
        [[[2]], [[1]], None, [[1]], None],
        [None, [[3]], [[1]], None, [[1]]],
        [None, None, [[4]], [[1]], None],
        [None, None, None, [[5]], None],
        [None, None, None, None, [[6]]],
    ]
    rhs = [
        [[8, 1]],
        [[14, 2]],
        [[16, 3]],
        [[20, 4]],
        [[30, 5]],
    ]
    return BlockSystem(blocks, rhs)


def diamond_system():
    """Shared-dependency diamond that is globally infeasible at K=3.

    Edges: 0->1, 0->2, 1->3, 1->4, 2->3, 2->4.
    Local fan-out bound is 3 slots, but K=3 has no schedule even with
    recomputation; K=4 solves every block once.
    """
    blocks = [
        [[[2]], [[1]], [[1]], None, None],
        [None, [[3]], None, [[1]], [[1]]],
        [None, None, [[4]], [[1]], [[1]]],
        [None, None, None, [[5]], None],
        [None, None, None, None, [[6]]],
    ]
    rhs = [[[7]], [[9]], [[10]], [[20]], [[30]]]
    return BlockSystem(blocks, rhs)


def independent_diagonal_system(n=4, q=2, seed=7):
    """Only diagonal blocks (no off-diagonal dependencies): K=1 suffices."""
    rng = random.Random(seed)
    blocks = [[None] * n for _ in range(n)]
    for i in range(n):
        blocks[i][i] = [[rng.randint(2, 6)]]
    rhs = [[[rng.randint(-9, 9) for _ in range(q)]] for _ in range(n)]
    return BlockSystem(blocks, rhs)


def random_scalar_system(seed, n=None, edge_prob=0.4, max_requests=2):
    rng = random.Random(seed)
    n = n or rng.randint(3, 6)
    blocks = [[None] * n for _ in range(n)]
    rhs = [[[rng.randint(-4, 4)]] for _ in range(n)]
    for i in range(n):
        blocks[i][i] = [[rng.randint(2, 6)]]
    edges = []
    for i in range(n):
        for j in range(i + 1, n):
            if rng.random() < edge_prob:
                blocks[i][j] = [[rng.randint(1, 3) * rng.choice([1, -1])]]
                edges.append((i, j))
    req = rng.sample(range(n), rng.randint(1, max_requests))
    return BlockSystem(blocks, rhs), req, edges
