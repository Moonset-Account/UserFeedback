"""One training step of global gradient clipping across worker processes.

The pipeline implemented here is:

1. **Deduplicate uploads.**  A block is identified by ``block_id``.  A retry
   that carries the same payload is counted once; the same id with a different
   payload is rejected because there is no safe way to pick a winner.
2. **Resolve aliases and sum replicas.**  Logical parameters are mapped to
   storage parameters, then all local contributions of an element
   ``(storage, row)`` are added with a correctly rounded sum.
3. **Measure the global norm of the synthesized values** and derive
   ``min(1, clip_norm / global_norm)``.
4. **Scatter** the scaled values back to every process that owns the shard.

A step whose declared blocks have not all arrived stays ``PENDING`` and never
exposes partial numbers.
"""

from __future__ import annotations

import math
from types import MappingProxyType
from typing import Iterable, Mapping

from .norms import exact_sum, norm_and_coefficient
from .types import (
    ClipError,
    ConflictingBlockError,
    GradientBlock,
    ParameterLayout,
    ShardRoutingError,
    StepResult,
    StepStatus,
    UpdateEntry,
)

__all__ = ["GradientClipper", "clip_step"]


def _check_clip_norm(clip_norm: object) -> float:
    if isinstance(clip_norm, bool) or not isinstance(clip_norm, (int, float)):
        raise TypeError(
            f"clip_norm must be a real number, got {type(clip_norm).__name__}"
        )
    value = float(clip_norm)
    if not math.isfinite(value):
        raise ValueError(f"clip_norm must be finite, got {value!r}")
    if value < 0.0:
        raise ValueError(f"clip_norm must be >= 0, got {value!r}")
    return value


def _check_block_ids(block_ids: Iterable[str]) -> tuple[str, ...]:
    checked = []
    for block_id in block_ids:
        if not isinstance(block_id, str) or not block_id.strip():
            raise ValueError(
                f"declared block ids must be non-empty strings, got {block_id!r}"
            )
        if block_id not in checked:
            checked.append(block_id)
    return tuple(checked)


def _block_signature(block: GradientBlock) -> tuple:
    """Payload identity of a block; the id itself is excluded.

    The entries are compared as a multiset: workers reconstruct blocks from
    their own buffers, so a retry may serialise the same contributions in a
    different order.  That is not a conflicting payload.
    """
    return (
        block.shard_id,
        block.process_id,
        tuple(sorted((entry.param, entry.row, entry.value) for entry in block.entries)),
    )


def _collect(
    blocks: Iterable[GradientBlock],
    signatures: dict[str, tuple] | None = None,
) -> tuple[dict[str, GradientBlock], list[str]]:
    """Collapse blocks by id, rejecting conflicting retries.

    ``signatures`` is updated in place so an incremental caller can keep
    rejecting mismatched retries across calls.  Returns the newly kept blocks
    in first-seen order plus ids recognised as duplicates.
    """
    known = {} if signatures is None else signatures
    kept: dict[str, GradientBlock] = {}
    duplicates: list[str] = []
    for block in blocks:
        if not isinstance(block, GradientBlock):
            raise TypeError(
                f"blocks must be GradientBlock instances, got {type(block).__name__}"
            )
        signature = _block_signature(block)
        previous = known.get(block.block_id)
        if previous is None:
            known[block.block_id] = signature
            kept[block.block_id] = block
        elif previous == signature:
            duplicates.append(block.block_id)
        else:
            raise ConflictingBlockError(
                f"block {block.block_id!r} was re-sent with a different payload"
            )
    return kept, duplicates


def _synthesize(
    blocks: Iterable[GradientBlock], layout: ParameterLayout
) -> dict[tuple[str, int], float]:
    """Map each storage element to the sum of its local contributions."""
    contributions: dict[tuple[str, int], list[float]] = {}
    for block in blocks:
        for entry in block.entries:
            storage = layout.resolve(entry.param)
            owner = layout.shard_for(storage)
            if owner != block.shard_id:
                raise ShardRoutingError(
                    f"block {block.block_id!r} targets shard {block.shard_id!r} "
                    f"but {entry.param!r} belongs to shard {owner!r}"
                )
            contributions.setdefault((storage, entry.row), []).append(entry.value)

    gradients: dict[tuple[str, int], float] = {}
    for element in sorted(contributions):
        # ``exact_sum`` keeps the intermediate sum inside the double range
        # even when local contributions individually overflow it.
        total = exact_sum(contributions[element])
        if not math.isfinite(total):
            raise ClipError(
                f"summed gradient for {element!r} is not representable "
                f"as a double (got {total!r})"
            )
        gradients[element] = total
    return gradients


def _scatter(
    gradients: Mapping[tuple[str, int], float],
    layout: ParameterLayout,
    coefficient: float,
) -> dict[str, Mapping[str, tuple[UpdateEntry, ...]]]:
    """Scale every synthesized value and address it to each shard owner."""
    by_shard: dict[str, list[UpdateEntry]] = {}
    for (storage, row), value in gradients.items():
        scaled = value * coefficient
        if scaled == 0.0:
            # ``-0.0`` carries no information in an update; normalise it so
            # equality checks and serialised payloads stay stable.
            scaled = 0.0
        by_shard.setdefault(layout.shard_for(storage), []).append(
            UpdateEntry(param=storage, row=row, value=scaled)
        )

    updates: dict[str, dict[str, tuple[UpdateEntry, ...]]] = {}
    for shard in sorted(by_shard):
        entries = tuple(by_shard[shard])
        for process_id in layout.shard_owners[shard]:
            updates.setdefault(process_id, {})[shard] = entries

    return {
        process: MappingProxyType(dict(shards))
        for process, shards in sorted(updates.items())
    }


def _build_result(
    layout: ParameterLayout,
    blocks: Mapping[str, GradientBlock],
    clip_norm: float,
    declared: tuple[str, ...],
    duplicates: tuple[str, ...],
) -> StepResult:
    received = tuple(sorted(blocks))
    missing = tuple(sorted(set(declared) - set(received)))

    if missing:
        return StepResult(
            status=StepStatus.PENDING,
            clip_norm=clip_norm,
            global_norm=None,
            clip_coefficient=None,
            gradients=MappingProxyType({}),
            updates=MappingProxyType({}),
            declared_blocks=declared,
            received_blocks=received,
            missing_blocks=missing,
            duplicate_blocks=duplicates,
        )

    gradients = _synthesize(blocks.values(), layout)
    global_norm, coefficient = norm_and_coefficient(gradients.values(), clip_norm)
    updates = _scatter(gradients, layout, coefficient)

    return StepResult(
        status=StepStatus.READY,
        clip_norm=clip_norm,
        global_norm=global_norm,
        clip_coefficient=coefficient,
        gradients=MappingProxyType(gradients),
        updates=updates,
        declared_blocks=declared,
        received_blocks=received,
        missing_blocks=(),
        duplicate_blocks=duplicates,
    )


def clip_step(
    layout: ParameterLayout,
    blocks: Iterable[GradientBlock],
    clip_norm: float = 1.0,
    *,
    declared_blocks: Iterable[str] = (),
) -> StepResult:
    """Run one clipping step over the uploads currently available.

    Parameters
    ----------
    layout:
        Logical-to-storage mapping and shard ownership.
    blocks:
        Every upload received for this step, including retries.  Order does
        not affect the result.
    clip_norm:
        Maximum allowed global norm.  ``0.0`` scales every update to zero.
    declared_blocks:
        Block ids this step declared it would participate with.  Any id that
        has not arrived keeps the step ``PENDING``.  Received blocks outside
        this list still count; the list is not an allow-list.
    """
    if not isinstance(layout, ParameterLayout):
        raise TypeError("layout must be a ParameterLayout")
    clip_norm = _check_clip_norm(clip_norm)
    declared = _check_block_ids(declared_blocks)

    kept, duplicates = _collect(blocks)
    return _build_result(
        layout, kept, clip_norm, declared, tuple(sorted(set(duplicates)))
    )


class GradientClipper:
    """Incremental collector for one clipping step.

    Workers may submit blocks in any order and may retry them.  ``finalize``
    is a pure read of the collected state, so it is safe to call while the
    step is still pending and again once the missing blocks arrive.
    """

    __slots__ = (
        "_layout",
        "_clip_norm",
        "_declared",
        "_blocks",
        "_signatures",
        "_duplicates",
    )

    def __init__(self, layout: ParameterLayout, clip_norm: float = 1.0) -> None:
        if not isinstance(layout, ParameterLayout):
            raise TypeError("layout must be a ParameterLayout")
        self._layout = layout
        self._clip_norm = _check_clip_norm(clip_norm)
        self._declared: list[str] = []
        self._blocks: dict[str, GradientBlock] = {}
        self._signatures: dict[str, tuple] = {}
        self._duplicates: set[str] = set()

    @property
    def layout(self) -> ParameterLayout:
        return self._layout

    @property
    def clip_norm(self) -> float:
        return self._clip_norm

    def declare(self, *block_ids: str) -> None:
        """Declare block ids that this step expects to receive."""
        for block_id in _check_block_ids(block_ids):
            if block_id not in self._declared:
                self._declared.append(block_id)

    def submit(self, *blocks: GradientBlock) -> tuple[str, ...]:
        """Accept blocks; return the ids recognised as duplicate retries."""
        kept, duplicates = _collect(blocks, self._signatures)
        self._blocks.update(kept)
        self._duplicates.update(duplicates)
        return tuple(duplicates)

    @property
    def declared_blocks(self) -> tuple[str, ...]:
        return tuple(self._declared)

    @property
    def received_blocks(self) -> tuple[str, ...]:
        return tuple(sorted(self._blocks))

    @property
    def missing_blocks(self) -> tuple[str, ...]:
        return tuple(sorted(set(self._declared) - set(self._blocks)))

    def finalize(self) -> StepResult:
        """Compute the step result from everything submitted so far."""
        return _build_result(
            self._layout,
            dict(self._blocks),
            self._clip_norm,
            tuple(self._declared),
            tuple(sorted(self._duplicates)),
        )
