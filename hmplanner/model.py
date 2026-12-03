"""Data model for the hybrid-memory placement planner.

The planner assumes a two-tier memory hierarchy:

* a small *fast* tier holding at most ``fast_capacity`` equal-sized pages;
* a large *slow* tier that holds every page not resident in the fast tier.

All costs and bandwidth numbers are non-negative integers.  A planner instance
is fully described by :class:`PlannerInstance`; every constructor argument is
validated so that later stages can rely on the documented invariants.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

# Hard problem limits stated by the task.
MAX_PAGES = 8
MAX_ROUNDS = 10


class PlannerInputError(ValueError):
    """Raised when a planner instance or an access vector is malformed."""


@dataclass(frozen=True)
class AccessRound:
    """Read/write counts of every page during one round.

    ``reads[i]`` / ``writes[i]`` are the numbers of accesses performed on page
    ``i`` while the layout of the round is fixed.
    """

    reads: tuple[int, ...]
    writes: tuple[int, ...]

    def __post_init__(self) -> None:
        if len(self.reads) != len(self.writes):
            raise PlannerInputError(
                "reads and writes must describe the same number of pages"
            )
        for name, values in (("reads", self.reads), ("writes", self.writes)):
            for value in values:
                if not isinstance(value, int) or isinstance(value, bool):
                    raise PlannerInputError(f"{name} must contain integers")
                if value < 0:
                    raise PlannerInputError(f"{name} must be non-negative")

    def __len__(self) -> int:
        return len(self.reads)


@dataclass(frozen=True)
class PlannerInstance:
    """A fully specified placement-planning problem.

    Cost parameters (per single access, except where noted):

    ``fast_read_cost`` / ``fast_write_cost``
        Access cost on a page resident in the fast tier.
    ``slow_read_cost`` / ``slow_write_cost``
        Access cost on a page resident in the slow tier.
    ``migrate_cost``
        Cost of moving one page between tiers in either direction.
    ``writeback_cost``
        Extra cost, on top of the migration cost, for moving a *dirty* fast
        page down to the slow tier.  The dirty data must be written back
        before the page can leave the fast tier.

    ``bandwidth_limit`` bounds the number of bandwidth units consumed by one
    inter-round migration phase (and by the final flush phase): a slow->fast
    promotion costs one unit, a clean demotion costs one unit and a dirty
    demotion costs two units (writeback plus migration).
    """

    accesses: tuple[AccessRound, ...]
    fast_capacity: int
    bandwidth_limit: int
    fast_read_cost: int
    fast_write_cost: int
    slow_read_cost: int
    slow_write_cost: int
    migrate_cost: int
    writeback_cost: int
    initial_fast: frozenset[int]
    initial_dirty: frozenset[int]

    def __init__(
        self,
        accesses: Sequence[AccessRound],
        fast_capacity: int,
        bandwidth_limit: int,
        fast_read_cost: int,
        fast_write_cost: int,
        slow_read_cost: int,
        slow_write_cost: int,
        migrate_cost: int,
        writeback_cost: int,
        initial_fast: Sequence[int] | frozenset[int],
        initial_dirty: Sequence[int] | frozenset[int],
    ) -> None:
        if not accesses:
            raise PlannerInputError("at least one access round is required")
        n_pages = len(accesses[0])
        if not 1 <= n_pages <= MAX_PAGES:
            raise PlannerInputError(
                f"number of pages must be in 1..{MAX_PAGES}, got {n_pages}"
            )
        if not 1 <= len(accesses) <= MAX_ROUNDS:
            raise PlannerInputError(
                f"number of rounds must be in 1..{MAX_ROUNDS}, got {len(accesses)}"
            )
        for rnd, access in enumerate(accesses):
            if not isinstance(access, AccessRound):
                raise PlannerInputError(
                    f"accesses[{rnd}] must be an AccessRound"
                )
            if len(access) != n_pages:
                raise PlannerInputError(
                    f"accesses[{rnd}] describes {len(access)} pages, expected {n_pages}"
                )

        int_fields = {
            "fast_capacity": fast_capacity,
            "bandwidth_limit": bandwidth_limit,
            "fast_read_cost": fast_read_cost,
            "fast_write_cost": fast_write_cost,
            "slow_read_cost": slow_read_cost,
            "slow_write_cost": slow_write_cost,
            "migrate_cost": migrate_cost,
            "writeback_cost": writeback_cost,
        }
        for name, value in int_fields.items():
            if not isinstance(value, int) or isinstance(value, bool):
                raise PlannerInputError(f"{name} must be an integer")
            if value < 0:
                raise PlannerInputError(f"{name} must be non-negative")
        if not 1 <= fast_capacity <= n_pages:
            raise PlannerInputError(
                "fast_capacity must satisfy 1 <= fast_capacity <= number of pages"
            )

        fast = frozenset(initial_fast)
        dirty = frozenset(initial_dirty)
        self._validate_page_set(fast, n_pages, "initial_fast")
        self._validate_page_set(dirty, n_pages, "initial_dirty")
        if len(fast) > fast_capacity:
            raise PlannerInputError(
                "initial fast residency exceeds fast_capacity"
            )
        if not dirty <= fast:
            raise PlannerInputError(
                "initial_dirty pages must be resident in initial_fast"
            )

        # Bypass the frozen dataclass machinery to assign validated values.
        object.__setattr__(self, "accesses", tuple(accesses))
        object.__setattr__(self, "fast_capacity", fast_capacity)
        object.__setattr__(self, "bandwidth_limit", bandwidth_limit)
        object.__setattr__(self, "fast_read_cost", fast_read_cost)
        object.__setattr__(self, "fast_write_cost", fast_write_cost)
        object.__setattr__(self, "slow_read_cost", slow_read_cost)
        object.__setattr__(self, "slow_write_cost", slow_write_cost)
        object.__setattr__(self, "migrate_cost", migrate_cost)
        object.__setattr__(self, "writeback_cost", writeback_cost)
        object.__setattr__(self, "initial_fast", fast)
        object.__setattr__(self, "initial_dirty", dirty)

    @staticmethod
    def _validate_page_set(
        pages: frozenset[int], n_pages: int, name: str
    ) -> None:
        for page in pages:
            if not isinstance(page, int) or isinstance(page, bool):
                raise PlannerInputError(f"{name} must contain integer page ids")
            if not 0 <= page < n_pages:
                raise PlannerInputError(
                    f"{name} contains page {page} outside 0..{n_pages - 1}"
                )

    @property
    def num_pages(self) -> int:
        return len(self.accesses[0])

    @property
    def num_rounds(self) -> int:
        return len(self.accesses)


@dataclass(frozen=True)
class RoundLayout:
    """The verified layout of one round and the accesses served from it."""

    round_index: int
    fast_pages: tuple[int, ...]
    dirty_before: tuple[int, ...]
    dirty_after: tuple[int, ...]
    read_counts: tuple[int, ...]
    write_counts: tuple[int, ...]
    access_cost: int


@dataclass(frozen=True)
class PhaseReport:
    """One migration phase (between rounds) or the final flush phase."""

    kind: str  # "migration" or "flush"
    phase_index: int
    promotions: tuple[int, ...]
    clean_demotions: tuple[int, ...]
    dirty_demotions: tuple[int, ...]
    writebacks: tuple[int, ...]
    bandwidth_used: int
    bandwidth_limit: int
    migration_cost: int


@dataclass(frozen=True)
class Plan:
    """An optimal access/migration plan with full per-round detail."""

    rounds: tuple[RoundLayout, ...]
    phases: tuple[PhaseReport, ...]
    total_access_cost: int
    total_migration_cost: int
    total_bandwidth: int
    total_cost: int
