"""Cursor layer: code-first iteration with late decoding.

A cursor pins the store version at open time and iterates the batches that
existed then, skipping rows deleted at or before its version.  ``next()``
returns a :class:`CodeRef` (a borrowed code plus the dictionary epoch it
belongs to); ``decode()`` resolves it later -- possibly after a merge has
installed new codes, possibly even after the cursor was closed.  Borrowed
codes keep their old meaning because the epoch is reference-counted and
cannot be reclaimed while a borrow is outstanding.
"""
from __future__ import annotations

__all__ = ["CodeRef", "Cursor"]


class CodeRef:
    """A borrowed code: (batch, row, code, epoch).  Resolve via Cursor.decode."""

    __slots__ = ("reader_id", "batch_id", "row", "code", "epoch", "resolved")

    def __init__(self, reader_id: int, batch_id: int, row: int, code: int, epoch):
        self.reader_id = reader_id
        self.batch_id = batch_id
        self.row = row
        self.code = code
        self.epoch = epoch
        self.resolved = False

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return (
            f"CodeRef(reader={self.reader_id}, batch={self.batch_id}, "
            f"row={self.row}, code={self.code}, epoch={self.epoch.epoch_id})"
        )


class Cursor:
    """Iterates codes of a store snapshot; decodes on demand."""

    def __init__(self, store):
        self.store = store
        self.version = store.version
        self.reader_id = store._register_reader(self.version)
        self._batch_count = len(store.batches)  # snapshot: later appends invisible
        self._b = 0
        self._r = 0
        self._epoch = None
        self._deleted: frozenset[int] = frozenset()
        self._closed = False
        self._outstanding = 0
        store._log("open", self.reader_id, self.version)

    # ------------------------------------------------------------ iteration
    def next(self) -> CodeRef | None:
        """Borrow the next visible code, or None at end of the snapshot."""
        if self._closed:
            raise RuntimeError("cursor is closed")
        s = self.store
        while self._b < self._batch_count:
            batch = s.batches[self._b]
            if self._epoch is None:
                self._epoch = batch.epoch_at(self.version)
                self._deleted = batch.deleted_at(self.version)
            codes = self._epoch.codes
            while self._r < len(codes):
                row = self._r
                self._r += 1
                if row in self._deleted:
                    s._log("skip", self.reader_id, batch.batch_id, row)
                    continue
                self._epoch.borrowed += 1
                self._outstanding += 1
                ref = CodeRef(self.reader_id, batch.batch_id, row, codes[row], self._epoch)
                s._log("code", self.reader_id, batch.batch_id, row, codes[row],
                       self._epoch.epoch_id)
                return ref
            self._b += 1
            self._r = 0
            self._epoch = None
        s._log("eof", self.reader_id)
        return None

    # ------------------------------------------------------------- decoding
    def _resolve_check(self, ref: CodeRef) -> None:
        if ref.reader_id != self.reader_id:
            raise RuntimeError("code ref belongs to a different cursor")
        if ref.resolved:
            raise RuntimeError("code ref already resolved")

    def decode(self, ref: CodeRef):
        """Decode a borrowed code with the meaning it had when lent out.

        Works even after a merge rewrote the batch and even after this
        cursor was closed: the epoch is pinned by the borrow itself.
        """
        self._resolve_check(ref)
        if not ref.epoch.alive:
            # Unreachable while reclaim() honours can_reclaim(); the guard
            # turns any reclamation bug into a loud failure instead of a
            # silently wrong value.
            raise RuntimeError("dictionary epoch reclaimed while a code was borrowed")
        value = ref.epoch.dictionary.decode(ref.code)
        ref.resolved = True
        ref.epoch.borrowed -= 1
        self._outstanding -= 1
        self.store._log("decode", self.reader_id, ref.batch_id, ref.row, ref.code, value)
        return value

    def release(self, ref: CodeRef) -> None:
        """Give up a borrowed code without decoding it."""
        self._resolve_check(ref)
        ref.resolved = True
        ref.epoch.borrowed -= 1
        self._outstanding -= 1
        self.store._log("release", self.reader_id, ref.batch_id, ref.row, ref.code)

    # ------------------------------------------------------------------ end
    @property
    def outstanding(self) -> int:
        """Number of codes borrowed by this cursor and not yet resolved."""
        return self._outstanding

    def close(self) -> None:
        """Unpin the reader version.  Outstanding refs stay decodable."""
        if self._closed:
            return
        self._closed = True
        self.store._unregister_reader(self.reader_id)
        self.store._log("close", self.reader_id)

    def __enter__(self) -> "Cursor":
        return self

    def __exit__(self, *exc) -> bool:
        self.close()
        return False
