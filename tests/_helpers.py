"""Shared test helpers.

The replay oracle below is deliberately written from the protocol contract
only (page contents, ``has_more``/``total_entries`` and the unread bound).  It
does not reuse any coordinator code, so it can independently answer the
question "after which page did the shortest prefix become provably complete?".
"""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable, Sequence

from nucleus_gateway import Page, Shard


class RecordingFetch:
    """Fetch wrapper that records every page handed to the coordinator."""

    def __init__(self, table) -> None:
        self.table = table
        self.pages: list[Page] = []
        self.calls: list[tuple[str, int, int, int | None]] = []

    def __call__(self, shard_id: str, offset: int, limit: int, version: int | None) -> Page:
        self.calls.append((shard_id, offset, limit, version))
        page = self.table.fetch(shard_id, offset, limit, version)
        self.pages.append(page)
        return page


class ReplayModel:
    """Independent model of "what could the coordinator prove so far?"."""

    def __init__(self, shard_ids: Sequence[str]) -> None:
        self.shard_ids = list(shard_ids)
        self.total_entries: dict[str, int | None] = {sid: None for sid in self.shard_ids}
        self.bound: dict[str, tuple[Fraction, int] | None] = {sid: None for sid in self.shard_ids}
        self.entries: list[tuple[Fraction, int, Fraction]] = []
        self.tokens: set[int] = set()

    def feed(self, page: Page) -> None:
        for entry in page.entries:
            if entry.token_id in self.tokens:
                raise AssertionError(f"token {entry.token_id} delivered twice")
            self.tokens.add(entry.token_id)
            self.entries.append(((-entry.weight, entry.token_id), entry.token_id, entry.weight))
        self.total_entries[page.shard_id] = page.total_entries
        if page.has_more:
            assert page.bound_token is not None
            self.bound[page.shard_id] = (-page.bound_weight, page.bound_token)
        else:
            self.bound[page.shard_id] = None

    def fully_seeded(self) -> bool:
        return all(value is not None for value in self.total_entries.values())

    def cutoff(self):
        keys = [key for key in self.bound.values() if key is not None]
        return min(keys) if keys else None

    def safe_sum(self) -> Fraction:
        cutoff = self.cutoff()
        total = Fraction(0)
        for key, _, weight in self.entries:
            if cutoff is None or key < cutoff:
                total += weight
        return total

    def prefix(self, threshold: Fraction) -> list[tuple[int, Fraction]]:
        cutoff = self.cutoff()
        ordered = sorted(
            (key, token, weight) for key, token, weight in self.entries
            if cutoff is None or key < cutoff
        )
        chosen: list[tuple[int, Fraction]] = []
        cumulative = Fraction(0)
        for _, token, weight in ordered:
            chosen.append((token, weight))
            cumulative += weight
            if cumulative >= threshold:
                break
        return chosen


def first_provable_page(
    pages: Iterable[Page], shard_ids: Sequence[str], threshold: Fraction
) -> int | None:
    """Index of the first page after which the prefix is provably complete."""

    model = ReplayModel(shard_ids)
    for index, page in enumerate(pages):
        model.feed(page)
        if model.fully_seeded() and model.safe_sum() >= threshold:
            return index
    return None


def make_shards(spec: dict[str, dict[int, object]], *, version: int = 1):
    """Build Shards from ``{shard_id: {token: weight}}`` keeping insertion order."""

    return [Shard(sid, entries, version=version) for sid, entries in spec.items()]


def total_weight(spec: dict[str, dict[int, object]]) -> Fraction:
    return sum(
        (Fraction(str(weight)) for shard in spec.values() for weight in shard.values()),
        Fraction(0),
    )


def flatten(spec: dict[str, dict[int, object]]) -> dict[int, object]:
    out: dict[int, object] = {}
    for shard in spec.values():
        out.update(shard)
    return out
