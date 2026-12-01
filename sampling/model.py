"""Core data model for the sampling-slot placement / replay problem.

Address model
-------------
* Samples and slots are expressed in *virtual* addresses: a hardware data
  address breakpoint (watchpoint-style slot) compares against the virtual
  address produced by the core.
* The target byte regions to count are expressed in *physical* addresses.
  A sample is a *target* sample exactly when its translated physical address
  falls inside one of the target regions.  Therefore two virtual aliases of
  the same physical byte need separate slot configurations to be covered.
* A slot covers a naturally aligned power-of-two virtual interval and one
  access kind (read or write).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import FrozenSet, Optional, Tuple


READ = "R"
WRITE = "W"
ACCESS_KINDS = (READ, WRITE)


class AccessKind(str, Enum):
    READ = READ
    WRITE = WRITE


@dataclass(frozen=True)
class Mapping:
    """Virtual-to-physical mapping valid on the half-open interval [start, end).

    ``[vaddr, vaddr + length)`` translates to ``[paddr, paddr + length)``.
    Mapping changes take effect per segment; each segment has one complete
    table with no overlapping virtual ranges.
    """

    vaddr: int
    paddr: int
    length: int
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.length <= 0:
            raise ValueError("mapping length must be positive")
        if self.start < 0 or self.end <= self.start:
            raise ValueError("mapping time interval must be ordered and non-empty")
        if self.vaddr < 0 or self.paddr < 0:
            raise ValueError("addresses must be non-negative")

    def contains_va(self, va: int) -> bool:
        return self.vaddr <= va < self.vaddr + self.length

    def translate(self, va: int) -> Optional[int]:
        if self.contains_va(va):
            return self.paddr + (va - self.vaddr)
        return None


@dataclass(frozen=True)
class ScheduleSegment:
    """Thread ``tid`` runs on core ``core`` during [start, end)."""

    start: int
    end: int
    tid: int
    core: int

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError("schedule interval must be ordered and non-empty")
        if self.core < 0 or self.tid < 0:
            raise ValueError("tid and core must be non-negative")


@dataclass(frozen=True)
class TargetRegion:
    """Physical byte region [paddr, paddr + length) to be counted."""

    paddr: int
    length: int

    def __post_init__(self) -> None:
        if self.length <= 0 or self.paddr < 0:
            raise ValueError("target region must be a non-empty non-negative range")

    def contains(self, pa: int) -> bool:
        return self.paddr <= pa < self.paddr + self.length


@dataclass(frozen=True)
class AccessSample:
    """One sparse access observation: thread ``tid`` at time ``time``."""

    time: int
    tid: int
    vaddr: int
    kind: str

    def __post_init__(self) -> None:
        if self.time < 0 or self.vaddr < 0:
            raise ValueError("time and vaddr must be non-negative")
        if self.kind not in ACCESS_KINDS:
            raise ValueError(f"kind must be one of {ACCESS_KINDS}")


@dataclass(frozen=True)
class SlotConfig:
    """One slot programming: naturally aligned power-of-two virtual region.

    ``size`` must be a positive power of two and ``base`` must be naturally
    aligned (``base % size == 0``).  A slot matches one access kind only.
    """

    base: int
    size: int
    kind: str

    def __post_init__(self) -> None:
        if self.size <= 0 or (self.size & (self.size - 1)) != 0:
            raise ValueError("slot size must be a positive power of two")
        if self.base < 0 or self.base % self.size != 0:
            raise ValueError("slot base must be naturally aligned to its size")
        if self.kind not in ACCESS_KINDS:
            raise ValueError(f"kind must be one of {ACCESS_KINDS}")

    def matches(self, vaddr: int, kind: str) -> bool:
        return self.kind == kind and self.base <= vaddr < self.base + self.size


@dataclass(frozen=True)
class Epoch:
    """A maximal time interval with fixed mapping table and fixed core mapping."""

    index: int
    start: int
    end: int
    tid: int
    core: int
    context_switch_in: bool  # boundary before the epoch is a context switch
    mappings: Tuple[Mapping, ...]
    samples: Tuple[AccessSample, ...] = field(default_factory=tuple)

    @property
    def length(self) -> int:
        return self.end - self.start

    def translate(self, va: int) -> int:
        for m in self.mappings:
            pa = m.translate(va)
            if pa is not None:
                return pa
        raise KeyError(f"virtual address {va:#x} is unmapped in epoch {self.index}")


@dataclass(frozen=True)
class SampleAttribution:
    """Replay result for a single sparse sample."""

    sample: AccessSample
    epoch: int
    core: int
    tid: int
    paddr: int
    is_target: bool
    matched_slots: Tuple[SlotConfig, ...]
    interrupt: bool  # any matched slot => exactly one interrupt for the access


@dataclass(frozen=True)
class CorePlan:
    """Per-core outcome with the layouts at every epoch boundary."""

    core: int
    # epoch index -> slot layout (frozen set of SlotConfig); empty set = no slots
    layouts: Tuple[FrozenSet[SlotConfig], ...]
    initial_writes: int
    reprograms: int  # slot writes at context/mapping boundaries (not the first program)
    interrupt_count: int
    irrelevant_interrupt_count: int


@dataclass(frozen=True)
class SolveResult:
    epochs: Tuple[Epoch, ...]
    target_sample_count: int
    covered_target_sample_count: int
    interrupt_count: int
    irrelevant_interrupt_count: int
    reprograms: int
    initial_writes: int
    total_slot_writes: int
    context_switches: int
    core_plans: Tuple[CorePlan, ...]
    attributions: Tuple[SampleAttribution, ...]
    reprogram_budget: Optional[int]

    def assert_full_coverage(self) -> None:
        if self.covered_target_sample_count != self.target_sample_count:
            raise AssertionError(
                f"coverage {self.covered_target_sample_count}/"
                f"{self.target_sample_count} of target samples"
            )
