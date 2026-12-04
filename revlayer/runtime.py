"""Stateful batch runtime for pipelines of reversible integer layers.

The runtime keeps, per sample:

* the original activation pair supplied at registration;
* the current pair after ``depth`` applied layers;
* a pause flag that gates batch-level forward advancement;
* one :class:`~revlayer.layer.LayerCache` per completed layer, holding the
  tight remainder blob and the layer's original input activation.

Supported operations:

* :meth:`BatchRuntime.add` / :meth:`add_batch` — register samples;
* :meth:`pause` / :meth:`resume` / :meth:`set_paused` — per-sample pause;
* :meth:`reorder` — re-batch the sample order (a permutation);
* :meth:`step` / :meth:`advance` / :meth:`run_all` — forward progression;
* :meth:`reverse_step` / :meth:`restore` / :meth:`restore_all` — reverse
  layer-by-layer restoration using the stored remainder caches;
* :meth:`layer_cache_buffer` / :meth:`cache_bundle` — contiguous tightly
  packed per-layer batch caches with an index;
* :meth:`layer_summary` / :meth:`activation_report` /
  :meth:`cache_byte_report` — per-layer original activations and actual
  cache byte counts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Hashable, Iterator, Sequence

from .codec import CacheBuffer, build_cache_buffer
from .errors import (
    PausedSampleError,
    ReorderError,
    SampleError,
    SampleExistsError,
    ShapeError,
    UnknownSampleError,
)
from .layer import LayerCache, ReversibleLayer
from .spec import LayerSpec, Pair

__all__ = ["SampleState", "CacheBundle", "BatchRuntime", "RuntimeReport"]


@dataclass
class SampleState:
    sample_id: Hashable
    original_left: tuple[int, ...]
    original_right: tuple[int, ...]
    left: list[int]
    right: list[int]
    depth: int = 0
    paused: bool = False
    records: dict[int, LayerCache] = field(default_factory=dict)

    @property
    def original_pair(self) -> Pair:
        return (self.original_left, self.original_right)

    @property
    def current_pair(self) -> Pair:
        return (tuple(self.left), tuple(self.right))


@dataclass(frozen=True)
class CacheBundle:
    """All per-layer contiguous cache buffers of a runtime."""

    buffers: dict[int, CacheBuffer]

    def total_bytes(self) -> int:
        return sum(len(buf.data) for buf in self.buffers.values())

    def layer_bytes(self) -> dict[int, int]:
        return {li: len(buf.data) for li, buf in self.buffers.items()}

    def items(self) -> Iterator[tuple[int, CacheBuffer]]:
        return iter(sorted(self.buffers.items()))


@dataclass(frozen=True)
class RuntimeReport:
    order: tuple[Hashable, ...]
    depths: dict[Hashable, int]
    paused: dict[Hashable, bool]
    layer_cache_bytes: dict[int, dict[Hashable, int]]
    layer_total_bytes: dict[int, int]
    grand_cache_bytes: int


class BatchRuntime:
    """Drive a fixed ordered list of :class:`LayerSpec` layers over a batch."""

    def __init__(self, layers: Sequence[LayerSpec | ReversibleLayer]) -> None:
        self.layers: list[ReversibleLayer] = [
            layer if isinstance(layer, ReversibleLayer) else ReversibleLayer(layer, index=i)
            for i, layer in enumerate(layers)
        ]
        self.samples: dict[Hashable, SampleState] = {}
        self.order: list[Hashable] = []

    # ------------------------------------------------------------------ add
    def add(
        self,
        sample_id: Hashable,
        left: Sequence[int],
        right: Sequence[int],
        *,
        paused: bool = False,
    ) -> SampleState:
        """Register a sample with its original paired integer activation."""
        if sample_id in self.samples:
            raise SampleExistsError(f"sample id {sample_id!r} already registered")
        left_t = tuple(int(v) for v in left)
        right_t = tuple(int(v) for v in right)
        if self.layers:
            first = self.layers[0].spec
            if len(left_t) != first.left_dim:
                raise ShapeError(
                    f"sample {sample_id!r}: left length {len(left_t)} != "
                    f"layer 0 left_dim {first.left_dim}"
                )
            if len(right_t) != first.right_dim:
                raise ShapeError(
                    f"sample {sample_id!r}: right length {len(right_t)} != "
                    f"layer 0 right_dim {first.right_dim}"
                )
        state = SampleState(
            sample_id=sample_id,
            original_left=left_t,
            original_right=right_t,
            left=list(left_t),
            right=list(right_t),
            paused=paused,
        )
        self.samples[sample_id] = state
        self.order.append(sample_id)
        return state

    def add_batch(
        self,
        items: Sequence[tuple[Hashable, Sequence[int], Sequence[int]]],
        *,
        paused_ids: "set[Hashable] | frozenset[Hashable] | None" = None,
    ) -> list[SampleState]:
        paused_ids = set(paused_ids or ())
        return [
            self.add(sid, left, right, paused=sid in paused_ids)
            for sid, left, right in items
        ]

    def _get(self, sample_id: Hashable) -> SampleState:
        try:
            return self.samples[sample_id]
        except KeyError as exc:
            raise UnknownSampleError(f"unknown sample id {sample_id!r}") from exc

    # --------------------------------------------------------------- pause
    def pause(self, sample_id: Hashable) -> None:
        self._get(sample_id).paused = True

    def resume(self, sample_id: Hashable) -> None:
        self._get(sample_id).paused = False

    def set_paused(self, sample_id: Hashable, paused: bool) -> None:
        self._get(sample_id).paused = bool(paused)

    def is_paused(self, sample_id: Hashable) -> bool:
        return self._get(sample_id).paused

    def pause_all(self) -> None:
        for state in self.samples.values():
            state.paused = True

    def resume_all(self) -> None:
        for state in self.samples.values():
            state.paused = False

    # -------------------------------------------------------------- re-batch
    def reorder(self, new_order: Sequence[Hashable]) -> list[Hashable]:
        """Set the batch order to ``new_order`` (must be a permutation).

        The order determines processing order for :meth:`step` and the
        concatenation order of every packed batch cache.  Sample state and
        per-sample caches are untouched.
        """
        new_order = list(new_order)
        if len(new_order) != len(self.order):
            raise ReorderError(
                f"new order has {len(new_order)} ids, batch has {len(self.order)}"
            )
        if len(set(new_order)) != len(new_order):
            raise ReorderError("new order contains duplicate sample ids")
        if set(new_order) != set(self.samples):
            missing = set(self.samples) - set(new_order)
            extra = set(new_order) - set(self.samples)
            raise ReorderError(
                f"new order is not a permutation; missing={sorted(map(repr, missing))}, "
                f"extra={sorted(map(repr, extra))}"
            )
        self.order = new_order
        return list(self.order)

    def current_order(self) -> tuple[Hashable, ...]:
        return tuple(self.order)

    # -------------------------------------------------------------- forward
    def _apply_one(self, state: SampleState, layer_index: int) -> LayerCache:
        layer = self.layers[layer_index]
        result = layer.forward((state.left, state.right))
        state.left = list(result.output[0])
        state.right = list(result.output[1])
        cache = result.cache
        state.records[layer_index] = cache
        state.depth = layer_index + 1
        return cache

    def step(self, sample_id: Hashable | None = None) -> list[Hashable]:
        """Advance samples by exactly one layer.

        With ``sample_id=None`` every registered, non-paused sample that has
        not finished is advanced in current batch order.  With an explicit
        id that sample is advanced once; a paused sample raises
        :class:`PausedSampleError` (use :meth:`resume` or ``advance(...,
        force=True)``).  Returns the ids advanced.
        """
        if sample_id is not None:
            state = self._get(sample_id)
            if state.paused:
                raise PausedSampleError(
                    f"sample {sample_id!r} is paused; resume it or pass force=True"
                )
            if state.depth >= len(self.layers):
                return []
            self._apply_one(state, state.depth)
            return [sample_id]

        advanced: list[Hashable] = []
        for sid in self.order:
            state = self.samples[sid]
            if state.paused or state.depth >= len(self.layers):
                continue
            self._apply_one(state, state.depth)
            advanced.append(sid)
        return advanced

    def advance(
        self,
        sample_id: Hashable,
        layers: int | None = None,
        *,
        force: bool = False,
    ) -> list[LayerCache]:
        """Advance one sample by ``layers`` layers (default: to the end).

        Paused samples are gated unless ``force=True``.  Returns the newly
        created cache records in application order.
        """
        state = self._get(sample_id)
        if state.paused and not force:
            raise PausedSampleError(
                f"sample {sample_id!r} is paused; resume it or pass force=True"
            )
        total = len(self.layers)
        target = total if layers is None else state.depth + int(layers)
        if target < state.depth:
            raise ValueError("advance() cannot move backwards; use reverse_step/restore")
        if target > total:
            raise ValueError(f"cannot advance beyond {total} layers (target {target})")
        created: list[LayerCache] = []
        while state.depth < target:
            created.append(self._apply_one(state, state.depth))
        return created

    def run_all(self) -> dict[Hashable, int]:
        """Advance every non-paused sample to the final layer.

        Returns ``{sample_id: number_of_layers_completed}``.  Paused samples
        keep their checkpoint.
        """
        result: dict[Hashable, int] = {}
        for sid in self.order:
            state = self.samples[sid]
            if state.paused:
                result[sid] = state.depth
                continue
            self.advance(sid)
            result[sid] = state.depth
        return result

    # ------------------------------------------------------------- reverse
    def reverse_step(self, sample_id: Hashable) -> Pair:
        """Undo the most recently applied layer for one sample.

        Returns the restored activation pair that entered that layer
        (i.e. the sample's activation at depth ``depth-1``).  The stored
        cache is retained; the sample's depth decreases by one.
        """
        state = self._get(sample_id)
        if state.depth == 0:
            raise SampleError(f"sample {sample_id!r} is at depth 0; nothing to reverse")
        li = state.depth - 1
        cache = state.records[li]
        layer = self.layers[li]
        restored = layer.inverse((state.left, state.right), cache)
        state.left = list(restored[0])
        state.right = list(restored[1])
        state.depth = li
        return restored

    def restore(
        self, sample_id: Hashable, *, to_depth: int = 0
    ) -> list[Pair]:
        """Reverse layer-by-layer until the sample reaches ``to_depth``.

        Returns the restored pairs in reverse application order: the first
        element is the input of the last applied layer, the last element is
        the activation at ``to_depth``.  Caches are kept.
        """
        state = self._get(sample_id)
        if not 0 <= to_depth <= state.depth:
            raise ValueError(f"to_depth must be in [0, {state.depth}], got {to_depth}")
        pairs: list[Pair] = []
        while state.depth > to_depth:
            pairs.append(self.reverse_step(sample_id))
        return pairs

    def restore_all(self, *, to_depth: int = 0) -> dict[Hashable, list[Pair]]:
        """Restore every sample (including paused ones) layer by layer."""
        return {
            sid: self.restore(sid, to_depth=to_depth)
            for sid in self.order
            if self.samples[sid].depth > to_depth
        }

    def verify_roundtrip(self, sample_id: Hashable) -> bool:
        """Restore a sample all the way and assert equality with its original."""
        state = self._get(sample_id)
        self.restore(sample_id, to_depth=0)
        return (
            tuple(state.left) == state.original_left
            and tuple(state.right) == state.original_right
        )

    # -------------------------------------------------------------- reports
    def activation_report(self) -> dict[Hashable, dict[str, Any]]:
        """Return each sample's original activation and per-layer inputs.

        ``original`` is the pair registered with :meth:`add`;
        ``layer_inputs[li]`` is the exact pair fed into layer ``li`` during
        the forward pass (the layer's "原激活"), recorded from the trace.
        """
        report: dict[Hashable, dict[str, Any]] = {}
        for sid, state in self.samples.items():
            report[sid] = {
                "original": state.original_pair,
                "depth": state.depth,
                "paused": state.paused,
                "layer_inputs": {
                    li: cache.input_pair for li, cache in sorted(state.records.items())
                },
                "layer_outputs": {
                    li: cache.output_pair for li, cache in sorted(state.records.items())
                },
            }
        return report

    def cache_byte_report(self) -> dict[int, dict[Hashable, int]]:
        """Actual packed cache bytes per layer per sample."""
        report: dict[int, dict[Hashable, int]] = {li: {} for li in range(len(self.layers))}
        for sid, state in self.samples.items():
            for li, cache in state.records.items():
                report.setdefault(li, {})[sid] = cache.cache_bytes
        return report

    def layer_summary(self) -> list[dict[str, Any]]:
        """Per-layer report: original activations and actual cache bytes."""
        summary: list[dict[str, Any]] = []
        for li, layer in enumerate(self.layers):
            entries: list[dict[str, Any]] = []
            total = 0
            for sid in self.order:
                cache = self.samples[sid].records.get(li)
                if cache is None:
                    continue
                total += cache.cache_bytes
                entries.append(
                    {
                        "sample_id": sid,
                        "original_activation": cache.input_pair,
                        "output_activation": cache.output_pair,
                        "remainders": cache.remainders,
                        "divided_indices": cache.divided_indices,
                        "divisors": cache.divisors,
                        "cache_bytes": cache.cache_bytes,
                        "cache_blob": cache.packed,
                    }
                )
            summary.append(
                {
                    "layer_index": li,
                    "layer_name": layer.name,
                    "divided_indices": layer.spec.divided_indices,
                    "divisors": layer.spec.divisors,
                    "samples": entries,
                    "cache_bytes_total": total,
                }
            )
        return summary

    def runtime_report(self) -> RuntimeReport:
        byte_report = self.cache_byte_report()
        layer_totals = {
            li: sum(per_sample.values()) for li, per_sample in byte_report.items()
        }
        return RuntimeReport(
            order=tuple(self.order),
            depths={sid: s.depth for sid, s in self.samples.items()},
            paused={sid: s.paused for sid, s in self.samples.items()},
            layer_cache_bytes=byte_report,
            layer_total_bytes=layer_totals,
            grand_cache_bytes=sum(layer_totals.values()),
        )

    # ------------------------------------------------------------- cache IO
    def layer_cache_buffer(self, layer_index: int) -> CacheBuffer:
        """Build the contiguous tight batch cache for one layer in current order.

        Only samples that have completed ``layer_index`` contribute a record,
        in the current batch order (so pause checkpoints and reordering are
        respected).
        """
        if not 0 <= layer_index < len(self.layers):
            raise IndexError(f"layer_index {layer_index} out of range")
        layer = self.layers[layer_index]
        items: list[tuple[Hashable, bytes]] = []
        for sid in self.order:
            cache = self.samples[sid].records.get(layer_index)
            if cache is not None:
                items.append((sid, cache.packed))
        return build_cache_buffer(
            layer_index,
            items,
            count=len(layer.spec.divided_indices),
            radix=layer.spec.divisors,
            name=layer.spec.name,
        )

    def cache_bundle(self) -> CacheBundle:
        buffers = {
            li: self.layer_cache_buffer(li)
            for li in range(len(self.layers))
            if any(li in s.records for s in self.samples.values())
        }
        return CacheBundle(buffers)
