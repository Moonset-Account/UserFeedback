"""Shared helpers for the external_plan test suite (not a test module)."""

from __future__ import annotations

from itertools import combinations, permutations
from typing import Any, Mapping

from external_plan.codec import DEFAULT_CODEC
from external_plan.model import InitialRun, run_size


class CountingCodec:
    """Deterministic scheduling-test codec.

    Prices a segment as ``KEY_W * number_of_distinct_keys`` bytes, ignoring
    counts.  This makes overlap effects and every disk-space figure hand
    computable while still exercising the planner/auditor codec seam.
    """

    KEY_W = 10

    def __init__(self, key_w: int = KEY_W):
        self.key_w = key_w

    def encoded_size(self, counts: Mapping[Any, int]) -> int:
        return self.key_w * len(counts)

    def encode(self, counts: Mapping[Any, int]) -> bytes:
        return b""


def make_runs(spec: list[Mapping[Any, int] | InitialRun]) -> list[InitialRun]:
    out: list[InitialRun] = []
    for i, item in enumerate(spec):
        if isinstance(item, InitialRun):
            out.append(item)
        else:
            out.append(InitialRun(counts=dict(item), run_id=f"r{i}"))
    return out


def codec_sizes(runs: list[InitialRun], codec=DEFAULT_CODEC) -> dict[int, int]:
    """Size of every subset mask under ``codec`` (singletons honor overrides)."""
    n = len(runs)
    sizes = {}
    for mask in range(1, 1 << n):
        merged: dict[Any, int] = {}
        for i, run in enumerate(runs):
            if mask & (1 << i):
                for k, v in run.normalized_counts().items():
                    merged[k] = merged.get(k, 0) + v
        if mask & (mask - 1) == 0:
            i = mask.bit_length() - 1
            sizes[mask] = run_size(runs[i], codec)
        else:
            sizes[mask] = codec.encoded_size(merged)
    return sizes


# ---------------------------------------------------------------------------
# Independent brute-force reference: enumerate every rooted merge tree over
# labeled leaves (arity 2..fan_in) and every topological execution order,
# simulate the same conservative disk rule, and return the optimum.
# ---------------------------------------------------------------------------


def _partition_into_blocks(mask: int, k: int):
    """Yield tuples of k disjoint non-empty masks partitioning ``mask``."""
    bits = [1 << i for i in range(mask.bit_length()) if mask & (1 << i)]
    # Restrict to bits actually in mask.
    bits = [b for b in bits if mask & b]

    def rec(remaining: int, blocks: list[int]):
        if len(blocks) == k:
            if remaining == 0:
                yield tuple(sorted(blocks))
            return
        # Choose the lowest remaining bit to anchor the next block (avoids
        # permuting block order).
        if remaining == 0:
            return
        low = remaining & -remaining
        rest = remaining ^ low
        other_bits = [b for b in bits if rest & b]
        for r in range(0, len(other_bits) + 1):
            for extra in combinations(other_bits, r):
                block = low
                for b in extra:
                    block |= b
                yield from rec(remaining ^ block, blocks + [block])

    yield from rec(mask, [])


def _all_trees(mask: int, fan_in: int):
    """Yield canonical tree tuples: ``("leaf", i)`` or ``("node", mask, children)``."""
    if mask & (mask - 1) == 0:
        yield ("leaf", mask.bit_length() - 1)
        return
    for k in range(2, min(fan_in, mask.bit_count()) + 1):
        for blocks in _partition_into_blocks(mask, k):
            child_tree_lists = []
            ok = True
            for block in blocks:
                trees = list(_all_trees(block, fan_in))
                if not trees:
                    ok = False
                    break
                child_tree_lists.append(trees)
            if not ok:
                continue
            # Product over per-block tree choices.
            def product(idx: int, chosen: list):
                if idx == len(child_tree_lists):
                    yield ("node", mask, tuple(chosen))
                    return
                for tree in child_tree_lists[idx]:
                    yield from product(idx + 1, chosen + [tree])

            yield from product(0, [])


def _node_masks(tree) -> list[int]:
    if tree[0] == "leaf":
        return []
    out = [tree[1]]
    for child in tree[2]:
        out.extend(_node_masks(child))
    return out


def _child_node_masks(tree) -> list[int]:
    if tree[0] == "leaf":
        return []
    return [c[1] if c[0] == "node" else -1 for c in tree[2]]


def brute_force_optimum(
    runs: list[InitialRun],
    fan_in: int,
    peak_limit: float | None,
    codec=DEFAULT_CODEC,
):
    """Return ``(best_cost, best_peak, best_order_masks, feasible_count)``.

    ``best_cost`` is the minimum total read+write bytes over all trees/orders
    satisfying the peak; ``None`` if none is feasible.
    """
    n = len(runs)
    full = (1 << n) - 1
    sizes = codec_sizes(runs, codec)
    limit = float("inf") if peak_limit is None else float(peak_limit)
    initial_total = sum(sizes[1 << i] for i in range(n))
    if initial_total > limit:
        return None, None, None, 0

    best_cost = None
    best_peak = None
    best_order = None
    feasible_plans = 0

    for tree in _all_trees(full, fan_in):
        node_masks = _node_masks(tree)
        # Dependency map: node mask -> child node masks (internal children).
        deps: dict[int, set[int]] = {}
        tree_by_mask: dict[int, tuple] = {}

        def index(t):
            if t[0] == "node":
                tree_by_mask[t[1]] = t
                for c in t[2]:
                    index(c)

        index(tree)
        for m, t in tree_by_mask.items():
            deps[m] = {c[1] for c in t[2] if c[0] == "node"}

        for order in permutations(node_masks):
            done: set[int] = set()
            live: dict[int, int] = {1 << i: sizes[1 << i] for i in range(n)}
            cost = 0
            peak = initial_total
            ok = True
            for m in order:
                if not deps[m].issubset(done):
                    ok = False
                    break
                t = tree_by_mask[m]
                child_masks: list[int] = []
                for c in t[2]:
                    if c[0] == "leaf":
                        child_masks.append(1 << c[1])
                    else:
                        child_masks.append(c[1])
                if any(cm not in live for cm in child_masks):
                    ok = False
                    break
                read = sum(live[cm] for cm in child_masks)
                write = sizes[m]
                live_before = sum(live.values())
                is_final = m == full
                step_peak = live_before if is_final else live_before + write
                if step_peak > limit:
                    ok = False
                    break
                peak = max(peak, step_peak)
                cost += read + write
                for cm in child_masks:
                    del live[cm]
                live[m] = write
                done.add(m)
            if ok and set(live) == {full}:
                feasible_plans += 1
                if best_cost is None or cost < best_cost:
                    best_cost = cost
                    best_peak = peak
                    best_order = order
    return best_cost, best_peak, best_order, feasible_plans
