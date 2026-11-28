"""Versioned store: batches, dictionary epochs, merge and reclamation.

Versioning model
----------------
The store has a monotonically increasing ``version``.  Every append, delete
and every single-batch rewrite during a merge bumps the version.  Each batch
keeps a chain of *dictionary epochs*; epoch ``i`` is valid for reader
versions in ``[from_version_i, from_version_{i+1})``.  A reader (cursor)
pins the store version at open time and resolves, per batch, the epoch
visible at that version.  This is what lets old readers keep old code
meanings while late readers see the merged, global codes.

Reclamation
-----------
``Store.reclaim()`` retires exactly those epochs that satisfy the
reclamation theorem (see README.md): the epoch has been superseded, no
registered reader can still resolve it, and no code borrowed from it is
still undecoded.
"""
from __future__ import annotations

import itertools

from .dictionaries import GlobalDictionary, LocalDictionary

__all__ = ["MergeInterrupted", "BatchEpoch", "Batch", "Store"]


class MergeInterrupted(Exception):
    """Raised when a merge is interrupted partway (simulated crash).

    ``rewritten`` lists the batch ids that were already switched to the new
    global dictionary before the interruption; the remaining batches still
    use their local dictionaries.  The store stays fully consistent in this
    mixed state and a later ``merge()`` call finishes the job.
    """

    def __init__(self, rewritten):
        self.rewritten = list(rewritten)
        super().__init__(f"merge interrupted after rewriting batches {self.rewritten}")


class BatchEpoch:
    """One dictionary epoch of a batch: codes valid from ``from_version``."""

    _ids = itertools.count()
    __slots__ = ("epoch_id", "dictionary", "codes", "from_version", "borrowed", "alive")

    def __init__(self, dictionary, codes, from_version: int):
        self.epoch_id = next(BatchEpoch._ids)
        self.dictionary = dictionary
        self.codes = list(codes)
        self.from_version = from_version
        self.borrowed = 0       # number of lent-out, not-yet-resolved codes
        self.alive = True       # False once retired by Store.reclaim()

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return (
            f"BatchEpoch(id={self.epoch_id}, from=v{self.from_version}, "
            f"dict={type(self.dictionary).__name__}, borrowed={self.borrowed})"
        )


class Batch:
    """A row group: epoch chain plus versioned deletion positions."""

    def __init__(self, batch_id: int, codes, dictionary, from_version: int):
        self.batch_id = batch_id
        self.epochs = [BatchEpoch(dictionary, codes, from_version)]
        self.deletes: list[tuple[int, tuple[int, ...]]] = []  # (version, positions)

    def current(self) -> BatchEpoch:
        return self.epochs[-1]

    def epoch_at(self, version: int) -> BatchEpoch:
        """Latest epoch whose ``from_version`` <= *version*."""
        for e in reversed(self.epochs):
            if e.from_version <= version:
                return e
        raise LookupError(f"no epoch of batch {self.batch_id} visible at v{version}")

    def deleted_at(self, version: int) -> set[int]:
        """Positions deleted at or before *version*."""
        out: set[int] = set()
        for v, positions in self.deletes:
            if v <= version:
                out.update(positions)
        return out

    @property
    def row_count(self) -> int:
        return len(self.current().codes)


class Store:
    """The columnar store: batches, versions, readers, merge, reclamation."""

    def __init__(self):
        self.version = 0
        self.batches: list[Batch] = []
        self.readers: dict[int, int] = {}   # reader_id -> pinned version
        self._reader_ids = itertools.count()
        self.events: list[tuple] = []       # replay log, see _log
        self.reclaimed: list[int] = []      # epoch ids retired by reclaim()

    # ------------------------------------------------------------------ log
    def _log(self, *event) -> None:
        self.events.append(event)

    # -------------------------------------------------------------- mutation
    def append_batch(self, values) -> int:
        """Append a batch of raw values; returns the new batch id.

        Values are encoded with a fresh local dictionary (encounter order).
        """
        d = LocalDictionary()
        codes = [d.encode(v) for v in values]
        self.version += 1
        b = Batch(len(self.batches), codes, d, self.version)
        self.batches.append(b)
        self._log("append", b.batch_id, self.version)
        return b.batch_id

    def delete(self, batch_id: int, positions) -> None:
        """Record deleted row positions; visible to readers opened later."""
        self.version += 1
        self.batches[batch_id].deletes.append((self.version, tuple(positions)))
        self._log("delete", batch_id, tuple(sorted(positions)), self.version)

    def merge(self, fail_after: int | None = None) -> list[int]:
        """Rewrite batch dictionaries into one global dictionary.

        The global dictionary is built from the decoded values of the
        current (reader-visible) epochs, so every logical value gets exactly
        one code, ordered by the decoded value.  Batches are rewritten one
        at a time, each rewrite bumping the store version; a reader opening
        between two rewrites sees a consistent prefix of the merge.

        ``fail_after`` simulates a crash/interruption: after that many batch
        rewrites, :class:`MergeInterrupted` is raised and the remaining
        batches keep their local dictionaries.
        """
        values = []
        for b in self.batches:
            values.extend(b.current().dictionary.values)
        g = GlobalDictionary(values)
        rewritten: list[int] = []
        for b in self.batches:
            cur = b.current()
            if isinstance(cur.dictionary, GlobalDictionary) and cur.dictionary.values == g.values:
                continue  # already encoded by an equivalent global dictionary
            new_codes = [g.encode(cur.dictionary.decode(c)) for c in cur.codes]
            self.version += 1
            b.epochs.append(BatchEpoch(g, new_codes, self.version))
            rewritten.append(b.batch_id)
            self._log("merge-batch", b.batch_id, self.version)
            if fail_after is not None and len(rewritten) >= fail_after:
                self._log("merge-interrupted", self.version)
                raise MergeInterrupted(rewritten)
        self._log("merge-done", tuple(rewritten), self.version)
        return rewritten

    # -------------------------------------------------------------- readers
    def _register_reader(self, version: int) -> int:
        rid = next(self._reader_ids)
        self.readers[rid] = version
        return rid

    def _unregister_reader(self, rid: int) -> None:
        self.readers.pop(rid, None)

    def open_cursor(self):
        """Open a cursor pinned at the current store version."""
        from .cursor import Cursor

        return Cursor(self)

    # ---------------------------------------------------------- reclamation
    def can_reclaim(self, batch_id: int, epoch_index: int) -> bool:
        """True iff the epoch is provably dead (see README theorem).

        An epoch is reclaimable iff all of the following hold:

        1. it has been superseded by a later epoch of the same batch
           (the current epoch is never reclaimable);
        2. every registered reader has a version >= the next epoch's
           ``from_version`` (no reader can still resolve this epoch);
        3. ``borrowed == 0`` (no lent-out code of this epoch is still
           undecoded/unreleased).
        """
        b = self.batches[batch_id]
        if epoch_index >= len(b.epochs) - 1:
            return False
        e = b.epochs[epoch_index]
        nxt = b.epochs[epoch_index + 1]
        if e.borrowed > 0:
            return False
        return all(v >= nxt.from_version for v in self.readers.values())

    def reclaim(self) -> list[tuple[int, int]]:
        """Retire every provably dead epoch; returns (batch_id, epoch_id) pairs."""
        freed: list[tuple[int, int]] = []
        for b in self.batches:
            i = 0
            while i < len(b.epochs) - 1:
                if self.can_reclaim(b.batch_id, i):
                    e = b.epochs.pop(i)
                    e.alive = False
                    self.reclaimed.append(e.epoch_id)
                    freed.append((b.batch_id, e.epoch_id))
                    self._log("reclaim", b.batch_id, e.epoch_id)
                else:
                    i += 1
        return freed
