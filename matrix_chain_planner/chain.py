"""Matrix-chain dynamic programming and exhaustive choice-tree generation.

A *parenthesization* is an ordered full binary tree over the occurrence
indices ``0..n-1``.  Each internal node covers a half-open interval
``[l, r)`` and splits at ``k`` (``l < k < r``): left subtree covers
``[l, k)``, right subtree ``[k, r)``.

A :class:`TreeChoice` additionally carries every decision the planner can
make for a node: which side is evaluated first, which kernel runs the node,
and which layout triple that kernel uses.  Leaf choices carry the chosen
zero-copy view layout (must belong to the input's ``allowed_layouts``).
Layout mismatches are turned into copy actions at compile time, so they are
not part of the tree shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, List, Optional, Sequence, Tuple, Union

from .model import Layout, LayoutTriple, PlanRequest


# ---------------------------------------------------------------------------
# Split-only trees (parenthesization shape without execution decisions)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SplitLeaf:
    index: int


@dataclass(frozen=True)
class SplitNode:
    l: int
    r: int
    split: int
    left: "SplitTree"
    right: "SplitTree"


SplitTree = Union[SplitLeaf, SplitNode]


@dataclass(frozen=True)
class LeafChoice:
    index: int
    layout: Layout


@dataclass(frozen=True)
class NodeChoice:
    l: int
    r: int
    split: int
    left: "TreeChoice"
    right: "TreeChoice"
    left_first: bool
    kernel_id: str
    triple: LayoutTriple

    @property
    def key(self) -> Tuple[int, int]:
        return (self.l, self.r)


TreeChoice = Union[LeafChoice, NodeChoice]


# ---------------------------------------------------------------------------
# Classic multiply-add DP (layout / memory independent)
# ---------------------------------------------------------------------------

def mac_dp(dims: Sequence[int]) -> Tuple[List[List[int]], List[List[int]]]:
    """Return ``(dp, split)`` for the classic matrix-chain MAC optimum.

    ``dp[l][r]`` is the minimum number of multiply-adds needed to multiply
    matrices ``l..r-1`` with dimension sequence ``dims`` (length n+1).
    ``split[l][r]`` is one optimal split (``-1`` for leaves).
    """
    n = len(dims) - 1
    if n < 1:
        raise ValueError("dims must describe at least one matrix")
    # Half-open intervals [l, r) over matrix indices 0..n-1, so r may be n.
    dp = [[0] * (n + 1) for _ in range(n + 1)]
    split = [[-1] * (n + 1) for _ in range(n + 1)]
    for length in range(2, n + 1):
        for l in range(0, n - length + 1):
            r = l + length
            best = None
            best_k = l + 1
            for k in range(l + 1, r):
                cost = dp[l][k] + dp[k][r] + dims[l] * dims[k] * dims[r]
                if best is None or cost < best:
                    best = cost
                    best_k = k
            dp[l][r] = int(best)  # type: ignore[arg-type]
            split[l][r] = best_k
    return dp, split


def mac_min_cost(dims: Sequence[int]) -> int:
    n = len(dims) - 1
    return mac_dp(dims)[0][0][n]


def all_mac_optimal_splits(dims: Sequence[int]) -> Tuple[List[List[Tuple[int, ...]]], int]:
    """All optimal split sets per interval.

    Returns ``(choices, optimum)`` where ``choices[l][r]`` is the tuple of
    split indices that attain ``dp[l][r]`` (empty for leaves).
    """
    dp, _ = mac_dp(dims)
    n = len(dims) - 1
    choices: List[List[Tuple[int, ...]]] = [
        [() for _ in range(n + 1)] for _ in range(n + 1)
    ]
    for length in range(2, n + 1):
        for l in range(0, n - length + 1):
            r = l + length
            best = min(
                dp[l][k] + dp[k][r] + dims[l] * dims[k] * dims[r]
                for k in range(l + 1, r)
            )
            ks = tuple(
                k for k in range(l + 1, r)
                if dp[l][k] + dp[k][r] + dims[l] * dims[k] * dims[r] == best
            )
            choices[l][r] = ks
    return choices, dp[0][n]


def iter_split_trees(n: int) -> Iterator[SplitTree]:
    """Yield every full parenthesization shape over ``n`` ordered leaves."""

    def rec(l: int, r: int) -> Iterator[SplitTree]:
        if r - l == 1:
            yield SplitLeaf(index=l)
            return
        for k in range(l + 1, r):
            for left in rec(l, k):
                for right in rec(k, r):
                    yield SplitNode(l=l, r=r, split=k, left=left, right=right)

    yield from rec(0, n)


def build_mac_optimal_trees(dims: Sequence[int]) -> List[SplitTree]:
    """All parenthesization trees whose MAC count is globally minimal."""
    choices, optimum = all_mac_optimal_splits(dims)

    def rec(l: int, r: int) -> List[SplitTree]:
        if r - l == 1:
            return [SplitLeaf(index=l)]
        out: List[SplitTree] = []
        for k in choices[l][r]:
            for left in rec(l, k):
                for right in rec(k, r):
                    out.append(SplitNode(l=l, r=r, split=k, left=left, right=right))
        return out

    return rec(0, len(dims) - 1)


def tree_macs(dims: Sequence[int], tree: SplitTree) -> int:
    """MAC count of a split-only tree (shapes come from ``dims``)."""
    if isinstance(tree, SplitLeaf):
        return 0
    return (
        tree_macs(dims, tree.left)
        + tree_macs(dims, tree.right)
        + dims[tree.l] * dims[tree.split] * dims[tree.r]
    )


def render_parenthesization(tree: SplitTree, labels: Optional[Sequence[str]] = None) -> str:
    """Render a tree as e.g. ``((A0*A1)*(A2*A3))``."""
    if isinstance(tree, SplitLeaf):
        if labels is not None:
            return labels[tree.index]
        return f"A{tree.index}"
    return f"({render_parenthesization(tree.left, labels)}*{render_parenthesization(tree.right, labels)})"


def split_tree_key(tree: SplitTree) -> Tuple:
    """Canonical hashable-ish key for deduplication / tie breaking."""
    if isinstance(tree, SplitLeaf):
        return ("leaf", tree.index)
    return ("node", tree.l, tree.r, tree.split,
            split_tree_key(tree.left), split_tree_key(tree.right))


# ---------------------------------------------------------------------------
# Expand a split tree into all concrete execution choices
# ---------------------------------------------------------------------------

def expand_choices(request: PlanRequest, tree: SplitTree) -> Iterator[TreeChoice]:
    """Yield every layout/kernel/order decision combination for ``tree``."""

    mats = request.matrices
    kernels = request.kernels

    def rec(node: SplitTree) -> Iterator[TreeChoice]:
        if isinstance(node, SplitLeaf):
            for layout in sorted(mats[node.index].allowed_layouts, key=lambda x: x.value):
                yield LeafChoice(index=node.index, layout=layout)
            return
        assert isinstance(node, SplitNode)
        for left in rec(node.left):
            for right in rec(node.right):
                for left_first in (True, False):
                    for kernel in kernels:
                        for triple in sorted(
                            kernel.supports,
                            key=lambda t: (t[0].value, t[1].value, t[2].value),
                        ):
                            yield NodeChoice(
                                l=node.l,
                                r=node.r,
                                split=node.split,
                                left=left,
                                right=right,
                                left_first=left_first,
                                kernel_id=kernel.kernel_id,
                                triple=triple,
                            )

    yield from rec(tree)


def iter_all_choices(request: PlanRequest) -> Iterator[TreeChoice]:
    """Yield every concrete plan choice for every parenthesization."""
    for tree in iter_split_trees(request.n):
        yield from expand_choices(request, tree)
