"""Print pull traces for the boundary cases the brief asks about.

Run with ``python3 -m nucleus_gateway.demo``.
"""

from __future__ import annotations

from fractions import Fraction

from .coordinator import NucleusCoordinator, sample_centralized
from .shard import Shard, ShardTable


def _run(title: str, shards, p, r, *, page_limit=1, bump_after=None, fail=None):
    table = ShardTable(shards)
    calls = {"n": 0}

    def fetch(shard_id, offset, limit, version):
        if fail is not None:
            fail(table, calls)
        page = table.fetch(shard_id, offset, limit, version)
        calls["n"] += 1
        if bump_after is not None and calls["n"] == bump_after:
            for shard in table:
                shard.publish(version=2)
        return page

    result = NucleusCoordinator(table, fetch=fetch).sample(1, p, r, page_limit=page_limit)
    weights = {}
    for shard in shards:
        weights.update({entry.token_id: entry.weight for entry in shard.entries})
    reference = sample_centralized(weights, p, r)

    print(f"== {title} ==")
    print(f"p={p} r={r} page_limit={page_limit}")
    print(result.render_trace())
    print(
        "selected token "
        f"{result.selected_token} in [{result.selected_interval[0]}, "
        f"{result.selected_interval[1]}) of prefix weight {result.prefix_weight}"
    )
    print(
        f"centralized agrees: {result.selected_token == reference['selected_token']} "
        f"(token {reference['selected_token']})"
    )
    print()


def main() -> None:
    _run(
        "threshold between cross-shard equal weights",
        [Shard("a", {1: 2}), Shard("b", {2: 2, 3: 2})],
        Fraction(1, 2),
        Fraction(0),
    )
    _run(
        "zero-weight tail and p=1",
        [Shard("a", {1: 1, 2: 2}), Shard("b", {3: 3, 4: 0, 5: 0})],
        Fraction(1),
        Fraction(1, 2),
    )
    _run(
        "retry on the same offset",
        [Shard("a", {0: 5, 2: 3, 5: 2}), Shard("b", {1: 4, 3: 2})],
        Fraction(3, 4),
        Fraction(1, 3),
        fail=lambda table, calls: (
            table["a"].fail_next(2, offset=1, message="timeout") if calls["n"] == 0 else None
        ),
    )
    _run(
        "version bump discards the mixed snapshot",
        [Shard("a", {0: 10, 1: 9, 2: 8}), Shard("b", {3: 7, 4: 6, 5: 5})],
        Fraction(1, 2),
        Fraction(0),
        bump_after=1,
    )


if __name__ == "__main__":
    main()
