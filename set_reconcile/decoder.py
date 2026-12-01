"""Cell subtraction, peeling decoder, provisional bookkeeping and review.

The decoder works on the *delta* table ``local_summary - peer_summary``.
A cell is peelable only when all of the following hold:

1. its signed count is exactly ``+1`` or ``-1``;
2. the value carried by ``id_xor`` is a known candidate id of this bucket;
3. the peel cell is one of that id's three mapped cells;
4. the cell's ``check_xor`` equals the independent check value of that id.

The peeled id is entered into a :class:`ProvisionalBook` keyed by id, so an id
that surfaces from more than one cell is recorded exactly once (a conflicting
direction is a protocol/decoding failure that forces the detail fallback).
After a peel the id's contribution is deducted from all three mapped delta
cells and the scan restarts.  When no cell is peelable the bucket is either
fully zero (decoded) or stalled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .celltable import DeltaCell
from .config import ReconcileConfig
from .digest import ListDigest
from .errors import ProvisionalConflict, ReconcileError

# Bucket decode / review statuses.
DECODED_ZERO = "decoded_zero"
DECODE_STALLED = "stalled"
DECODE_CONFLICT = "conflict"

REVIEW_OK = "ok"
REVIEW_MISMATCH = "digest_mismatch"


@dataclass
class ProvisionalEntry:
    id: int
    side: int  # +1: local-only (delta count contribution +1); -1: peer-only
    source_cell: int
    sources: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.side not in (1, -1):
            raise ReconcileError(f"provisional side must be +/-1, got {self.side}")


class ProvisionalBook:
    """One provisional record per distinct id.

    The same id may be observed from different cells (it is written to three
    cells); this book collapses those appearances into one record and keeps an
    audit trail of duplicate appearances.
    """

    def __init__(self) -> None:
        self.entries: dict[int, ProvisionalEntry] = {}
        self.duplicate_appearances: list[tuple[int, int, int]] = []

    def record(
        self, id_value: int, side: int, cell: int
    ) -> tuple[ProvisionalEntry, bool]:
        """Record a peeled appearance. Returns ``(entry, created)``."""
        if id_value in self.entries:
            entry = self.entries[id_value]
            self.duplicate_appearances.append((id_value, cell, side))
            if entry.side != side:
                raise ProvisionalConflict(
                    f"id {id_value} provisionally recorded with conflicting "
                    f"directions {entry.side} and {side}"
                )
            if cell not in entry.sources:
                entry.sources.append(cell)
            return entry, False
        entry = ProvisionalEntry(id=id_value, side=side, source_cell=cell, sources=[cell])
        self.entries[id_value] = entry
        return entry, True

    def as_sides(self) -> dict[int, int]:
        return {id_value: entry.side for id_value, entry in self.entries.items()}

    def __len__(self) -> int:
        return len(self.entries)

    def __contains__(self, id_value: object) -> bool:
        return id_value in self.entries


@dataclass
class PeelStep:
    id: int
    side: int
    cell: int
    duplicate: bool = False


@dataclass
class BucketDecodeResult:
    bucket: int
    status: str
    provisional: dict[int, int]
    steps: list[PeelStep]
    residual: list[DeltaCell]
    duplicate_appearances: list[tuple[int, int, int]]
    reason: str | None = None

    @property
    def decoded_zero(self) -> bool:
        return self.status == DECODED_ZERO


def subtract_cells(
    local_cells: list, peer_cells: list
) -> list[DeltaCell]:
    """Component-wise subtraction of two same-size cell tables."""
    if len(local_cells) != len(peer_cells):
        raise ReconcileError(
            f"cell table size mismatch: {len(local_cells)} vs {len(peer_cells)}"
        )
    return [
        DeltaCell(
            count=lc.count - pc.count,
            id_xor=lc.id_xor ^ pc.id_xor,
            check_xor=lc.check_xor ^ pc.check_xor,
        )
        for lc, pc in zip(local_cells, peer_cells)
    ]


CheckFn = Callable[[int], int]


def decode_bucket(
    *,
    bucket: int,
    delta: list[DeltaCell],
    candidates_in_bucket: list[int],
    config: ReconcileConfig,
    check_fn: CheckFn | None = None,
    book: ProvisionalBook | None = None,
) -> BucketDecodeResult:
    """Peel all peelable differences from one bucket's delta table.

    The ``delta`` list is mutated in place (impacts are deducted as peeling
    progresses).
    """
    check = check_fn or (lambda x: config.check_value(x))
    book = book or ProvisionalBook()
    candidate_set = set(candidates_in_bucket)
    steps: list[PeelStep] = []

    while True:
        peeled_this_pass = False
        for cell_index, cell in enumerate(delta):
            if cell.count not in (1, -1):
                continue

            revealed = cell.id_xor & config.mask
            side = cell.count

            # 编号吻合：the XOR field must itself name a candidate of this
            # bucket, and the peel cell must be one of that id's three cells.
            if revealed not in candidate_set:
                continue
            try:
                mapped_cells = config.cell_mapping.cells_for(bucket, revealed)
            except KeyError:
                continue
            if cell_index not in mapped_cells:
                continue

            # 独立校验值吻合。
            if (cell.check_xor & config.mask) != (check(revealed) & config.mask):
                continue

            try:
                _entry, created = book.record(revealed, side, cell_index)
            except ProvisionalConflict as exc:
                return BucketDecodeResult(
                    bucket=bucket,
                    status=DECODE_CONFLICT,
                    provisional=book.as_sides(),
                    steps=steps,
                    residual=list(delta),
                    duplicate_appearances=list(book.duplicate_appearances),
                    reason=str(exc),
                )

            if created:
                # Deduct this difference's impact from all three cells of the
                # id (the peel cell itself returns to zero as well).
                check_value = check(revealed)
                for mapped in mapped_cells:
                    delta[mapped].apply_item(revealed, check_value, side, config.mask)
            # A non-created record is a repeated appearance of an already
            # peeled id; its impact was deducted at the first peel, so we only
            # audit it and must not deduct twice.
            steps.append(
                PeelStep(
                    id=revealed,
                    side=side,
                    cell=cell_index,
                    duplicate=not created,
                )
            )
            peeled_this_pass = True
            break  # restart the scan from cell 0 after each mutation

        if not peeled_this_pass:
            break

    residual_zero = all(cell.is_zero() for cell in delta)
    if residual_zero:
        status = DECODED_ZERO
        reason = None
    else:
        status = DECODE_STALLED
        nonzero = [
            (i, c.count, c.id_xor, c.check_xor)
            for i, c in enumerate(delta)
            if not c.is_zero()
        ]
        reason = (
            f"no cell with count +/-1 and matching id/check; residual cells: {nonzero[:5]}"
        )

    return BucketDecodeResult(
        bucket=bucket,
        status=status,
        provisional=book.as_sides(),
        steps=steps,
        residual=list(delta),
        duplicate_appearances=list(book.duplicate_appearances),
        reason=reason,
    )


@dataclass
class BucketReview:
    bucket: int
    ok: bool
    reason: str | None
    reconstructed: ListDigest
    received: ListDigest


def review_bucket(
    *,
    round_id: str,
    bucket: int,
    candidates_in_bucket: list[int],
    local_ids: set[int] | list[int],
    provisional: dict[int, int],
    received_digest: ListDigest,
) -> BucketReview:
    """Bucket-level review of provisional peeling against the list digest.

    Reconstructs the *peer* bucket list from the local list plus the
    provisional directions and compares the exact candidate-set bit-vector
    with the peer's advertised list digest.  Peeled items stay provisional
    until this check succeeds.
    """
    peer_reconstructed: set[int] = set(local_ids)
    for id_value, side in provisional.items():
        if side == 1:
            # local-only: present locally, absent at peer -> remove locally
            peer_reconstructed.discard(id_value)
        elif side == -1:
            # peer-only: absent locally, present at peer -> add
            peer_reconstructed.add(id_value)
        else:
            raise ReconcileError(f"invalid provisional side {side!r} for id {id_value}")

    reconstructed = ListDigest.of_ids(
        round_id, bucket, candidates_in_bucket, peer_reconstructed
    )

    identity_ok = (
        received_digest.round_id == round_id
        and received_digest.bucket == bucket
        and received_digest.candidate_count == len(candidates_in_bucket)
    )
    ok = identity_ok and reconstructed.matches(received_digest)
    reason = None
    if not identity_ok:
        reason = "received list digest identity (round/bucket/candidate count) mismatch"
    elif not ok:
        reason = (
            f"bucket {bucket} list digest mismatch after peeling: "
            f"reconstructed mask={reconstructed.mask} received mask={received_digest.mask}"
        )
    return BucketReview(
        bucket=bucket,
        ok=ok,
        reason=reason,
        reconstructed=reconstructed,
        received=received_digest,
    )


def exact_bucket_diff(
    local_ids: set[int] | list[int],
    peer_detail_ids: set[int] | list[int],
) -> tuple[set[int], set[int]]:
    """Exact difference for a bucket after a detail response.

    Returns ``(local_only, peer_only)``.
    """
    local = set(local_ids)
    peer = set(peer_detail_ids)
    return set(local - peer), set(peer - local)
