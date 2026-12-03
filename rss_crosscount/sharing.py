"""Three-share splitting, reconstruction and small-field enumeration.

Share layout (ring of three shares ``(s0, s1, s2)`` with ``s0+s1+s2 = x``)::

    secret x  ->  triple (a, b, c) = (s0, s1, s2),  a + b + c = x mod p

The three nodes each hold one **adjacent pair** of the ring::

    node 0 (P0) holds (s0, s1) = (a, b)
    node 1 (P1) holds (s1, s2) = (b, c)
    node 2 (P2) holds (s2, s0) = (c, a)

For a uniformly random split every adjacent pair is itself uniform over
``F_p^2`` and independent of the secret value.  :func:`node_pair_distribution`
checks this exactly by enumerating *all* splits over a small field.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from .field import PrimeField

NodePair = Tuple[int, int]
ShareTripleTuple = Tuple[int, int, int]


@dataclass(frozen=True)
class ShareTriple:
    """The three additive shares ``(s0, s1, s2)`` of one secret."""

    s0: int
    s1: int
    s2: int

    def as_tuple(self) -> ShareTripleTuple:
        return (self.s0, self.s1, self.s2)

    def node_pair(self, node_id: int) -> NodePair:
        """Return the adjacent pair held by ``node_id`` (0, 1 or 2)."""
        i = node_id % 3
        t = self.as_tuple()
        return (t[i], t[(i + 1) % 3])


def split_secret(field: PrimeField, secret: int, rng: Any) -> ShareTriple:
    """Split ``secret`` into three uniform additive shares.

    ``s0`` and ``s1`` are drawn uniformly; ``s2`` is the unique value that
    makes the sum equal to the secret.  The split is the canonical one used by
    the calculator and is perfectly hiding for any single node's pair.
    """
    x = field.reduce(secret)
    s0 = field.rand(rng)
    s1 = field.rand(rng)
    s2 = field.reduce(x - s0 - s1)
    return ShareTriple(s0, s1, s2)


def reconstruct_shares(shares: Any, p: int) -> int:
    """Reconstruct a field element from its three additive shares."""
    return sum(int(s) for s in shares) % p


def node_pair_distribution(
    p: int,
) -> Dict[int, Dict[int, Counter]]:
    """Enumerate every split of every value in ``F_p``.

    Returns ``dist[node][secret_value]`` a :class:`Counter` mapping each
    adjacent pair held by that node to how many enumerated splits produce it.

    There are ``p`` secret values and ``p**2`` splits per value (choosing
    ``s0, s1`` determines ``s2``), so the enumeration contains ``p**3``
    triples in total.  For the required independence property every pair must
    occur exactly once for every secret value.
    """
    dist: Dict[int, Dict[int, Counter]] = {
        node: {x: Counter() for x in range(p)} for node in range(3)
    }
    for x in range(p):
        for s0 in range(p):
            for s1 in range(p):
                s2 = (x - s0 - s1) % p
                triple = ShareTriple(s0, s1, s2)
                for node in range(3):
                    dist[node][x][triple.node_pair(node)] += 1
    return dist


def check_distribution_independent(p: int) -> Dict[str, Any]:
    """Exact enumeration verdict for the single-node share distribution.

    The returned report is used by tests and the demo/README verification:

    * ``uniform``: every adjacent pair occurs the same number of times for
      each fixed input value (for the full enumeration the count is exactly 1);
    * ``independent_of_value``: the pair-count map is identical for every
      input value;
    * ``pairs_per_node``: number of distinct pairs observed (must be ``p**2``);
    * ``triples_enumerated``: ``p**3``.
    """
    dist = node_pair_distribution(p)
    triples = 0
    uniform = True
    independent = True
    pairs_per_node: Dict[int, int] = {}
    for node in range(3):
        reference = dist[node][0]
        pairs_per_node[node] = len(reference)
        for x in range(p):
            counter = dist[node][x]
            triples += sum(counter.values())  # counted per node below; divide later
            if any(count != 1 for count in counter.values()) or len(counter) != p * p:
                uniform = False
            if dict(counter) != dict(reference):
                independent = False
    # ``triples`` above counts each triple three times (once per node).
    triples_enumerated = triples // 3
    return {
        "p": p,
        "triples_enumerated": triples_enumerated,
        "splits_per_value": p * p,
        "pairs_per_node": pairs_per_node,
        "uniform": uniform,
        "independent_of_value": independent,
        "ok": uniform and independent and triples_enumerated == p**3,
    }


def enumerate_input_views(p: int, secret: int) -> List[ShareTriple]:
    """Return *all* share triples whose sum is ``secret`` (``p**2`` triples).

    Convenience helper for tests that want to inspect the enumeration directly.
    """
    secret %= p
    out: List[ShareTriple] = []
    for s0 in range(p):
        for s1 in range(p):
            s2 = (secret - s0 - s1) % p
            out.append(ShareTriple(s0, s1, s2))
    return out
