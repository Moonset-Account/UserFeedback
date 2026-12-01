"""Cell state and construction of per-bucket fixed-size cell tables."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable

from .config import ReconcileConfig
from .digest import ListDigest
from .errors import ReconcileError
from .hashing import MASK64


def validate_message_id(id_value: int, config: ReconcileConfig) -> int:
    if isinstance(id_value, bool) or not isinstance(id_value, int):
        raise ReconcileError(f"message id must be an int, got {type(id_value)!r}")
    if id_value < 0 or id_value > config.mask:
        raise ReconcileError(f"message id {id_value} outside id_bits={config.id_bits}")
    return id_value


def group_candidates(
    candidates: Iterable[int], config: ReconcileConfig
) -> list[list[int]]:
    """Partition the round's finite candidate set into sorted per-bucket lists."""
    groups: list[list[int]] = [[] for _ in range(config.num_buckets)]
    for raw in candidates:
        x = validate_message_id(raw, config)
        b = config.bucket_rule.bucket_for(x)
        if not 0 <= b < config.num_buckets:  # pragma: no cover - rule contract
            raise ReconcileError(f"bucket rule returned out-of-range bucket {b}")
        groups[b].append(x)
    for group in groups:
        group.sort()
    return groups


@dataclass
class Cell:
    """One table cell: signed count, XOR of ids, XOR of independent checks."""

    count: int = 0
    id_xor: int = 0
    check_xor: int = 0

    def add(self, id_value: int, check_value: int, mask: int = MASK64) -> None:
        self.count += 1
        self.id_xor ^= int(id_value) & mask
        self.check_xor ^= int(check_value) & mask

    def to_dict(self) -> dict:
        return {
            "count": int(self.count),
            "id_xor": int(self.id_xor),
            "check_xor": int(self.check_xor),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Cell":
        return cls(
            count=int(data["count"]),
            id_xor=int(data["id_xor"]),
            check_xor=int(data["check_xor"]),
        )

    def as_tuple(self) -> tuple[int, int, int]:
        return (self.count, self.id_xor, self.check_xor)


@dataclass
class DeltaCell:
    """A cell of the subtracted digest (local minus peer).

    For an id whose net direction is ``side`` (``+1`` = local-only, ``-1`` =
    peer-only), its contribution to the delta cell is count ``side``,
    id-XOR ``id`` and check-XOR ``check``.
    """

    count: int
    id_xor: int
    check_xor: int

    def apply_item(
        self,
        id_value: int,
        check_value: int,
        side: int,
        mask: int = MASK64,
    ) -> None:
        """Deduct a peeled item's contribution from this delta cell."""
        if side not in (1, -1):
            raise ReconcileError(f"peel side must be +1 or -1, got {side!r}")
        self.count -= int(side)
        self.id_xor ^= int(id_value) & mask
        self.check_xor ^= int(check_value) & mask

    def is_zero(self) -> bool:
        return self.count == 0 and self.id_xor == 0 and self.check_xor == 0

    def to_cell(self) -> Cell:
        return Cell(self.count, self.id_xor, self.check_xor)


@dataclass
class BucketTable:
    """The fixed-size cell table plus list digest for one bucket."""

    bucket: int
    cells: list[Cell] = field(default_factory=list)
    list_digest: ListDigest | None = None


CheckFn = Callable[[int], int]


def build_bucket_table(
    *,
    round_id: str,
    bucket: int,
    candidates_in_bucket: list[int],
    confirmed_ids: Iterable[int],
    config: ReconcileConfig,
    check_fn: CheckFn | None = None,
) -> BucketTable:
    """Build one bucket's summary table from a broker's confirmed id set.

    Each distinct id is written to exactly the three cells returned by the
    shared mapping; duplicate ids in the input are collapsed (the confirmed
    set is a set of distinct message numbers).
    """
    check = check_fn or (lambda x: config.check_value(x))
    cells = [Cell() for _ in range(config.cells_per_bucket)]

    distinct = set()
    for raw in confirmed_ids:
        x = validate_message_id(raw, config)
        distinct.add(x)

    # Route confirmed ids to this bucket (the builder accepts a full set too).
    in_bucket = {
        x for x in distinct if config.bucket_rule.bucket_for(x) == bucket
    }
    for x in sorted(in_bucket):
        mapped = config.cell_mapping.cells_for(bucket, x)
        check_value = check(x)
        for cell_index in mapped:
            cells[cell_index].add(x, check_value, config.mask)

    list_digest = ListDigest.of_ids(round_id, bucket, candidates_in_bucket, in_bucket)
    return BucketTable(bucket=bucket, cells=cells, list_digest=list_digest)


def build_summary(
    *,
    round_id: str,
    candidates: Iterable[int],
    confirmed: Iterable[int],
    config: ReconcileConfig,
    check_fn: CheckFn | None = None,
):
    """Build the complete fixed-size :class:`~set_reconcile.messages.SummaryMessage`."""
    from .messages import BucketSummary, SummaryMessage

    candidate_groups = group_candidates(candidates, config)
    confirmed_set = {validate_message_id(x, config) for x in confirmed}

    buckets: list[BucketSummary] = []
    for bucket in range(config.num_buckets):
        table = build_bucket_table(
            round_id=round_id,
            bucket=bucket,
            candidates_in_bucket=candidate_groups[bucket],
            confirmed_ids=confirmed_set,
            config=config,
            check_fn=check_fn,
        )
        buckets.append(
            BucketSummary(
                bucket=bucket,
                cells=table.cells,
                list_digest=table.list_digest,  # type: ignore[arg-type]
            )
        )

    return SummaryMessage(
        round_id=round_id,
        config_fingerprint=config.fingerprint(),
        cells_per_bucket=config.cells_per_bucket,
        buckets=buckets,
    )
