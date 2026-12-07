"""Deterministic synthetic heap scenarios and a small random spec generator.

The hand-built scenarios are designed so that the expected optimum is
derivable from the geometry (narrow windows are exact 256-byte / 64KiB
intervals) and cover:

* a normal all-direct relocation with several candidate bases;
* exact signed-offset endpoints (``-2**(b-1)`` / ``2**(b-1)-1``);
* the per-object single-base conflict that forces trampolines;
* fixed-address anchors carving gaps where objects and trampolines interleave;
* mixed alignments and mixed narrow widths;
* self references and cyclic reference graphs.

The random generator produces tiny specs used by the differential
optimality tests against an independent brute-force oracle.
"""

from __future__ import annotations

import random

from .codec import align_up, intervals_overlap
from .model import (
    BaseRegion,
    HeapSpec,
    ObjectSpec,
    RefSpec,
    TrampolinePolicy,
)

SCENARIO_NAMES = (
    "direct_only",
    "boundary8",
    "boundary_conflict",
    "interleaved_gaps",
    "alignment_mix",
    "mixed_widths",
    "cycle_and_self",
)


def _oid_cookie(oid: str) -> bytes:
    return oid.encode("ascii")


def direct_only() -> HeapSpec:
    """16-bit bases cover a 4 KiB heap; every reference is direct (opt 0)."""
    return HeapSpec(
        name="direct_only",
        heap_start=0x1000,
        heap_size=0x1000,
        bases=(
            BaseRegion("cage0", 0x1000, 16),
            BaseRegion("cage1", 0x1800, 16),
        ),
        objects=(
            ObjectSpec("A", 128, 8, identity=_oid_cookie("A"), identity_offset=0),
            ObjectSpec("B", 128, 8, identity=_oid_cookie("B"), identity_offset=0),
            ObjectSpec("C", 64, 16, identity=_oid_cookie("C"), identity_offset=0),
            ObjectSpec(
                "PIN", 16, 16, fixed_address=0x1F00,
                identity=_oid_cookie("PIN"), identity_offset=0,
            ),
        ),
        refs=(
            RefSpec("r1", "A", "B", slot=16),
            RefSpec("r2", "A", "C", slot=18),
            RefSpec("r3", "B", "PIN", slot=16),
            RefSpec("r4", "C", "A", slot=16),
            RefSpec("r5", "A", "A", slot=20),
        ),
    )


def boundary8() -> HeapSpec:
    """8-bit window exactly tiles the heap; targets sit at both endpoints."""
    return HeapSpec(
        name="boundary8",
        heap_start=0x1000,
        heap_size=0x100,  # [0x1000, 0x1100)
        bases=(
            BaseRegion("b8", 0x1080, 8),   # window [0x1000, 0x10FF]
            BaseRegion("b8_shifted", 0x1081, 8),  # window [0x1001, 0x1100]
        ),
        objects=(
            ObjectSpec("SRC", 64, 8, identity=b"SRC", identity_offset=56),
            ObjectSpec("EDGE_LO", 1, 1, fixed_address=0x1000),
            ObjectSpec("EDGE_HI", 1, 1, fixed_address=0x10FF),
        ),
        refs=(
            RefSpec("e_lo", "SRC", "EDGE_LO", slot=0),   # offset -128 from b8
            RefSpec("e_hi", "SRC", "EDGE_HI", slot=1),   # offset +127 from b8
        ),
        trampoline=TrampolinePolicy(size=8, alignment=8),
    )


def boundary_conflict() -> HeapSpec:
    """Endpoint targets plus a target exactly one byte outside the window.

    ``SRC`` must reach ``EDGE_LO`` (only ``b8``) and ``FAR`` at 0x1100
    (offset +128 from ``b8``, only ``b_hi``).  One reference therefore needs
    a trampoline; the optimum is one 8-byte cell.
    """
    return HeapSpec(
        name="boundary_conflict",
        heap_start=0x1000,
        heap_size=0x200,  # [0x1000, 0x1200)
        bases=(
            BaseRegion("b8", 0x1080, 8),     # [0x1000, 0x10FF]
            BaseRegion("b_hi", 0x1100, 8),   # [0x1080, 0x117F]
        ),
        objects=(
            ObjectSpec("SRC", 64, 8, identity=b"SRC", identity_offset=56),
            ObjectSpec("EDGE_LO", 1, 1, fixed_address=0x1000),
            ObjectSpec("EDGE_HI", 1, 1, fixed_address=0x10FF),
            ObjectSpec("FAR", 8, 8, fixed_address=0x1100),
        ),
        refs=(
            RefSpec("c_lo", "SRC", "EDGE_LO", slot=0),
            RefSpec("c_hi", "SRC", "EDGE_HI", slot=1),
            RefSpec("c_far", "SRC", "FAR", slot=2),
        ),
        trampoline=TrampolinePolicy(size=8, alignment=8, wide_bits=64),
    )


def interleaved_gaps() -> HeapSpec:
    """Fixed anchors carve three gaps; two emitters each have an impossible
    pair of fixed targets under one base.

    Geometry (8-bit narrow windows, 256-byte reach):

    * F1 @0x2000 (only BA=0x2080 reaches it, offset -128)
    * F2 @0x2100 (only BB=0x2180 reaches it, offset -128; BA ends 0x20FF)
    * F3 @0x2300 (only BC=0x2380 reaches it, offset -128)

    S1 emits to F1+F2 -> exactly one trampoline.
    S2 emits to F2+F3 -> exactly one trampoline.
    S3 emits to F1 and to movable S1 (placed inside BA's window) -> direct.

    The deterministic optimum packs S1/S2/S3 into gap G1 and places the two
    trampolines at 0x20A0 (right after S3) and 0x2140 (right after F2),
    interleaving cells with objects.  Total trampoline bytes = 2 * 8 = 16.
    """
    return HeapSpec(
        name="interleaved_gaps",
        heap_start=0x2000,
        heap_size=0x400,  # [0x2000, 0x2400)
        bases=(
            BaseRegion("BA", 0x2080, 8),  # [0x2000, 0x20FF]
            BaseRegion("BB", 0x2180, 8),  # [0x2100, 0x21FF]
            BaseRegion("BC", 0x2380, 8),  # [0x2300, 0x23FF]
        ),
        objects=(
            ObjectSpec("S1", 48, 16, identity=b"S1", identity_offset=40),
            ObjectSpec("S2", 48, 16, identity=b"S2", identity_offset=40),
            ObjectSpec("S3", 32, 16, identity=b"S3", identity_offset=24),
            ObjectSpec("F1", 32, 16, fixed_address=0x2000, identity=b"F1"),
            ObjectSpec("F2", 64, 16, fixed_address=0x2100, identity=b"F2"),
            ObjectSpec("F3", 32, 16, fixed_address=0x2300, identity=b"F3"),
        ),
        refs=(
            RefSpec("e1", "S1", "F1", slot=0),
            RefSpec("e2", "S1", "F2", slot=1),
            RefSpec("e3", "S2", "F2", slot=0),
            RefSpec("e4", "S2", "F3", slot=1),
            RefSpec("e5", "S3", "F1", slot=0),
            RefSpec("e6", "S3", "S1", slot=2),
        ),
        trampoline=TrampolinePolicy(size=8, alignment=8, wide_bits=64),
    )


def alignment_mix() -> HeapSpec:
    """Mixed alignments 1/2/4/16/64 and a directed cycle; 16-bit base covers all."""
    return HeapSpec(
        name="alignment_mix",
        heap_start=0x0000,
        heap_size=0x400,
        bases=(BaseRegion("MAIN", 0x0000, 16),),
        objects=(
            ObjectSpec("O1", 7, 1, identity=b"O1", identity_offset=4),
            ObjectSpec("O2", 13, 2, identity=b"O2", identity_offset=4),
            ObjectSpec("O3", 33, 4, identity=b"O3", identity_offset=4),
            ObjectSpec("O4", 64, 16, fixed_address=0x100, identity=b"O4", identity_offset=4),
            ObjectSpec("O5", 128, 64, identity=b"O5", identity_offset=4),
        ),
        refs=(
            RefSpec("a1", "O1", "O2", slot=0),
            RefSpec("a2", "O2", "O3", slot=0),
            RefSpec("a3", "O3", "O4", slot=0),
            RefSpec("a4", "O4", "O5", slot=0),
            RefSpec("a5", "O5", "O1", slot=0),
        ),
        trampoline=TrampolinePolicy(size=8, alignment=8),
    )


def mixed_widths() -> HeapSpec:
    """Candidate bases use different narrow widths (8 and 32).

    A source whose slots only hold a byte can only pick the 8-bit base; the
    planner must respect per-assignment slot width.  The 32-bit base would
    need 4-byte slots, so choosing it is infeasible for ``NARROW``.
    """
    return HeapSpec(
        name="mixed_widths",
        heap_start=0x4000,
        heap_size=0x200,
        bases=(
            BaseRegion("tiny", 0x4080, 8),    # window [0x4000, 0x40FF]
            BaseRegion("wide", 0x4100, 32),   # huge window
        ),
        objects=(
            ObjectSpec("NARROW", 32, 8, identity=b"N", identity_offset=24),
            ObjectSpec("T1", 8, 8, fixed_address=0x4000),
            ObjectSpec("T2", 8, 8, fixed_address=0x40F0),
        ),
        refs=(
            RefSpec("w1", "NARROW", "T1", slot=0),  # 1-byte slot
            RefSpec("w2", "NARROW", "T2", slot=1),  # adjacent 1-byte slot
        ),
        trampoline=TrampolinePolicy(size=8, alignment=8, wide_bits=64),
    )


def cycle_and_self() -> HeapSpec:
    """Pure cycle plus a self reference, all directly encodable."""
    return HeapSpec(
        name="cycle_and_self",
        heap_start=0x8000,
        heap_size=0x800,
        bases=(BaseRegion("C", 0x8000, 16),),
        objects=(
            ObjectSpec("P", 64, 8, identity=b"P", identity_offset=56),
            ObjectSpec("Q", 64, 8, identity=b"Q", identity_offset=56),
            ObjectSpec("R", 64, 8, identity=b"R", identity_offset=56),
        ),
        refs=(
            RefSpec("cyc1", "P", "Q", slot=0),
            RefSpec("cyc2", "Q", "R", slot=0),
            RefSpec("cyc3", "R", "P", slot=0),
            RefSpec("self", "P", "P", slot=2),
        ),
    )


_SCENARIO_BUILDERS = {
    "direct_only": direct_only,
    "boundary8": boundary8,
    "boundary_conflict": boundary_conflict,
    "interleaved_gaps": interleaved_gaps,
    "alignment_mix": alignment_mix,
    "mixed_widths": mixed_widths,
    "cycle_and_self": cycle_and_self,
}


def scenario(name: str) -> HeapSpec:
    """Build one of the named deterministic scenarios."""
    if name not in _SCENARIO_BUILDERS:
        raise KeyError(
            f"unknown scenario {name!r}; known: {', '.join(SCENARIO_NAMES)}"
        )
    return _SCENARIO_BUILDERS[name]()


# ---------------------------------------------------------------------------
# Random tiny specs for differential testing
# ---------------------------------------------------------------------------

def _coerce_rng(rng: random.Random | int | None) -> random.Random:
    if rng is None:
        return random.Random()
    if isinstance(rng, int):
        return random.Random(rng)
    return rng


def _make_refs(
    rng: random.Random,
    objects: list[ObjectSpec],
    n: int,
    nr: int,
    *,
    slot_stride: int = 2,
) -> list[RefSpec]:
    """Create ``nr`` directed refs with disjoint, size-fitting slots.

    Slots per source are drawn from ``range(0, size - slot_stride + 1,
    slot_stride)`` so words up to ``slot_stride`` bytes never overlap and
    stay inside the object.
    """
    slot_pools: dict[str, list[int]] = {}
    used_slots: dict[str, set[int]] = {}
    for obj in objects:
        pool = list(range(0, max(0, obj.size - slot_stride + 1), slot_stride))
        rng.shuffle(pool)
        slot_pools[obj.id] = pool
        used_slots[obj.id] = set()

    refs: list[RefSpec] = []
    created = 0
    attempts = 0
    while created < nr and attempts < nr * 60:
        attempts += 1
        source = f"O{rng.randrange(n)}"
        free = [s for s in slot_pools[source] if s not in used_slots[source]]
        if not free:
            continue  # this source has no more disjoint slots; try another
        slot = rng.choice(free)
        used_slots[source].add(slot)
        target = f"O{rng.randrange(n)}"
        refs.append(RefSpec(f"R{created}", source, target, slot=slot))
        created += 1

    if not refs:
        biggest = max(objects, key=lambda o: o.size)
        refs.append(RefSpec("R0", biggest.id, objects[0].id, slot=0))
    return refs


def _make_objects(
    rng: random.Random,
    n: int,
    hs: int,
    *,
    sizes: tuple[int, ...],
    alignments: tuple[int, ...],
    fixed_prob: float,
) -> tuple[list[ObjectSpec], list[tuple[int, int]]]:
    objects: list[ObjectSpec] = []
    fixed_intervals: list[tuple[int, int]] = []
    for i in range(n):
        size = rng.choice(sizes)
        alignment = rng.choice(alignments)
        fixed_address = None
        if rng.random() < fixed_prob:
            for _ in range(25):
                candidate = align_up(rng.randrange(0, hs), alignment)
                if candidate + size > hs:
                    continue
                if any(
                    intervals_overlap(candidate, candidate + size, s, e)
                    for s, e in fixed_intervals
                ):
                    continue
                fixed_address = candidate
                fixed_intervals.append((candidate, candidate + size))
                break
        objects.append(
            ObjectSpec(f"O{i}", size, alignment, fixed_address=fixed_address)
        )
    return objects, fixed_intervals


def random_spec(
    rng: random.Random | int | None = None,
    *,
    name: str = "random",
    n_objects: int | None = None,
    n_refs: int | None = None,
    heap_size: int | None = None,
) -> HeapSpec:
    """Generate a small valid random spec with wide-enough windows.

    The scale is deliberately tiny (heap 64-128 bytes, alignments 4/8,
    2-3 objects) so an independent brute-force oracle is cheap.  Both 8-bit
    and 16-bit bases usually cover the whole heap, so most instances are
    all-direct; :func:`random_tight_spec` exercises forced trampolines.
    """
    rng = _coerce_rng(rng)
    hs = heap_size if heap_size is not None else rng.choice([64, 96, 128])
    n = n_objects if n_objects is not None else rng.randint(2, 3)

    bases: list[BaseRegion] = []
    for i in range(rng.randint(1, 2)):
        bits = rng.choice([8, 16])
        if bits == 8:
            base = rng.choice([0, 32, 64, 96, 128])
        else:
            base = rng.choice([0, 32, 64])
        bases.append(BaseRegion(f"B{i}", base, bits))

    objects, _ = _make_objects(
        rng, n, hs,
        sizes=(8, 16, 24, 32), alignments=(4, 8), fixed_prob=0.45,
    )
    nr = n_refs if n_refs is not None else rng.randint(1, 7)
    refs = _make_refs(rng, objects, n, nr, slot_stride=2)

    return HeapSpec(
        name=name,
        heap_start=0,
        heap_size=hs,
        bases=tuple(bases),
        objects=tuple(objects),
        refs=tuple(refs),
        trampoline=TrampolinePolicy(size=8, alignment=8, wide_bits=64),
        endian="little",
    )


def random_tight_spec(
    rng: random.Random | int | None = None,
    *,
    name: str = "tight",
    n_objects: int | None = None,
    n_refs: int | None = None,
) -> HeapSpec:
    """Generate a tiny spec whose 8-bit windows only cover part of the heap.

    Bases are spread across a 192-320 byte heap with signed-8 reach windows
    of 256 bytes; pinned objects placed across window boundaries create the
    per-object single-base conflicts that force trampolines.  The scale
    stays small enough for the independent brute-force oracle.
    """
    rng = _coerce_rng(rng)
    hs = rng.choice([192, 256, 320])
    n = n_objects if n_objects is not None else rng.randint(2, 3)

    base_positions = [64, 128, 192, 256]
    chosen = rng.sample(base_positions, k=rng.randint(1, 2))
    bases = tuple(
        BaseRegion(f"B{i}", pos, 8) for i, pos in enumerate(sorted(chosen))
    )

    objects, _ = _make_objects(
        rng, n, hs,
        sizes=(8, 16, 24), alignments=(8, 16), fixed_prob=0.65,
    )
    nr = n_refs if n_refs is not None else rng.randint(2, 6)
    refs = _make_refs(rng, objects, n, nr, slot_stride=2)

    return HeapSpec(
        name=name,
        heap_start=0,
        heap_size=hs,
        bases=bases,
        objects=tuple(objects),
        refs=tuple(refs),
        trampoline=TrampolinePolicy(size=8, alignment=8, wide_bits=64),
        endian="little",
    )
