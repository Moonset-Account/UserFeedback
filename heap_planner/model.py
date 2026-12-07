"""Heap relocation planner for signed narrow-offset references.

The VM model implemented here (see README for the full specification):

* A heap is one linear byte range ``[heap_start, heap_start + heap_size)``.
* Each candidate :class:`BaseRegion` has an absolute ``base`` address and a
  narrow signed offset width (``bits``, e.g. 16 for int16 offsets).  A narrow
  reference is stored as a signed ``bits``-bit offset *relative to the chosen
  base region's base address*.
* Every object chooses exactly one base region; that single choice governs all
  references emitted by the object.
* Object starts must satisfy their alignment and objects never overlap; some
  objects are pinned at fixed addresses.
* A reference whose target address is not encodable from the source object's
  chosen base must be redirected through a trampoline cell.  A trampoline is a
  heap allocation (with its own size/alignment) holding a wide pointer to the
  real target; the narrow reference points at the trampoline instead.
* The planner minimizes the total number of trampoline bytes allocated.

This module holds the public data structures and the defensive spec
validation.  No network, no subprocess, no third-party dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence


# ---------------------------------------------------------------------------
# Errors (all defensive / input-validation judgments required by the task)
# ---------------------------------------------------------------------------

class HeapPlannerError(Exception):
    """Base class for every error raised by this package."""


class SpecError(HeapPlannerError):
    """The input :class:`HeapSpec` is structurally invalid."""


class EncodingError(HeapPlannerError):
    """A narrow/wide value cannot be encoded with the requested width."""


class PlanError(HeapPlannerError):
    """A produced plan fails an independent consistency check."""


class NoFeasibleLayout(HeapPlannerError):
    """No layout satisfying all constraints exists within the search model."""


class SearchLimit(HeapPlannerError):
    """The exhaustive search exhausted its node budget before proving optimum."""


# ---------------------------------------------------------------------------
# Input specification
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BaseRegion:
    """A candidate base region.

    Attributes:
        id: Unique identifier used by ``ObjectSpec`` choices and plans.
        base: Absolute address of the region origin.  Narrow offsets are
            ``target_address - base``.
        bits: Width of the signed narrow offset in bits (8/16/32/64,
            must be a multiple of 8).
    """

    id: str
    base: int
    bits: int = 16


@dataclass(frozen=True)
class ObjectSpec:
    """A heap object to relocate.

    Attributes:
        id: Unique object identity.
        size: Size in bytes (strictly positive).
        alignment: Required start alignment in bytes (power of two).
        fixed_address: When given, the object is pinned at this absolute
            address; otherwise the planner chooses an aligned address.
        identity: Optional byte cookie written to the relocated image so the
            byte-level verifier can prove the object keeps its identity.
        identity_offset: Offset inside the object where ``identity`` is
            written.
    """

    id: str
    size: int
    alignment: int = 8
    fixed_address: Optional[int] = None
    identity: Optional[bytes] = None
    identity_offset: int = 0


@dataclass(frozen=True)
class RefSpec:
    """A directed narrow reference ``source -> target``.

    Attributes:
        id: Unique reference id.
        source: Id of the object emitting the reference (its base choice
            governs the encoding).
        target: Id of the referenced object.
        slot: Byte offset inside the source object where the narrow word is
            stored.
    """

    id: str
    source: str
    target: str
    slot: int = 0


@dataclass(frozen=True)
class TrampolinePolicy:
    """Cost and layout policy for trampoline cells.

    Attributes:
        size: Bytes occupied by one trampoline cell (the size cost).  Must be
            at least ``wide_bits // 8 + pointer_offset``.
        alignment: Required start alignment of a trampoline cell.
        wide_bits: Width of the wide pointer stored inside a trampoline.
        pointer_offset: Byte offset of the wide pointer inside the cell.

    Every reference that cannot be encoded directly receives one private
    trampoline cell (a per-reference trampoline table entry).  All cells use
    the policy's uniform ``size``; minimizing cell count therefore minimizes
    total trampoline bytes.
    """

    size: int = 8
    alignment: int = 8
    wide_bits: int = 64
    pointer_offset: int = 0


@dataclass(frozen=True)
class HeapSpec:
    """Complete planner input."""

    heap_start: int
    heap_size: int
    bases: Sequence[BaseRegion]
    objects: Sequence[ObjectSpec]
    refs: Sequence[RefSpec] = field(default_factory=tuple)
    trampoline: TrampolinePolicy = field(default_factory=TrampolinePolicy)
    endian: str = "little"
    name: str = "heap"

    @property
    def heap_end(self) -> int:
        return self.heap_start + self.heap_size

    def base(self, base_id: str) -> BaseRegion:
        for b in self.bases:
            if b.id == base_id:
                return b
        raise SpecError(f"unknown base region id: {base_id!r}")

    def object(self, object_id: str) -> ObjectSpec:
        for o in self.objects:
            if o.id == object_id:
                return o
        raise SpecError(f"unknown object id: {object_id!r}")


# ---------------------------------------------------------------------------
# Output plan
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RefRoute:
    """How one reference is encoded in the relocated layout."""

    ref_id: str
    source: str
    target: str
    slot: int
    base_id: str
    narrow_bits: int
    encoded_offset: int
    mode: str  # "direct" or "trampoline"
    reach_address: int  # address the narrow offset resolves to
    trampoline_id: Optional[str] = None


@dataclass(frozen=True)
class TrampolinePlan:
    """A planned trampoline allocation."""

    id: str
    address: int
    size: int
    alignment: int
    target: str
    served_refs: tuple[str, ...]
    pointer_offset: int
    wide_bits: int


@dataclass
class Plan:
    """The planner's result.

    The plan is self-describing: ``object_addresses`` maps every object id to
    its relocated start, ``base_choices`` maps every object id to the single
    base region it uses for all emitted references, and ``trampolines`` lists
    every trampoline allocation.  ``routes`` describes the encoding of every
    input reference.
    """

    spec: HeapSpec
    object_addresses: dict[str, int]
    base_choices: dict[str, str]
    trampolines: list[TrampolinePlan]
    routes: list[RefRoute]
    trampoline_bytes: int
    trampoline_count: int
    optimal: bool
    nodes_explored: int = 0
    strategy: str = "exhaustive"

    def trampoline(self, trampoline_id: str) -> TrampolinePlan:
        for t in self.trampolines:
            if t.id == trampoline_id:
                return t
        raise PlanError(f"unknown trampoline id: {trampoline_id!r}")

    def route(self, ref_id: str) -> RefRoute:
        for r in self.routes:
            if r.ref_id == ref_id:
                return r
        raise PlanError(f"unknown reference id: {ref_id!r}")

    def to_dict(self) -> dict:
        """JSON-friendly representation (all values are plain ints/strings)."""
        return {
            "name": self.spec.name,
            "optimal": self.optimal,
            "strategy": self.strategy,
            "nodes_explored": self.nodes_explored,
            "heap": {
                "start": self.spec.heap_start,
                "size": self.spec.heap_size,
                "end": self.spec.heap_end,
                "endian": self.spec.endian,
            },
            "base_regions": [
                {"id": b.id, "base": b.base, "bits": b.bits}
                for b in self.spec.bases
            ],
            "object_addresses": dict(self.object_addresses),
            "base_choices": dict(self.base_choices),
            "trampoline_bytes": self.trampoline_bytes,
            "trampoline_count": self.trampoline_count,
            "trampolines": [
                {
                    "id": t.id,
                    "address": t.address,
                    "size": t.size,
                    "alignment": t.alignment,
                    "target": t.target,
                    "served_refs": list(t.served_refs),
                    "pointer_offset": t.pointer_offset,
                    "wide_bits": t.wide_bits,
                }
                for t in self.trampolines
            ],
            "routes": [
                {
                    "ref_id": r.ref_id,
                    "source": r.source,
                    "target": r.target,
                    "slot": r.slot,
                    "base_id": r.base_id,
                    "narrow_bits": r.narrow_bits,
                    "encoded_offset": r.encoded_offset,
                    "mode": r.mode,
                    "reach_address": r.reach_address,
                    "trampoline_id": r.trampoline_id,
                }
                for r in self.routes
            ],
        }


# ---------------------------------------------------------------------------
# Defensive validation
# ---------------------------------------------------------------------------

def is_power_of_two(value: int) -> bool:
    return isinstance(value, int) and value > 0 and (value & (value - 1)) == 0


def validate_spec(spec: HeapSpec) -> None:
    """Validate a spec and raise :class:`SpecError` on any malformed input."""
    if not isinstance(spec, HeapSpec):
        raise SpecError("spec must be a HeapSpec instance")

    if not isinstance(spec.heap_start, int) or isinstance(spec.heap_start, bool):
        raise SpecError("heap_start must be an int")
    if not isinstance(spec.heap_size, int) or isinstance(spec.heap_size, bool):
        raise SpecError("heap_size must be an int")
    if spec.heap_start < 0:
        raise SpecError("heap_start must be non-negative")
    if spec.heap_size <= 0:
        raise SpecError("heap_size must be strictly positive")
    heap_end = spec.heap_end

    if spec.endian not in ("little", "big"):
        raise SpecError("endian must be 'little' or 'big'")

    if not spec.bases:
        raise SpecError("at least one base region is required")
    base_ids: set[str] = set()
    for b in spec.bases:
        if not isinstance(b, BaseRegion):
            raise SpecError("bases must contain BaseRegion instances")
        if not b.id or not isinstance(b.id, str):
            raise SpecError("base region id must be a non-empty string")
        if b.id in base_ids:
            raise SpecError(f"duplicate base region id: {b.id!r}")
        base_ids.add(b.id)
        if not isinstance(b.base, int) or isinstance(b.base, bool):
            raise SpecError(f"base {b.id!r}: base address must be an int")
        if b.bits not in (8, 16, 32, 64) or b.bits % 8 != 0:
            raise SpecError(
                f"base {b.id!r}: bits must be one of 8/16/32/64, got {b.bits!r}"
            )

    if not spec.objects:
        raise SpecError("at least one object is required")
    object_ids: set[str] = set()
    for o in spec.objects:
        if not isinstance(o, ObjectSpec):
            raise SpecError("objects must contain ObjectSpec instances")
        if not o.id or not isinstance(o.id, str):
            raise SpecError("object id must be a non-empty string")
        if o.id in object_ids:
            raise SpecError(f"duplicate object id: {o.id!r}")
        object_ids.add(o.id)
        if not isinstance(o.size, int) or isinstance(o.size, bool) or o.size <= 0:
            raise SpecError(f"object {o.id!r}: size must be a positive int")
        if not is_power_of_two(o.alignment):
            raise SpecError(
                f"object {o.id!r}: alignment must be a power of two, got {o.alignment!r}"
            )
        if o.identity_offset < 0:
            raise SpecError(f"object {o.id!r}: identity_offset must be >= 0")
        if o.identity is not None:
            if not isinstance(o.identity, (bytes, bytearray)):
                raise SpecError(f"object {o.id!r}: identity must be bytes")
            if o.identity_offset + len(o.identity) > o.size:
                raise SpecError(
                    f"object {o.id!r}: identity cookie exceeds object size"
                )
        if o.fixed_address is not None:
            fa = o.fixed_address
            if not isinstance(fa, int) or isinstance(fa, bool):
                raise SpecError(f"object {o.id!r}: fixed_address must be an int")
            if fa < spec.heap_start or fa + o.size > heap_end:
                raise SpecError(
                    f"object {o.id!r}: fixed address "
                    f"[0x{fa:x}, 0x{fa + o.size:x}) outside heap "
                    f"[0x{spec.heap_start:x}, 0x{heap_end:x})"
                )
            if fa % o.alignment != 0:
                raise SpecError(
                    f"object {o.id!r}: fixed address 0x{fa:x} is not aligned "
                    f"to {o.alignment}"
                )

    # Fixed objects must not overlap each other.
    fixed = [
        (o.fixed_address, o.fixed_address + o.size, o.id)
        for o in spec.objects
        if o.fixed_address is not None
    ]
    fixed.sort()
    for i in range(1, len(fixed)):
        prev_s, prev_e, prev_id = fixed[i - 1]
        cur_s, cur_e, cur_id = fixed[i]
        if cur_s < prev_e:
            raise SpecError(
                f"fixed objects overlap: {prev_id!r} [0x{prev_s:x},0x{prev_e:x}) "
                f"and {cur_id!r} [0x{cur_s:x},0x{cur_e:x})"
            )

    ref_ids: set[str] = set()
    for r in spec.refs:
        if not isinstance(r, RefSpec):
            raise SpecError("refs must contain RefSpec instances")
        if not r.id or not isinstance(r.id, str):
            raise SpecError("ref id must be a non-empty string")
        if r.id in ref_ids:
            raise SpecError(f"duplicate ref id: {r.id!r}")
        ref_ids.add(r.id)
        if r.source not in object_ids:
            raise SpecError(f"ref {r.id!r}: unknown source object {r.source!r}")
        if r.target not in object_ids:
            raise SpecError(f"ref {r.id!r}: unknown target object {r.target!r}")
        if not isinstance(r.slot, int) or isinstance(r.slot, bool) or r.slot < 0:
            raise SpecError(f"ref {r.id!r}: slot must be a non-negative int")

    # A single object slot stores one narrow word; two references at the same
    # (source, slot) cannot both be rebuilt faithfully from bytes.
    seen_slots: set[tuple[str, int]] = set()
    for r in spec.refs:
        key = (r.source, r.slot)
        if key in seen_slots:
            raise SpecError(
                f"duplicate reference slot: object {r.source!r} slot {r.slot} "
                f"is used by multiple references"
            )
        seen_slots.add(key)

    pol = spec.trampoline
    if not isinstance(pol, TrampolinePolicy):
        raise SpecError("trampoline must be a TrampolinePolicy instance")
    if not isinstance(pol.size, int) or pol.size <= 0:
        raise SpecError("trampoline size must be a positive int")
    if not is_power_of_two(pol.alignment):
        raise SpecError("trampoline alignment must be a power of two")
    if pol.wide_bits not in (8, 16, 32, 64) or pol.wide_bits % 8 != 0:
        raise SpecError("trampoline wide_bits must be one of 8/16/32/64")
    wide_bytes = pol.wide_bits // 8
    if pol.pointer_offset < 0:
        raise SpecError("trampoline pointer_offset must be >= 0")
    if pol.pointer_offset + wide_bytes > pol.size:
        raise SpecError(
            "trampoline size is too small for the wide pointer at pointer_offset"
        )


def emitter_ids(spec: HeapSpec) -> list[str]:
    """Object ids that emit at least one reference (only they need a choice)."""
    seen: list[str] = []
    for r in spec.refs:
        if r.source not in seen:
            seen.append(r.source)
    return seen
