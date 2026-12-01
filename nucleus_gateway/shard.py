"""Local shard simulator implementing the on-wire paging contract.

A shard owns a disjoint set of token ids.  For the current vocabulary version it
publishes:

* ``shard_weight`` -- the exact sum of every weight on the shard, including
  zero-weight entries (they add nothing, but they still count as entries);
* a *page* of its local listing ordered by weight descending, token id
  ascending;
* for everything not returned yet, the largest weight and the smallest token
  id carrying that weight.  Zero-weight entries are included in that bound,
  which is what makes the coordinator's stopping rule sound at a nucleus
  threshold falling between tied weights;
* ``has_more`` and ``total_entries`` so the coordinator can tell when a shard
  has been read to the end.

The simulator also models the two failures the coordinator must survive:
transient transport errors (retry the same offset) and a vocabulary version
bump (discard the mixed snapshot and start over).
"""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable, Iterator, Mapping

from .types import (
    InvalidRequestError,
    Page,
    PageEntry,
    ProtocolError,
    TransientShardError,
    as_fraction,
)


class StaleVersionError(ProtocolError):
    """The caller asked for a version the shard does not currently serve."""

    def __init__(self, shard_id: str, requested: int, current: int) -> None:
        self.shard_id = shard_id
        self.requested = requested
        self.current = current
        super().__init__(
            f"{shard_id}: requested version {requested}, current version is {current}"
        )


class OutOfRangeError(ProtocolError):
    """The requested offset lies past the shard's listing."""


def _to_entries(
    entries: Mapping[int, object] | Iterable[tuple[int, object]]
) -> tuple[PageEntry, ...]:
    items = list(entries.items() if isinstance(entries, Mapping) else entries)
    converted: list[PageEntry] = []
    seen: set[int] = set()
    for token, weight in items:
        if not isinstance(token, int) or isinstance(token, bool):
            raise TypeError(f"token id {token!r} must be an int")
        if token in seen:
            raise InvalidRequestError(f"duplicate token id {token} in one shard")
        seen.add(token)
        converted.append(
            PageEntry(token, as_fraction(weight, field=f"weight[{token}]"))
        )
    converted.sort(key=lambda entry: entry.sort_key)
    return tuple(converted)


class Shard:
    """One vocabulary shard with a versioned, pageable listing.

    ``entries`` maps token id to a non-negative exact rational weight.  The
    listing is kept sorted by ``(weight DESC, token ASC)``; page offsets index
    into that listing, not into token-id space.
    """

    def __init__(
        self,
        shard_id: str,
        entries: Mapping[int, object] | Iterable[tuple[int, object]] | None = None,
        *,
        version: int = 1,
    ) -> None:
        if not isinstance(shard_id, str) or not shard_id:
            raise TypeError("shard_id must be a non-empty str")
        if not isinstance(version, int) or isinstance(version, bool) or version < 0:
            raise InvalidRequestError("version must be a non-negative int")
        self.shard_id = shard_id
        self.version = version
        self.entries: tuple[PageEntry, ...] = _to_entries(entries or {})
        self._failures: list[list[object]] = []
        self.served_pages = 0
        self.served_offsets: list[int] = []
        self.served_versions: list[int] = []

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Shard({self.shard_id!r}, version={self.version}, "
            f"entries={len(self.entries)})"
        )

    # -- vocabulary ---------------------------------------------------
    def publish(
        self,
        entries: Mapping[int, object] | Iterable[tuple[int, object]] | None = None,
        *,
        version: int | None = None,
    ) -> None:
        """Replace this shard's listing with a new vocabulary version.

        Passing ``entries=None`` keeps the same weights and only bumps the
        version, which is what a metadata-only vocabulary refresh looks like.
        """

        if entries is not None:
            self.entries = _to_entries(entries)
        if version is None:
            self.version += 1
        else:
            if not isinstance(version, int) or isinstance(version, bool) or version < 0:
                raise InvalidRequestError("version must be a non-negative int")
            self.version = version

    @property
    def tokens(self) -> frozenset[int]:
        return frozenset(entry.token_id for entry in self.entries)

    @property
    def shard_weight(self) -> Fraction:
        return sum((entry.weight for entry in self.entries), Fraction(0))

    @property
    def total_entries(self) -> int:
        return len(self.entries)

    # -- fault injection ----------------------------------------------
    def fail_next(
        self,
        times: int = 1,
        *,
        offset: int | None = None,
        message: str = "injected",
    ) -> None:
        """Arm ``times`` transient failures for upcoming fetches.

        With ``offset`` set only fetches at that exact offset fail, which is
        how the "ambiguous delivery / lost response" retry case is built.
        """

        if not isinstance(times, int) or isinstance(times, bool) or times < 1:
            raise InvalidRequestError("times must be a positive int")
        self._failures.append([offset, times, message])

    def pending_failures(self) -> int:
        return sum(int(remaining) for _, remaining, _ in self._failures)

    def _maybe_fail(self, offset: int) -> None:
        for item in self._failures:
            wanted, remaining, message = item
            if remaining <= 0:  # type: ignore[operator]
                continue
            if wanted is not None and wanted != offset:
                continue
            item[1] = remaining - 1  # type: ignore[operator]
            raise TransientShardError(self.shard_id, f"{message} at offset {offset}")

    # -- paging -------------------------------------------------------
    def page(self, offset: int, limit: int, version: int | None = None) -> Page:
        """Serve one page of the local listing.

        A caller may pin ``version``.  Asking for an older version raises
        :class:`StaleVersionError` instead of silently returning new data,
        which is what stops a coordinator from stitching two snapshots.
        """

        self._maybe_fail(offset)
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise InvalidRequestError("offset must be a non-negative int")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise InvalidRequestError("limit must be a positive int")
        if version is not None and version != self.version:
            raise StaleVersionError(self.shard_id, version, self.version)
        if offset > self.total_entries:
            raise OutOfRangeError(
                f"{self.shard_id}: offset {offset} past {self.total_entries} entries"
            )

        window = self.entries[offset : offset + limit]
        rest = self.entries[offset + len(window) :]
        if rest:
            head = rest[0]
            bound_weight, bound_token = head.weight, head.token_id
        else:
            bound_weight, bound_token = Fraction(0), None

        self.served_pages += 1
        self.served_offsets.append(offset)
        self.served_versions.append(self.version)
        return Page(
            shard_id=self.shard_id,
            version=self.version,
            offset=offset,
            entries=tuple(window),
            total_entries=self.total_entries,
            shard_weight=self.shard_weight,
            returned_weight=sum((entry.weight for entry in window), Fraction(0)),
            bound_weight=bound_weight,
            bound_token=bound_token,
            has_more=bool(rest),
        )


class ShardTable:
    """A collection of shards addressed by id.

    Construction enforces the routing invariant: every token id belongs to at
    most one shard, and at least one shard exists.
    """

    def __init__(self, shards: Iterable[Shard]) -> None:
        self._shards: dict[str, Shard] = {}
        for shard in shards:
            if not isinstance(shard, Shard):
                raise TypeError("ShardTable accepts Shard instances")
            if shard.shard_id in self._shards:
                raise InvalidRequestError(f"duplicate shard id {shard.shard_id!r}")
            self._shards[shard.shard_id] = shard
        if not self._shards:
            raise InvalidRequestError("at least one shard is required")
        owners: dict[int, str] = {}
        for shard in self._shards.values():
            for token in shard.tokens:
                if token in owners:
                    raise InvalidRequestError(
                        f"token {token} appears in both {owners[token]} and {shard.shard_id}"
                    )
                owners[token] = shard.shard_id
        self._owners = owners

    def __iter__(self) -> Iterator[Shard]:
        return iter(self._shards.values())

    def __len__(self) -> int:
        return len(self._shards)

    def __getitem__(self, shard_id: str) -> Shard:
        return self._shards[shard_id]

    def get(self, shard_id: str) -> Shard | None:
        return self._shards.get(shard_id)

    @property
    def shard_ids(self) -> tuple[str, ...]:
        return tuple(self._shards)

    def owner_of(self, token_id: int) -> str | None:
        return self._owners.get(token_id)

    def fetch(
        self, shard_id: str, offset: int, limit: int, version: int | None = None
    ) -> Page:
        shard = self._shards.get(shard_id)
        if shard is None:
            raise ProtocolError(f"unknown shard {shard_id!r}")
        return shard.page(offset, limit, version)

    def pending_failures(self) -> dict[str, int]:
        return {
            shard.shard_id: shard.pending_failures()
            for shard in self._shards.values()
            if shard.pending_failures()
        }
