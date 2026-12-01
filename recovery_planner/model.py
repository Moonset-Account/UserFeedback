"""Data model for the archive-array recovery read planner.

The planner decides which candidate chunks to read in each round so that the
two urgently needed target XOR combinations become recoverable.  All linear
algebra is over GF(2); equations and targets are integer bitmasks.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence


class PlanningInputError(ValueError):
    """Raised when a planning request is malformed or violates the spec bound."""


@dataclass(frozen=True)
class Block:
    """One candidate readable chunk.

    Attributes:
        id: Unique chunk identifier.
        disk: Disk identifier that stores the chunk.
        equation: GF(2) coefficient mask of the XOR equation the chunk gives
            over the original segments (bit j = coefficient of segment j).
        size: Number of bytes read when this chunk is fetched (positive).
    """

    id: str
    disk: str
    equation: int
    size: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise PlanningInputError("Block.id must be a non-empty string")
        if not isinstance(self.disk, str) or not self.disk:
            raise PlanningInputError(f"Block {self.id!r}: disk must be a non-empty string")
        if isinstance(self.equation, bool) or not isinstance(self.equation, int):
            raise PlanningInputError(f"Block {self.id!r}: equation must be an int bitmask")
        if self.equation < 0:
            raise PlanningInputError(f"Block {self.id!r}: equation bitmask must be non-negative")
        if isinstance(self.size, bool) or not isinstance(self.size, int):
            raise PlanningInputError(f"Block {self.id!r}: size must be an int of bytes")
        if self.size <= 0:
            raise PlanningInputError(f"Block {self.id!r}: size must be positive")


@dataclass(frozen=True)
class Target:
    """A required target linear combination (one of the two urgent segments)."""

    id: str
    expression: int

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise PlanningInputError("Target.id must be a non-empty string")
        if isinstance(self.expression, bool) or not isinstance(self.expression, int):
            raise PlanningInputError(f"Target {self.id!r}: expression must be an int bitmask")
        if self.expression < 0:
            raise PlanningInputError(f"Target {self.id!r}: expression bitmask must be non-negative")


@dataclass(frozen=True)
class PlanRequest:
    """Full input to :func:`recovery_planner.planner.plan_recovery`.

    Attributes:
        blocks: At most ``max_candidate_blocks`` candidate chunks.
        targets: Required target combinations (the task focuses on two).
        disk_controller: Mapping disk id -> controller id (ownership).
        controller_disk_limit: Per-round maximum number of *distinct disks* a
            controller may start (keyed by controller id).
        disk_block_limit: Per-round maximum number of blocks a disk may read
            (keyed by disk id).
        disk_online: Optional disk id -> reachable flag; missing disks default
            to online. ``False`` marks a lost/unreachable disk.
        symbol_names: Optional names for original segment indices; used in the
            unrecoverable witness. Defaults to ``x0, x1, ...``.
        max_candidate_blocks: Spec bound (12); requests with more blocks are
            rejected because the exhaustive mask search is defined on it.
    """

    blocks: Sequence[Block]
    targets: Sequence[Target]
    disk_controller: Mapping[str, str]
    controller_disk_limit: Mapping[str, int]
    disk_block_limit: Mapping[str, int]
    disk_online: Mapping[str, bool] | None = None
    symbol_names: Sequence[str] | None = None
    max_candidate_blocks: int = 12


@dataclass(frozen=True)
class RoundPlan:
    """The chunks read in one round and the resource usage of that round."""

    round: int
    block_ids: tuple[str, ...]
    bytes_read: int
    controller_disk_starts: dict[str, int]
    disk_block_counts: dict[str, int]
    cumulative_block_ids: tuple[str, ...]
    recovered_target_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Recombination:
    """Coefficients that reconstruct one target from the planned chunks."""

    target_id: str
    coefficients: dict[str, int]
    used_block_ids: tuple[str, ...]
    expression_mask: int
    reconstructed_mask: int
    verified: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AmbiguousOriginals:
    """Two original-value assignments indistinguishable by available equations.

    ``values_set_a`` is the all-zero assignment. ``values_set_b`` flips
    exactly the segments set in ``difference_mask`` (a vector in the
    nullspace of the usable equations with dot product 1 against the named
    missing target). Every usable equation evaluates identically on the two
    sets; the named target evaluates differently.
    """

    target_id: str
    difference_mask: int
    symbol_names: tuple[str, ...]
    values_set_a: dict[str, int]
    values_set_b: dict[str, int]
    equation_checks: tuple[dict[str, Any], ...]
    target_values: dict[str, list[int]]
    equations_indistinguishable: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExcludedBlock:
    """A candidate that never became a read source."""

    id: str
    disk: str
    controller: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PlanResult:
    """Outcome of planning.

    For a recoverable request ``recoverable`` is true and ``round_plans`` is
    the optimal round sequence; ``recombination`` gives per-target GF(2)
    coefficients over all planned blocks (blocks persist across rounds).

    For an unrecoverable request ``recoverable`` is false, ``round_plans`` is
    empty and ``ambiguous_originals`` carries the two indistinguishable
    original-value sets.
    """

    recoverable: bool
    rounds: int
    total_bytes: int
    selected_block_ids: tuple[str, ...]
    round_plans: tuple[RoundPlan, ...]
    recombination: dict[str, Recombination]
    excluded_blocks: tuple[ExcludedBlock, ...]
    symbol_names: tuple[str, ...]
    objective: dict[str, int]
    candidate_count: int
    eligible_count: int
    missing_target_ids: tuple[str, ...]
    ambiguous_originals: AmbiguousOriginals | None = None
    diagnostics: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
