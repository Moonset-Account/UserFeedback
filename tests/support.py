"""Shared fixture: a two-shard layout with a replicated shard and an alias.

Topology
--------
storage ``w0``    -> shard ``s0``, replicas on ``proc-a`` and ``proc-b``
storage ``w1``    -> shard ``s0``, replicas on ``proc-a`` and ``proc-b``
storage ``w2``    -> shard ``s1``, replica  on ``proc-c``
logical ``w1_alias`` -> storage ``w1``

``proc-a`` and ``proc-b`` both hold a copy of ``s0`` and upload their own
local contributions; ``proc-b`` additionally uploads through the alias.
"""

from __future__ import annotations

import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gradclip import (  # noqa: E402  (path set above)
    GradientBlock,
    GradientEntry,
    ParameterLayout,
    clip_step,
)

TOL = 1e-12


def layout() -> ParameterLayout:
    return ParameterLayout(
        aliases={"w1_alias": "w1"},
        shard_of={"w0": "s0", "w1": "s0", "w2": "s1"},
        shard_owners={"s0": ("proc-a", "proc-b"), "s1": ("proc-c",)},
    )


def block(block_id, shard_id, process_id, entries) -> GradientBlock:
    return GradientBlock(
        block_id=block_id,
        shard_id=shard_id,
        process_id=process_id,
        entries=tuple(GradientEntry(*entry) for entry in entries),
    )


def close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=TOL)


def updates_as_dict(result, process_id: str, shard_id: str) -> dict:
    return {
        (entry.param, entry.row): entry.value
        for entry in result.update_for(process_id, shard_id)
    }


def updates_match(actual: dict, expected: dict, rel_tol: float = 1e-12) -> bool:
    """Compare update mappings with tolerance; keys must match exactly."""
    if set(actual) != set(expected):
        return False
    return all(
        math.isclose(actual[key], expected[key], rel_tol=rel_tol, abs_tol=TOL)
        for key in expected
    )


__all__ = [
    "ROOT",
    "block",
    "close",
    "clip_step",
    "layout",
    "updates_as_dict",
    "updates_match",
]
