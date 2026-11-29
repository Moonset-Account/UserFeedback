"""Offline location-table updates for interleaved media-checker records.

The media checker delivers two kinds of evidence, interleaved:

* **block-checksum records** -- a checksum over a logical block plus the
  physical sectors that were actually read to compute it.  Reads may jump
  forward, so the record's read set need not be contiguous.
* **forward-skip receipts** -- ``[start, resume)`` is a physical window the
  head *forwarded over*: those sectors were never read, so whatever lived
  there is unproven.

This module maintains the offline location table (logical block -> physical
chain, per-block health, reserved patch area) and applies those records with
the following rules:

R1  A checksum record is first *proven*: every physical sector it claims to
    have read must belong to the current mapping chain of the logical range it
    covers, must lie inside the named read head's scan boundary, and must not
    be a sector a skip receipt already declared unread.
R2  Only a record whose captured generation is not older than the block's
    current chain generation, and whose declared chain equals the live chain
    cell by cell, may update the block's health.  A late record is refused and
    leaves health untouched; the block is still surfaced for review.
R3  One backfill record may fill gaps spanning several segments.  Patch slots
    are allocated only for sub-segments that are not already patched; an
    already-patched sub-segment keeps its original provenance.
R4  Replaying the same backfill record allocates no new patch slot and leaves
    the table byte-for-byte unchanged.

All operations are offline and pure data: nothing here issues a read, touches
a device, or talks to a network.  Refusals are reported as result values, not
raised, so a stream of interleaved records can be applied without unwinding.

Public API
----------
Data types:  Interval, MappedSegment, ReadHead, AccessCheck, ChecksumRecord,
             SkipReceipt, PatchArea, PatchSlot.
Table:       LocationTable (map_chain, health, chain, to_dict, from_dict).
Application: apply_observation, apply_skip, apply_backfill, apply_record,
             apply_stream.
Reporting:   needs_review, run_demo.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "GENESIS",
    "VERIFIED",
    "SUSPECT",
    "UNTRACKED",
    "HEALTH_VALUES",
    "BAND_A",
    "BAND_B",
    "Interval",
    "MappedSegment",
    "ReadHead",
    "AccessCheck",
    "ChecksumRecord",
    "SkipReceipt",
    "PatchSlot",
    "PatchArea",
    "LocationTable",
    "ObservationResult",
    "SkipResult",
    "BackfillResult",
    "apply_observation",
    "apply_skip",
    "apply_backfill",
    "apply_record",
    "apply_stream",
    "needs_review",
    "merge_intervals",
    "expand_chain",
    "run_demo",
]

GENESIS = 0

VERIFIED = "verified"
SUSPECT = "suspect"
UNTRACKED = "untracked"
HEALTH_VALUES = (VERIFIED, SUSPECT, UNTRACKED)

# Read-head classes.  The checker scans the medium in two disjoint bands; the
# band is informational and identifies which head class produced a record.
BAND_A = 1
BAND_B = 2
BANDS = (BAND_A, BAND_B)


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def _as_int(value: Any, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value}")


def _as_band(value: Any, name: str) -> None:
    _as_int(value, name)
    if value not in BANDS:
        raise ValueError(f"{name} must be one of {BANDS}, got {value}")


# ---------------------------------------------------------------------------
# Intervals
# ---------------------------------------------------------------------------


@dataclass(frozen=True, order=True)
class Interval:
    """Half-open physical range ``[start, end)``."""

    start: int
    end: int

    def __post_init__(self) -> None:
        _as_int(self.start, "interval.start")
        _as_int(self.end, "interval.end")
        if self.end < self.start:
            raise ValueError(f"interval end {self.end} precedes start {self.start}")

    def __len__(self) -> int:
        return self.end - self.start

    def contains(self, sector: int) -> bool:
        return self.start <= sector < self.end

    def overlaps(self, other: "Interval") -> bool:
        return self.start < other.end and other.start < self.end

    def intersection(self, other: "Interval") -> "Interval | None":
        lo = max(self.start, other.start)
        hi = min(self.end, other.end)
        return Interval(lo, hi) if lo < hi else None

    def to_tuple(self) -> tuple[int, int]:
        return (self.start, self.end)


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Return sorted, merged, disjoint intervals."""

    ordered = sorted(intervals, key=lambda iv: (iv.start, iv.end))
    merged: list[Interval] = []
    for iv in ordered:
        if merged and iv.start <= merged[-1].end:
            last = merged[-1]
            merged[-1] = Interval(last.start, max(last.end, iv.end))
        else:
            merged.append(iv)
    return merged


def _runs_to_intervals(sectors: Iterable[int]) -> list[Interval]:
    ordered = sorted(set(sectors))
    if not ordered:
        return []
    runs: list[Interval] = []
    lo = hi = ordered[0]
    for sector in ordered[1:]:
        if sector == hi + 1:
            hi = sector
            continue
        runs.append(Interval(lo, hi + 1))
        lo = hi = sector
    runs.append(Interval(lo, hi + 1))
    return runs


# ---------------------------------------------------------------------------
# Mapping primitives
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MappedSegment:
    """One ``lba -> pba`` run of a logical block's physical chain."""

    lba: int
    pba: int
    nblocks: int
    patched_by: int | None = None

    def __post_init__(self) -> None:
        _as_int(self.lba, "segment.lba")
        _as_int(self.pba, "segment.pba")
        _as_int(self.nblocks, "segment.nblocks")
        if self.nblocks < 1:
            raise ValueError(f"segment.nblocks must be >= 1, got {self.nblocks}")
        if self.patched_by is not None:
            _as_int(self.patched_by, "segment.patched_by")

    @property
    def lba_end(self) -> int:
        return self.lba + self.nblocks

    @property
    def pba_end(self) -> int:
        return self.pba + self.nblocks

    @property
    def is_patch(self) -> bool:
        return self.patched_by is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "lba": self.lba,
            "pba": self.pba,
            "nblocks": self.nblocks,
            "patched_by": self.patched_by,
        }


def _expand(chain: Sequence[MappedSegment]) -> dict[int, int]:
    table: dict[int, int] = {}
    for seg in chain:
        for offset in range(seg.nblocks):
            table[seg.lba + offset] = seg.pba + offset
    return table


def expand_chain(chain: Sequence[MappedSegment]) -> dict[int, int]:
    """Expand a segment chain into a ``lba -> pba`` dict."""

    return _expand(chain)


def _normalise_chain(segments: Sequence[MappedSegment], start_lba: int) -> list[MappedSegment]:
    """Validate that segments tile ``[start_lba, ...)`` with no gap or overlap."""

    ordered = sorted(segments, key=lambda s: s.lba)
    cursor = start_lba
    for seg in ordered:
        if seg.lba != cursor:
            raise ValueError(
                f"chain segment at lba {seg.lba} does not continue the tiling at {cursor}"
            )
        cursor = seg.lba_end
    return ordered


# ---------------------------------------------------------------------------
# Read heads and access checks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadHead:
    """A checker head and the physical frontier its scan has reached."""

    head_id: str
    frontier: int
    band: int = BAND_A

    def __post_init__(self) -> None:
        if not isinstance(self.head_id, str) or not self.head_id:
            raise ValueError("head_id must be a non-empty string")
        _as_int(self.frontier, "frontier")
        _as_band(self.band, "band")

    def covers(self, sector: int) -> bool:
        return sector < self.frontier

    def to_dict(self) -> dict[str, Any]:
        return {"head_id": self.head_id, "frontier": self.frontier, "band": self.band}


@dataclass(frozen=True)
class AccessCheck:
    """An access-check interval: the logical range the current read checks."""

    lba: int
    nblocks: int
    label: str = ""

    def __post_init__(self) -> None:
        _as_int(self.lba, "access.lba")
        _as_int(self.nblocks, "access.nblocks")
        if self.nblocks < 1:
            raise ValueError(f"access.nblocks must be >= 1, got {self.nblocks}")
        if not isinstance(self.label, str):
            raise TypeError("access.label must be a str")

    @property
    def lba_end(self) -> int:
        return self.lba + self.nblocks

    def contains(self, lba: int) -> bool:
        return self.lba <= lba < self.lba_end

    def to_dict(self) -> dict[str, Any]:
        return {"lba": self.lba, "nblocks": self.nblocks, "label": self.label}


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChecksumRecord:
    """A block checksum plus the physical sectors actually read.

    ``chain`` is the mapping the checker saw when it captured the record:
    a tuple of ``(lba, pba, nblocks)`` runs that tile ``[lba, lba+nblocks)``.
    ``read_sectors`` are the physical sectors it read (forward jumps allowed).
    ``generation`` is the location-table generation at capture time.
    """

    lba: int
    nblocks: int
    generation: int
    chain: tuple[tuple[int, int, int], ...]
    read_sectors: tuple[Interval, ...] = ()
    heads: tuple[str, ...] = ()
    digest: str | None = None
    label: str = ""

    def __post_init__(self) -> None:
        _as_int(self.lba, "record.lba")
        _as_int(self.nblocks, "record.nblocks")
        _as_int(self.generation, "record.generation")
        if self.nblocks < 1:
            raise ValueError("a checksum record must cover at least one block")
        if not isinstance(self.label, str):
            raise TypeError("record.label must be a str")
        if self.digest is not None and (not isinstance(self.digest, str) or not self.digest):
            raise ValueError("record.digest must be a non-empty string")
        if not isinstance(self.chain, tuple) or not self.chain:
            raise ValueError("record.chain must be a non-empty tuple of (lba, pba, nblocks)")

        cursor = self.lba
        for run in self.chain:
            if not isinstance(run, tuple) or len(run) != 3:
                raise TypeError("each record.chain entry must be a 3-tuple")
            run_lba, run_pba, run_n = run
            _as_int(run_lba, "chain.lba")
            _as_int(run_pba, "chain.pba")
            _as_int(run_n, "chain.nblocks")
            if run_n < 1:
                raise ValueError("chain run must cover at least one block")
            if run_lba != cursor:
                raise ValueError(
                    f"record.chain run at lba {run_lba} breaks the tiling at {cursor}"
                )
            cursor += run_n
        if cursor != self.lba + self.nblocks:
            raise ValueError(
                f"record.chain covers {cursor - self.lba} blocks but record.nblocks "
                f"is {self.nblocks}"
            )

        spans = []
        for item in self.read_sectors:
            if not isinstance(item, Interval):
                raise TypeError("record.read_sectors must contain Interval objects")
            spans.append(item)
        object.__setattr__(self, "read_sectors", tuple(merge_intervals(spans)))
        if not isinstance(self.heads, tuple) or not all(
            isinstance(h, str) and h for h in self.heads
        ):
            raise ValueError("record.heads must be a tuple of non-empty strings")

    @property
    def record_id(self) -> str:
        return self.digest or f"sum:{self.lba}+{self.nblocks}@{self.generation}"

    @property
    def lba_end(self) -> int:
        return self.lba + self.nblocks

    def physical_map(self) -> dict[int, int]:
        table: dict[int, int] = {}
        for run_lba, run_pba, run_n in self.chain:
            for offset in range(run_n):
                table[run_lba + offset] = run_pba + offset
        return table

    def to_dict(self) -> dict[str, Any]:
        return {
            "lba": self.lba,
            "nblocks": self.nblocks,
            "generation": self.generation,
            "chain": [list(run) for run in self.chain],
            "read_sectors": [list(iv.to_tuple()) for iv in self.read_sectors],
            "heads": list(self.heads),
            "digest": self.digest,
            "label": self.label,
        }


@dataclass(frozen=True)
class SkipReceipt:
    """A forward-skip receipt: ``[start, resume)`` was forwarded, not read."""

    start: int
    resume: int
    head_id: str
    generation: int
    label: str = ""
    digest: str | None = None

    def __post_init__(self) -> None:
        _as_int(self.start, "skip.start")
        _as_int(self.resume, "skip.resume")
        _as_int(self.generation, "skip.generation")
        if self.resume < self.start:
            raise ValueError("skip.resume precedes skip.start")
        if not isinstance(self.head_id, str) or not self.head_id:
            raise ValueError("skip.head_id must be a non-empty string")
        if not isinstance(self.label, str):
            raise TypeError("skip.label must be a str")
        if self.digest is not None and (not isinstance(self.digest, str) or not self.digest):
            raise ValueError("skip.digest must be a non-empty string")

    @property
    def window(self) -> Interval:
        return Interval(self.start, self.resume)

    @property
    def record_id(self) -> str:
        return self.digest or f"skip:{self.start}:{self.resume}@{self.generation}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "resume": self.resume,
            "head_id": self.head_id,
            "generation": self.generation,
            "label": self.label,
            "digest": self.digest,
        }


# ---------------------------------------------------------------------------
# Reserved patch area
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PatchSlot:
    """One allocated contiguous run inside the reserved patch area."""

    slot_id: int
    pba: int
    nblocks: int

    def to_dict(self) -> dict[str, Any]:
        return {"slot_id": self.slot_id, "pba": self.pba, "nblocks": self.nblocks}


def _take(extents: Sequence[Interval], nblocks: int) -> tuple[list[tuple[int, int]], list[Interval]]:
    """Take *nblocks* from the front of *extents*, splitting a run if needed."""

    pieces: list[tuple[int, int]] = []
    rest: list[Interval] = []
    need = nblocks
    for iv in extents:
        size = len(iv)
        if need <= 0:
            rest.append(iv)
        elif size <= need:
            pieces.append((iv.start, size))
            need -= size
        else:
            pieces.append((iv.start, need))
            rest.append(Interval(iv.start + need, iv.end))
            need = 0
    if need > 0:
        raise ValueError(f"patch area has {sum(len(iv) for iv in extents)} free blocks, need {nblocks}")
    return pieces, rest


class PatchArea:
    """A reserved physical area from which patch slots are carved out."""

    def __init__(self, free: Sequence[Interval] = (), slot_size: int = 1) -> None:
        _as_int(slot_size, "patch_area.slot_size")
        if slot_size < 1:
            raise ValueError("patch_area.slot_size must be >= 1")
        extents = []
        for item in free:
            if isinstance(item, Interval):
                extents.append(item)
            elif isinstance(item, (tuple, list)) and len(item) == 2:
                extents.append(Interval(int(item[0]), int(item[1])))
            else:
                raise TypeError("patch area free space must be Interval or (start, end)")
        self.slot_size = slot_size
        self._free = merge_intervals(extents)

    def free_blocks(self) -> int:
        return sum(len(iv) for iv in self._free)

    def free_extents(self) -> list[Interval]:
        return list(self._free)

    def plan(self, nblocks: int) -> list[tuple[int, int]]:
        """Plan an allocation without mutating the area."""

        _as_int(nblocks, "allocate.nblocks")
        if nblocks < 1:
            raise ValueError("allocation must request at least one block")
        pieces, _ = _take(self._free, nblocks)
        return pieces

    def snapshot(self) -> tuple[list[Interval], int]:
        return (list(self._free), self.slot_size)

    def restore(self, snapshot: tuple[list[Interval], int]) -> None:
        extents, slot_size = snapshot
        self._free = list(extents)
        self.slot_size = slot_size

    def commit(self, extents: Sequence[Interval]) -> None:
        self._free = merge_intervals(extents)

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_size": self.slot_size,
            "free": [list(iv.to_tuple()) for iv in self._free],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PatchArea":
        if not isinstance(data, Mapping):
            raise TypeError("patch_area state must be a mapping")
        raw = data.get("free", [])
        if not isinstance(raw, list):
            raise TypeError("patch_area.free must be a list")
        free = []
        for item in raw:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise TypeError("patch_area.free entries must be [start, end] pairs")
            free.append(Interval(int(item[0]), int(item[1])))
        slot_size = data.get("slot_size", 1)
        _as_int(slot_size, "patch_area.slot_size")
        return cls(free, slot_size=slot_size)


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass
class ObservationResult:
    """Outcome of applying one checksum record."""

    record_id: str
    lba: int
    nblocks: int
    status: str  # verified | suspect | refused | duplicate | superseded
    reason: str
    detail: str = ""
    defect_windows: list[dict[str, int]] = field(default_factory=list)
    generation: int = 0

    @property
    def accepted(self) -> bool:
        return self.status in (VERIFIED, SUSPECT)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "lba": self.lba,
            "nblocks": self.nblocks,
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
            "defect_windows": [dict(w) for w in self.defect_windows],
            "generation": self.generation,
        }


@dataclass
class SkipResult:
    """Outcome of applying one forward-skip receipt."""

    record_id: str
    status: str  # applied | ignored
    reason: str = ""
    affected: list[int] = field(default_factory=list)
    window: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "status": self.status,
            "reason": self.reason,
            "affected": list(self.affected),
            "window": dict(self.window),
        }


@dataclass
class BackfillResult:
    """Outcome of applying one backfill record to the reserved patch area."""

    record_id: str
    status: str  # applied | already_applied | refused
    reason: str = ""
    detail: str = ""
    patched: list[dict[str, Any]] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)
    slots: list[dict[str, Any]] = field(default_factory=list)
    free_before: int = 0
    free_after: int = 0

    @property
    def allocated(self) -> int:
        return len(self.slots)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
            "patched": [dict(p) for p in self.patched],
            "kept": [dict(k) for k in self.kept],
            "slots": [dict(s) for s in self.slots],
            "free_before": self.free_before,
            "free_after": self.free_after,
        }


# ---------------------------------------------------------------------------
# Location table
# ---------------------------------------------------------------------------


class LocationTable:
    """Offline location table: chains, health, patch provenance, audit log."""

    def __init__(self, patch_area: PatchArea | None = None) -> None:
        self._generation = GENESIS
        self._chains: dict[int, list[MappedSegment]] = {}
        self._chain_generation: dict[int, int] = {}
        self._health: dict[int, str] = {}
        self._verified_at: dict[int, int] = {}
        self._defects: dict[int, list[Interval]] = {}
        self._pending: dict[int, str] = {}
        self._last_observation: dict[int, int] = {}
        self._skips: list[tuple[Interval, int, str]] = []
        self._seen_checksums: set[str] = set()
        self._patch_area = patch_area if patch_area is not None else PatchArea()
        self._patch_sources: dict[int, str] = {}
        self._applied_backfills: set[str] = set()
        self._next_slot = 0
        self._log: list[dict[str, Any]] = []

    # -- read-only views -------------------------------------------------

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def patch_area(self) -> PatchArea:
        return self._patch_area

    def chain(self, lba: int) -> list[MappedSegment]:
        return list(self._chains.get(lba, ()))

    def chain_generation(self, lba: int) -> int:
        return self._chain_generation.get(lba, GENESIS)

    def health(self, lba: int) -> str:
        return self._health.get(lba, UNTRACKED)

    def verified_at(self, lba: int) -> int:
        return self._verified_at.get(lba, GENESIS)

    def defect_windows(self, lba: int) -> list[Interval]:
        return list(self._defects.get(lba, ()))

    def pending_reason(self, lba: int) -> str | None:
        return self._pending.get(lba)

    def patch_sources(self) -> dict[int, str]:
        return dict(self._patch_sources)

    def patch_source(self, slot_id: int) -> str | None:
        return self._patch_sources.get(slot_id)

    def skip_windows(self) -> list[dict[str, Any]]:
        return [
            {"start": iv.start, "end": iv.end, "generation": gen, "head_id": head}
            for iv, gen, head in self._skips
        ]

    def lbas(self) -> list[int]:
        return sorted(self._chains)

    def audit_log(self) -> list[dict[str, Any]]:
        return [json.loads(json.dumps(entry)) for entry in self._log]

    def _skipped(self, sector: int, record_generation: int) -> bool:
        """True if a skip receipt at/after *record_generation* covers *sector*.

        A skip stamped with an older generation cannot contradict the record:
        the record may have re-read those sectors in a later pass.  A skip
        stamped at the same or a newer generation did happen inside the same
        pass, so a record claiming to have read through it is inconsistent.
        """

        return any(
            gen >= record_generation and iv.contains(sector)
            for iv, gen, _ in self._skips
        )

    # -- mapping ---------------------------------------------------------

    def map_chain(self, lba: int, segments: Sequence[MappedSegment]) -> int:
        """Install or replace the physical chain of one logical block.

        Returns the chain generation.  A chain identical to the current one is
        a no-op; any real change advances the table generation and therefore
        invalidates a prior verification (``needs_review`` will surface it).
        """

        _as_int(lba, "lba")
        chain = _normalise_chain(list(segments), lba)
        if not chain:
            raise ValueError("map_chain needs at least one segment")
        existing = self._chains.get(lba)
        if existing is not None and [s.to_dict() for s in existing] == [s.to_dict() for s in chain]:
            return self._chain_generation[lba]

        self._generation += 1
        self._chains[lba] = chain
        self._chain_generation[lba] = self._generation
        # A moved mapping is no longer proven: drop to suspect so the block is
        # surfaced for review until a current checksum re-proves it.
        if self._health.get(lba, UNTRACKED) != UNTRACKED:
            self._health[lba] = SUSPECT
            self._pending[lba] = "mapping_changed"
        else:
            self._health[lba] = SUSPECT
            self._verified_at[lba] = GENESIS
        self._log.append(
            {
                "op": "map_chain",
                "lba": lba,
                "generation": self._generation,
                "chain": [s.to_dict() for s in chain],
            }
        )
        return self._generation

    def advance_generation(self, note: str = "checker_pass") -> int:
        """Start a new checker pass.

        Record generations are stamps on the location-table timeline; a later
        pass re-reads sectors that an earlier pass forwarded over, so its
        records must out-rank earlier skip receipts.  Health is preserved.
        """

        self._generation += 1
        self._log.append({"op": "advance_generation", "generation": self._generation, "note": note})
        return self._generation

    def _add_defects(self, lba: int, windows: Iterable[Interval]) -> None:
        merged = merge_intervals([*self._defects.get(lba, ()), *windows])
        if merged:
            self._defects[lba] = merged
        else:
            self._defects.pop(lba, None)

    # -- serialisation ---------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 1,
            "generation": self._generation,
            "next_slot": self._next_slot,
            "chains": {
                str(lba): [s.to_dict() for s in chain]
                for lba, chain in sorted(self._chains.items())
            },
            "chain_generation": {
                str(lba): gen for lba, gen in sorted(self._chain_generation.items())
            },
            "health": {str(lba): h for lba, h in sorted(self._health.items())},
            "verified_at": {str(lba): g for lba, g in sorted(self._verified_at.items())},
            "defect_windows": {
                str(lba): [list(iv.to_tuple()) for iv in wins]
                for lba, wins in sorted(self._defects.items())
            },
            "pending": {str(lba): why for lba, why in sorted(self._pending.items())},
            "last_observation": {
                str(lba): gen for lba, gen in sorted(self._last_observation.items())
            },
            "skip_windows": [
                {"start": iv.start, "end": iv.end, "generation": gen, "head_id": head}
                for iv, gen, head in self._skips
            ],
            "seen_checksums": sorted(self._seen_checksums),
            "patch_area": self._patch_area.to_dict(),
            "patch_sources": {str(k): v for k, v in sorted(self._patch_sources.items())},
            "applied_backfills": sorted(self._applied_backfills),
            "audit_log": self.audit_log(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "LocationTable":
        if not isinstance(data, Mapping):
            raise TypeError("state must be a mapping")
        if data.get("schema", 1) != 1:
            raise ValueError(f"unsupported state schema {data.get('schema')!r}")
        table = cls()

        chains = data.get("chains", {})
        if not isinstance(chains, Mapping):
            raise TypeError("state.chains must be a mapping")
        for key, segs in chains.items():
            lba = int(key)
            if not isinstance(segs, list) or not segs:
                raise TypeError(f"chain of block {lba} must be a non-empty list")
            parsed = []
            for seg in segs:
                if not isinstance(seg, Mapping):
                    raise TypeError("chain segments must be mappings")
                parsed.append(
                    MappedSegment(
                        lba=seg.get("lba"),
                        pba=seg.get("pba"),
                        nblocks=seg.get("nblocks"),
                        patched_by=seg.get("patched_by"),
                    )
                )
            table._chains[lba] = _normalise_chain(parsed, lba)

        table._generation = _state_int(data, "generation", GENESIS)
        table._next_slot = _state_int(data, "next_slot", 0)

        for key, value in _state_map(data, "chain_generation").items():
            table._chain_generation[int(key)] = _state_int_value(value, "chain_generation")
        for key, value in _state_map(data, "health").items():
            if value not in HEALTH_VALUES:
                raise ValueError(f"unknown health value {value!r}")
            table._health[int(key)] = value
        for key, value in _state_map(data, "verified_at").items():
            table._verified_at[int(key)] = _state_int_value(value, "verified_at")
        for key, value in _state_map(data, "last_observation").items():
            table._last_observation[int(key)] = _state_int_value(value, "last_observation")
        for key, value in _state_map(data, "pending").items():
            if not isinstance(value, str):
                raise TypeError("pending reasons must be strings")
            table._pending[int(key)] = value
        for key, value in _state_map(data, "defect_windows").items():
            if not isinstance(value, list):
                raise TypeError("defect windows must be lists")
            windows = []
            for item in value:
                if not isinstance(item, (list, tuple)) or len(item) != 2:
                    raise TypeError("defect window entries must be [start, end]")
                windows.append(Interval(int(item[0]), int(item[1])))
            table._defects[int(key)] = merge_intervals(windows)

        for entry in data.get("skip_windows", []):
            if not isinstance(entry, Mapping):
                raise TypeError("skip_windows entries must be mappings")
            table._skips.append(
                (
                    Interval(int(entry["start"]), int(entry["end"])),
                    int(entry["generation"]),
                    str(entry["head_id"]),
                )
            )

        table._seen_checksums = set(_state_str_list(data, "seen_checksums"))
        table._applied_backfills = set(_state_str_list(data, "applied_backfills"))

        for key, value in _state_map(data, "patch_sources").items():
            if not isinstance(value, str):
                raise TypeError("patch_sources values must be record ids")
            table._patch_sources[int(key)] = value

        area_state = data.get("patch_area")
        if area_state is not None:
            if not isinstance(area_state, Mapping):
                raise TypeError("state.patch_area must be a mapping")
            table._patch_area = PatchArea.from_dict(area_state)

        log = data.get("audit_log", [])
        if not isinstance(log, list) or not all(isinstance(e, Mapping) for e in log):
            raise TypeError("state.audit_log must be a list of mappings")
        table._log = [dict(e) for e in log]
        return table


def _state_map(data: Mapping[str, Any], key: str) -> Mapping[Any, Any]:
    value = data.get(key, {})
    if not isinstance(value, Mapping):
        raise TypeError(f"state.{key} must be a mapping")
    return value


def _state_int(data: Mapping[str, Any], key: str, default: int) -> int:
    value = data.get(key, default)
    _as_int(value, f"state.{key}")
    return value


def _state_int_value(value: Any, name: str) -> int:
    _as_int(value, f"state[{name!r}]")
    return value


def _state_str_list(data: Mapping[str, Any], key: str) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise TypeError(f"state.{key} must be a list of strings")
    return value


# ---------------------------------------------------------------------------
# Observation
# ---------------------------------------------------------------------------


def _coverage(record: ChecksumRecord) -> set[int]:
    covered: set[int] = set()
    for iv in record.read_sectors:
        covered.update(range(iv.start, iv.end))
    return covered


def _head_ok(record: ChecksumRecord, heads: Mapping[str, ReadHead], sector: int) -> tuple[bool, str]:
    if not record.heads:
        return True, ""
    for head_id in record.heads:
        head = heads.get(head_id)
        if head is None:
            raise ValueError(f"record names unknown read head {head_id!r}")
        if head.covers(sector):
            return True, ""
    return False, f"sector {sector} is past the scan boundary of heads {list(record.heads)}"


def apply_observation(
    table: LocationTable,
    record: ChecksumRecord,
    heads: Sequence[ReadHead] = (),
    access: Sequence[AccessCheck] = (),
) -> ObservationResult:
    """Prove one checksum record, then update health only if it matches live.

    ``access`` are the access-check intervals of the current pass.  When
    supplied, a physical sector counts as *read* only if it is both in the
    record's read set and falls inside an access-check interval; a record that
    claims sectors outside the checked range is refused rather than trusted.
    """

    if not isinstance(table, LocationTable):
        raise TypeError("table must be a LocationTable")
    if not isinstance(record, ChecksumRecord):
        raise TypeError("record must be a ChecksumRecord")

    rid = record.record_id
    if rid in table._seen_checksums:
        return ObservationResult(
            record_id=rid,
            lba=record.lba,
            nblocks=record.nblocks,
            status="duplicate",
            reason="record_already_processed",
            detail="a checksum record is proved at most once",
            generation=record.generation,
        )

    if record.lba not in table._chains:
        return _refuse(
            table, record, "unmapped_logical", f"block {record.lba} has no location mapping"
        )

    chain_gen = table.chain_generation(record.lba)
    if record.generation < chain_gen:
        return _refuse(
            table,
            record,
            "chain_stale",
            f"record captured at generation {record.generation} but block "
            f"{record.lba} chain is now generation {chain_gen}",
        )

    current = _expand(table.chain(record.lba))
    expected = record.physical_map()

    # Access-check intervals are logical; map them onto the record's chain.
    required_lbas: set[int] | None = None
    if access:
        required_lbas = set()
        for check in access:
            if not isinstance(check, AccessCheck):
                raise TypeError("access must contain AccessCheck objects")
            for lba in range(check.lba, check.lba_end):
                if lba in expected:
                    required_lbas.add(lba)
        if not required_lbas:
            return _refuse(
                table,
                record,
                "no_access_check_overlap",
                "none of the access-check intervals overlaps this record",
            )

    if current != expected:
        diff = sorted(
            lba
            for lba in set(current) | set(expected)
            if current.get(lba) != expected.get(lba)
        )
        return _refuse(
            table,
            record,
            "chain_mismatch",
            f"record chain disagrees with live chain at lbas {diff[:8]}",
        )

    head_map = {h.head_id: h for h in heads}
    read: set[int] = set()
    allowed = set(expected.values())
    for sector in sorted(_coverage(record)):
        if sector not in allowed:
            return _refuse(
                table,
                record,
                "read_outside_chain",
                f"read sector {sector} is not on the chain of block {record.lba}",
            )
        if table._skipped(sector, record.generation):
            return _refuse(
                table,
                record,
                "read_contradicts_skip",
                f"read sector {sector} lies inside a forward-skip window",
            )
        ok, why = _head_ok(record, head_map, sector)
        if not ok:
            return _refuse(table, record, "outside_scan_boundary", why)
        read.add(sector)

    if record.generation < table._last_observation.get(record.lba, GENESIS):
        table._seen_checksums.add(rid)
        return ObservationResult(
            record_id=rid,
            lba=record.lba,
            nblocks=record.nblocks,
            status="superseded",
            reason="older_than_previous_observation",
            detail="a newer observation of this block has already been applied",
            generation=record.generation,
        )

    if required_lbas is not None:
        read_lbas = {
            lba for lba, pba in expected.items() if pba in read
        }
        if not required_lbas <= read_lbas:
            table._seen_checksums.add(rid)
            table._pending[record.lba] = "checksum_skipped_access"
            unread = sorted(required_lbas - read_lbas)
            table._add_defects(
                record.lba, [Interval(pba, pba + 1) for pba in (expected[l] for l in unread)]
            )
            table._health[record.lba] = SUSPECT
            result = ObservationResult(
                record_id=rid,
                lba=record.lba,
                nblocks=record.nblocks,
                status=SUSPECT,
                reason="access_check_not_read",
                detail=f"access-check lbas {unread[:8]} were not covered by the read",
                defect_windows=[
                    {"pba": expected[l], "nblocks": 1} for l in unread
                ],
                generation=record.generation,
            )
            table._log.append({"op": "observe", **result.to_dict()})
            return result

    missing = sorted(allowed - read)
    table._seen_checksums.add(rid)
    table._last_observation[record.lba] = record.generation

    if missing:
        windows = _runs_to_intervals(missing)
        table._add_defects(record.lba, windows)
        table._health[record.lba] = SUSPECT
        table._pending[record.lba] = "incomplete_read"
        result = ObservationResult(
            record_id=rid,
            lba=record.lba,
            nblocks=record.nblocks,
            status=SUSPECT,
            reason="incomplete_read",
            detail=f"{len(missing)} chain sectors were not read",
            defect_windows=[{"pba": iv.start, "nblocks": len(iv)} for iv in windows],
            generation=record.generation,
        )
    else:
        table._health[record.lba] = VERIFIED
        table._verified_at[record.lba] = record.generation
        table._defects.pop(record.lba, None)
        table._pending.pop(record.lba, None)
        result = ObservationResult(
            record_id=rid,
            lba=record.lba,
            nblocks=record.nblocks,
            status=VERIFIED,
            reason="chain_confirmed",
            detail="every chain sector was proven and the chain is current",
            generation=record.generation,
        )

    table._log.append({"op": "observe", **result.to_dict()})
    return result


def _refuse(
    table: LocationTable, record: ChecksumRecord, reason: str, detail: str
) -> ObservationResult:
    table._seen_checksums.add(record.record_id)
    table._pending[record.lba] = f"late_checksum:{reason}"
    result = ObservationResult(        record_id=record.record_id,
        lba=record.lba,
        nblocks=record.nblocks,
        status="refused",
        reason=reason,
        detail=detail,
        generation=record.generation,
    )
    table._log.append({"op": "observe", **result.to_dict()})
    return result


# ---------------------------------------------------------------------------
# Forward-skip receipts
# ---------------------------------------------------------------------------


def apply_skip(
    table: LocationTable,
    receipt: SkipReceipt,
    heads: Sequence[ReadHead] = (),
) -> SkipResult:
    """Record a forward skip and downgrade every block whose chain it cuts.

    A block whose verification happened *after* the skip was taken is not
    downgraded: its later checksum already covered the skipped sectors again.
    """

    if not isinstance(table, LocationTable):
        raise TypeError("table must be a LocationTable")
    if not isinstance(receipt, SkipReceipt):
        raise TypeError("receipt must be a SkipReceipt")
    if heads:
        known = {h.head_id for h in heads}
        if receipt.head_id not in known:
            raise ValueError(f"skip receipt names unknown read head {receipt.head_id!r}")

    window = receipt.window
    table._skips.append((window, receipt.generation, receipt.head_id))
    affected: list[int] = []
    for lba in sorted(table._chains):
        if table.verified_at(lba) > receipt.generation:
            # the block was fully re-read after this skip was taken
            continue
        hits: list[Interval] = []
        for seg in table._chains[lba]:
            hit = Interval(seg.pba, seg.pba_end).intersection(window)
            if hit is not None:
                hits.append(hit)
        if not hits:
            continue
        if table._health[lba] == VERIFIED:
            table._health[lba] = SUSPECT
        table._pending[lba] = "skipped_sectors"
        # Only remember the window if it is not already covered by a later
        # proven read; the read that proved it happened after the skip.
        table._add_defects(lba, hits)
        affected.append(lba)

    result = SkipResult(
        record_id=receipt.record_id,
        status="applied",
        reason="forward_skip",
        affected=affected,
        window={"start": window.start, "end": window.end},
    )
    table._log.append({"op": "skip", **result.to_dict()})
    return result


# ---------------------------------------------------------------------------
# Backfill into the reserved patch area
# ---------------------------------------------------------------------------


def _as_gaps(gaps: Iterable[Any], start: int, end: int) -> list[Interval]:
    out: list[Interval] = []
    for gap in gaps:
        if isinstance(gap, Interval):
            iv = gap
        elif isinstance(gap, AccessCheck):
            iv = Interval(gap.lba, gap.lba_end)
        elif isinstance(gap, (tuple, list)) and len(gap) == 2:
            iv = Interval(int(gap[0]), int(gap[0]) + int(gap[1]))
        else:
            raise TypeError("a gap must be Interval, AccessCheck or (lba, nblocks)")
        if iv.start < start or iv.end > end:
            raise ValueError(f"gap {iv.to_tuple()} leaves the record range [{start}, {end})")
        if iv.end > iv.start:
            out.append(iv)
    return merge_intervals(out)


def _default_gaps(record: ChecksumRecord) -> list[Interval]:
    read = _coverage(record)
    unread = [lba for lba, pba in record.physical_map().items() if pba not in read]
    return _runs_to_intervals(unread)


def apply_backfill(
    table: LocationTable,
    area: PatchArea | None,
    record: ChecksumRecord,
    gaps: Iterable[Any] | None = None,
) -> BackfillResult:
    """Fill *gaps* of a proven record from the reserved patch area.

    *area* must be the table's own reserved patch area
    (``table.patch_area``) or ``None``; the location table owns the patch
    area so that ``to_dict``/``from_dict`` stay consistent.

    *gaps* default to every LBA whose chain sector the record did not read.
    They may span several mapping segments.  Already-patched sub-segments keep
    their provenance and consume no new slot.  Replaying the same record is a
    no-op.
    """

    if not isinstance(table, LocationTable):
        raise TypeError("table must be a LocationTable")
    if area is None:
        area = table.patch_area
    if not isinstance(area, PatchArea):
        raise TypeError("area must be a PatchArea")
    if area is not table.patch_area:
        raise ValueError(
            "the patch area passed to apply_backfill must be table.patch_area"
        )
    if not isinstance(record, ChecksumRecord):
        raise TypeError("record must be a ChecksumRecord")

    rid = record.record_id
    if rid in table._applied_backfills:
        return BackfillResult(
            record_id=rid,
            status="already_applied",
            reason="replay",
            detail="the same backfill record was already applied; no slot allocated",
            free_before=area.free_blocks(),
            free_after=area.free_blocks(),
        )

    if record.lba not in table._chains:
        return BackfillResult(
            record_id=rid,
            status="refused",
            reason="unmapped_logical",
            detail=f"block {record.lba} has no location mapping",
        )

    chain_gen = table.chain_generation(record.lba)
    if record.generation < chain_gen:
        return BackfillResult(
            record_id=rid,
            status="refused",
            reason="chain_stale",
            detail=(
                f"record captured at generation {record.generation} but block "
                f"{record.lba} chain is now generation {chain_gen}"
            ),
        )

    current = table.chain(record.lba)
    if _expand(current) != record.physical_map():
        return BackfillResult(
            record_id=rid,
            status="refused",
            reason="chain_mismatch",
            detail="record chain disagrees with the live chain",
        )

    gap_list = _default_gaps(record) if gaps is None else _as_gaps(
        gaps, record.lba, record.lba_end
    )
    if not gap_list:
        return BackfillResult(
            record_id=rid, status="refused", reason="no_gaps", detail="nothing to backfill"
        )

    # Per-LBA view of the live chain.
    layout: dict[int, tuple[int, int | None]] = {}
    for seg in current:
        for offset in range(seg.nblocks):
            layout[seg.lba + offset] = (seg.pba + offset, seg.patched_by)

    patched: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    slots: list[dict[str, Any]] = []
    free_before = area.free_blocks()

    # Plan every allocation against a simulated free list; commit only if the
    # whole record fits, so a refused backfill never half-applies.
    simulated = area.free_extents()
    next_slot = table._next_slot

    for gap in gap_list:
        lba = gap.start
        while lba < gap.end:
            pba, source = layout[lba]
            if source is not None:
                stop = lba + 1
                while stop < gap.end and layout[stop][1] == source:
                    stop += 1
                kept.append(
                    {
                        "lba": lba,
                        "nblocks": stop - lba,
                        "pba": pba,
                        "patched_by": source,
                        "source": table._patch_sources.get(source),
                        "reason": "already_patched",
                    }
                )
                lba = stop
                continue

            stop = lba + 1
            while stop < gap.end and layout[stop][1] is None:
                stop += 1
            length = stop - lba

            try:
                pieces, simulated = _take(simulated, length)
            except ValueError as exc:
                return BackfillResult(
                    record_id=rid,
                    status="refused",
                    reason="insufficient_patch_space",
                    detail=str(exc),
                    free_before=free_before,
                    free_after=area.free_blocks(),
                )

            cursor = lba
            for piece_pba, piece_len in pieces:
                slots.append(
                    {"slot_id": next_slot, "pba": piece_pba, "nblocks": piece_len}
                )
                patched.append(
                    {
                        "lba": cursor,
                        "nblocks": piece_len,
                        "pba": piece_pba,
                        "slot_id": next_slot,
                        "source": rid,
                    }
                )
                for offset in range(piece_len):
                    layout[cursor + offset] = (piece_pba + offset, next_slot)
                cursor += piece_len
                next_slot += 1
            lba = stop

    # -- commit ----------------------------------------------------------
    area.commit(simulated)
    table._next_slot = next_slot
    for slot in slots:
        table._patch_sources[slot["slot_id"]] = rid

    rebuilt = _rle_segments(layout, record.lba, record.lba_end)
    table._generation += 1
    table._chains[record.lba] = rebuilt
    table._chain_generation[record.lba] = table._generation
    table._health[record.lba] = SUSPECT
    table._defects.pop(record.lba, None)
    table._pending[record.lba] = "backfilled_patch_pending_check"
    table._applied_backfills.add(rid)

    result = BackfillResult(
        record_id=rid,
        status="applied",
        reason="patched",
        detail=f"patched {len(patched)} run(s), kept {len(kept)} already-patched run(s)",
        patched=patched,
        kept=kept,
        slots=slots,
        free_before=free_before,
        free_after=area.free_blocks(),
    )
    table._log.append(
        {
            "op": "backfill",
            "record_id": rid,
            "lba": record.lba,
            "generation": table._generation,
            "patched": [dict(p) for p in patched],
            "kept": [dict(k) for k in kept],
            "slots": [dict(s) for s in slots],
        }
    )
    return result


def _rle_segments(
    layout: Mapping[int, tuple[int, int | None]], start: int, end: int
) -> list[MappedSegment]:
    segments: list[MappedSegment] = []
    lba = start
    while lba < end:
        pba, source = layout[lba]
        stop = lba + 1
        while stop < end:
            next_pba, next_source = layout[stop]
            if next_source != source or next_pba != pba + (stop - lba):
                break
            stop += 1
        segments.append(MappedSegment(lba, pba, stop - lba, source))
        lba = stop
    return segments


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def apply_record(
    table: LocationTable,
    record: ChecksumRecord | SkipReceipt,
    heads: Sequence[ReadHead] = (),
    access: Sequence[AccessCheck] = (),
) -> tuple[ObservationResult | SkipResult, str]:
    """Apply either record kind; returns ``(result, kind)``."""

    if isinstance(record, ChecksumRecord):
        return apply_observation(table, record, heads, access), "checksum"
    if isinstance(record, SkipReceipt):
        return apply_skip(table, record, heads), "skip"
    raise TypeError("record must be a ChecksumRecord or a SkipReceipt")


def apply_stream(
    table: LocationTable,
    records: Iterable[ChecksumRecord | SkipReceipt],
    heads: Sequence[ReadHead] = (),
    access: Sequence[AccessCheck] = (),
) -> dict[str, Any]:
    """Apply a mixed, interleaved stream of records in delivery order."""

    if not isinstance(table, LocationTable):
        raise TypeError("table must be a LocationTable")
    applied: list[dict[str, Any]] = []
    for record in records:
        result, kind = apply_record(table, record, heads, access)
        entry = result.to_dict()
        entry["kind"] = kind
        applied.append(entry)
    return {"records": applied, "needs_review": needs_review(table)}


# ---------------------------------------------------------------------------
# Review report
# ---------------------------------------------------------------------------


def needs_review(table: LocationTable) -> list[dict[str, Any]]:
    """Logical blocks whose health is not currently proven.

    A block is listed when any of these hold:

    * it is mapped but not ``verified`` (suspect content, defects pending),
    * its chain generation moved past the last successful verification,
    * a checksum or skip record was refused/pending against it.
    """

    if not isinstance(table, LocationTable):
        raise TypeError("table must be a LocationTable")

    rows: list[dict[str, Any]] = []
    for lba in sorted(table._chains):
        reasons: list[str] = []
        if table.health(lba) != VERIFIED:
            reasons.append("health_" + table.health(lba))
        if table.verified_at(lba) < table.chain_generation(lba):
            reasons.append("mapping_changed_since_verification")
        windows = table.defect_windows(lba)
        if windows:
            reasons.append("unproven_windows")
        pending = table.pending_reason(lba)
        if pending:
            reasons.append("pending:" + pending)
        if not reasons:
            continue
        rows.append(
            {
                "lba": lba,
                "health": table.health(lba),
                "chain_generation": table.chain_generation(lba),
                "verified_at": table.verified_at(lba),
                "reasons": reasons,
                "defect_windows": [
                    {"pba": iv.start, "nblocks": len(iv)} for iv in windows
                ],
                "chain": [seg.to_dict() for seg in table.chain(lba)],
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Demo: a late old checksum spanning two segments
# ---------------------------------------------------------------------------


def run_demo() -> dict[str, Any]:
    """Replay the interleaved-record scenario and return a JSON-ready report.

    Block 100 owns six blocks split over two physical segments: A at PBA
    1000..1003 and B at PBA 1003..1006.  A checksum is captured at generation
    1 reading only sector 1002 of A and 1005 of B (it jumped 1003..1004).  The
    mapping then moves segment B to PBA 1010..1013, so the old checksum is
    late.  It is delivered anyway, after a forward-skip receipt for the
    jumped window.
    """

    table = LocationTable()
    heads = [ReadHead("head-a", frontier=2000, band=BAND_A)]

    table.map_chain(
        100,
        [
            MappedSegment(lba=100, pba=1000, nblocks=3),
            MappedSegment(lba=103, pba=1003, nblocks=3),
        ],
    )
    gen_a = table.chain_generation(100)

    late = ChecksumRecord(
        lba=100,
        nblocks=6,
        generation=gen_a,
        chain=((100, 1000, 3), (103, 1003, 3)),
        read_sectors=(Interval(1002, 1003), Interval(1005, 1006)),
        heads=("head-a",),
        digest="old-checksum-spanning-two-segments",
        label="late-old-checksum",
    )

    # The live mapping moves segment B before the old checksum is delivered.
    table.map_chain(
        100,
        [
            MappedSegment(lba=100, pba=1000, nblocks=3),
            MappedSegment(lba=103, pba=1010, nblocks=3),
        ],
    )

    skip = SkipReceipt(
        start=1003,
        resume=1005,
        head_id="head-a",
        generation=table.generation,
        digest="skip-during-read",
    )

    report = apply_stream(table, [skip, late], heads)
    report["block_health"] = table.health(100)
    report["block_chain"] = [seg.to_dict() for seg in table.chain(100)]
    report["late_record"] = late.to_dict()
    report["still_needs_review"] = [row["lba"] for row in report["needs_review"]]
    return report
