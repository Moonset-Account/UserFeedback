"""Input and output value objects for one global gradient-clipping step.

The types in this module are deliberately immutable: a clipping step receives
data that several worker processes produced, so silent mutation of a block
after it was validated would make the result depend on call order.

Terminology
-----------
logical parameter
    The name a worker uses in an upload (it may be an alias).
storage parameter
    The physical parameter an alias resolves to.  Two logical names may point
    at the same storage parameter; they then share gradient storage.
element
    ``(storage parameter, sparse row)``.  This is the unit that is summed
    before its square participates in the global norm.
shard
    A partition of storage parameters.  Every storage parameter belongs to
    exactly one shard.  A shard can be replicated on several processes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence

__all__ = [
    "ClipError",
    "ConflictingBlockError",
    "GradientBlock",
    "GradientEntry",
    "ParameterLayout",
    "ShardRoutingError",
    "StepResult",
    "StepStatus",
    "UnknownParameterError",
    "UpdateEntry",
]


class ClipError(ValueError):
    """Base class for errors that make an upload unusable for clipping."""


class UnknownParameterError(ClipError):
    """A block mentions a logical parameter the layout does not know."""


class ShardRoutingError(ClipError):
    """A block contributes to an element owned by a different shard."""


class ConflictingBlockError(ClipError):
    """The same block id was re-sent with a different payload."""


def _checked_name(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-empty string, got {value!r}")
    return value


def _checked_row(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"row must be an int, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"row must be >= 0, got {value}")
    return value


def _checked_value(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{what} must be a real number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{what} must be finite, got {result!r}")
    return result


@dataclass(frozen=True, slots=True)
class GradientEntry:
    """One sparse contribution: ``param[row] += value``.

    ``value`` is a *local* contribution.  It is not the final gradient until
    all replicas for the element have been added together.
    """

    param: str
    row: int
    value: float

    def __post_init__(self) -> None:
        _checked_name(self.param, "entry param")
        row = _checked_row(self.row)
        value = _checked_value(self.value, f"gradient for ({self.param!r}, row {row})")
        object.__setattr__(self, "row", row)
        object.__setattr__(self, "value", value)


@dataclass(frozen=True, slots=True)
class GradientBlock:
    """One upload unit produced by a worker process.

    ``block_id`` identifies the upload, not the worker: a retry must reuse the
    same id so that it can be recognised as a duplicate.  ``shard_id`` is the
    shard this block belongs to; every entry in the block must resolve to an
    element of that shard.
    """

    block_id: str
    shard_id: str
    process_id: str
    entries: tuple[GradientEntry, ...] = ()

    def __post_init__(self) -> None:
        _checked_name(self.block_id, "block_id")
        _checked_name(self.shard_id, "shard_id")
        _checked_name(self.process_id, "process_id")
        try:
            entries = tuple(self.entries)
        except TypeError as exc:  # pragma: no cover - defensive
            raise TypeError("entries must be an iterable of GradientEntry") from exc
        for entry in entries:
            if not isinstance(entry, GradientEntry):
                raise TypeError(
                    f"block entries must be GradientEntry instances, got {type(entry).__name__}"
                )
        object.__setattr__(self, "entries", entries)


@dataclass(frozen=True, slots=True)
class ParameterLayout:
    """Logical-to-storage mapping plus shard ownership.

    Parameters
    ----------
    aliases:
        logical parameter name -> storage parameter name.  Alias chains are
        rejected; the storage name must be a key of ``shard_of`` and a logical
        name may not shadow a storage name.
    shard_of:
        storage parameter name -> shard id.  Every storage parameter belongs
        to exactly one shard.
    shard_owners:
        shard id -> process ids that hold a replica of that shard and must
        receive its update block.  Every shard needs at least one owner.
    """

    aliases: Mapping[str, str]
    shard_of: Mapping[str, str]
    shard_owners: Mapping[str, Sequence[str]]

    def __post_init__(self) -> None:
        aliases = dict(self.aliases)
        shard_of = dict(self.shard_of)
        owners = dict(self.shard_owners)

        for name, storage in aliases.items():
            _checked_name(name, "alias name")
            _checked_name(storage, f"storage target of alias {name!r}")
            if name in shard_of:
                raise ValueError(
                    f"logical name {name!r} collides with a storage parameter name"
                )
            # An alias must resolve in one hop.  Otherwise ``resolve`` would
            # silently hand back a name that is not a storage parameter, or
            # recurse forever on a cycle.
            if storage in aliases:
                raise ValueError(
                    f"alias {name!r} -> {storage!r} is a chain or cycle; "
                    "aliases must point directly at a storage parameter"
                )
            if storage not in shard_of:
                raise ValueError(
                    f"alias {name!r} points at unknown storage parameter {storage!r}"
                )
        for storage, shard in shard_of.items():
            _checked_name(storage, "storage parameter name")
            _checked_name(shard, f"shard of storage parameter {storage!r}")

        known_shards = set(shard_of.values())
        cleaned_owners: dict[str, tuple[str, ...]] = {}
        for shard, processes in owners.items():
            _checked_name(shard, "shard id in shard_owners")
            if shard not in known_shards:
                raise ValueError(f"shard_owners mentions unknown shard {shard!r}")
            processes = tuple(processes)
            if not processes:
                raise ValueError(f"shard {shard!r} has no owner processes")
            for process in processes:
                _checked_name(process, f"owner of shard {shard!r}")
            if len(set(processes)) != len(processes):
                raise ValueError(f"shard {shard!r} lists a duplicate owner process")
            cleaned_owners[shard] = processes
        for shard in sorted(known_shards):
            if shard not in cleaned_owners:
                raise ValueError(f"shard {shard!r} has no entry in shard_owners")

        object.__setattr__(self, "aliases", MappingProxyType(aliases))
        object.__setattr__(self, "shard_of", MappingProxyType(shard_of))
        object.__setattr__(
            self, "shard_owners", MappingProxyType(cleaned_owners)
        )

    def resolve(self, param: str) -> str:
        """Map a logical parameter name to its storage parameter."""
        if param in self.aliases:
            return self.aliases[param]
        if param in self.shard_of:
            return param
        raise UnknownParameterError(f"unknown logical parameter {param!r}")

    def shard_for(self, storage: str) -> str:
        """Return the shard id owning a storage parameter."""
        try:
            return self.shard_of[storage]
        except KeyError:
            raise UnknownParameterError(
                f"unknown storage parameter {storage!r}"
            ) from None

    @property
    def storages(self) -> tuple[str, ...]:
        """Storage parameter names in deterministic order."""
        return tuple(sorted(self.shard_of))


@dataclass(frozen=True, slots=True)
class UpdateEntry:
    """A clipped gradient value to scatter to one process.

    ``param`` is already a *storage* parameter, so each element appears at
    most once per shard and aliases collapse before scattering.
    """

    param: str
    row: int
    value: float

    def __post_init__(self) -> None:
        _checked_name(self.param, "update param")
        row = _checked_row(self.row)
        value = _checked_value(self.value, f"update for ({self.param!r}, row {row})")
        object.__setattr__(self, "row", row)
        object.__setattr__(self, "value", value)


class StepStatus(str, Enum):
    """Whether a clipping step could be finalised."""

    READY = "ready"
    PENDING = "pending"


@dataclass(frozen=True, slots=True)
class StepResult:
    """Outcome of one clipping step.

    ``gradients`` holds the *unclipped* synthesized value for every storage
    element that received at least one contribution.  ``updates`` is nested
    ``process id -> shard id -> entries`` and contains the clipped values.
    When ``status`` is ``PENDING`` the numeric fields are ``None`` and both
    mappings are empty; partial results are never exposed for application.
    """

    status: StepStatus
    clip_norm: float
    global_norm: float | None
    clip_coefficient: float | None
    gradients: Mapping[tuple[str, int], float]
    updates: Mapping[str, Mapping[str, tuple[UpdateEntry, ...]]]
    declared_blocks: tuple[str, ...]
    received_blocks: tuple[str, ...]
    missing_blocks: tuple[str, ...]
    duplicate_blocks: tuple[str, ...]

    @property
    def ready(self) -> bool:
        return self.status is StepStatus.READY

    def update_for(self, process_id: str, shard_id: str) -> tuple[UpdateEntry, ...]:
        """Return the entries for one process/shard pair (empty if absent)."""
        return self.updates.get(process_id, {}).get(shard_id, ())
