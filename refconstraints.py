"""In-memory referential constraints for composite child keys.

Semantics
---------
A child row carries a composite key of ``n`` columns.  Let ``non-empty`` mean
"the stored value is not ``None``".

1. **All-empty key** -- a child whose every key column is ``None`` satisfies
   the constraint immediately.  It needs no parent row and is never reported
   as unsupported.
2. **Partially empty key** -- a child is matched against parent rows using
   only its non-empty columns; an empty child column places no restriction.
   The child is satisfied when **at least one** parent row matches, and may
   only be committed while such a row exists.
3. **Complete key** -- a child with no empty columns is satisfied only by a
   parent row holding exactly that key.
4. Several parent rows ("alternatives") may support the same child.  Any
   parent update or any parent (bulk) delete can therefore remove a child's
   last support.
5. A transaction is validated only on its **final** state.  It may delete a
   support and restore it later in the same transaction, and it may update a
   child so that it depends on a different key group.
6. ``Transaction.commit()`` returns only the child rows that have no support
   in the final state.  If any are left, the whole transaction is rejected
   and the parent table, the child table and the derived support relation
   stay exactly as they were before the transaction started.
7. ``Transaction.delete_parents`` deletes several alternatives in one
   journaled bulk operation.  No per-row check runs in between, so deleting
   the last two supports of a child at once is expressible even though each
   deletion, checked alone against the initial table, would have passed.

Support is never stored separately: it is always derived from the parent
rows, so parent data, child data and the relation can only move together.

Public API
----------
``RefConstraints``    the in-memory store / constraint checker
``RefConstraints.transaction()``   start an isolated transaction
``Transaction``       ``add_parent``, ``update_parent``, ``delete_parent(s)``,
                      ``delete_parents_by_key``, ``add_child``,
                      ``update_child``, ``delete_child``,
                      ``support_count``, ``check``, ``explain``,
                      ``unsupported_children``, ``commit``, ``rollback``
``CommitResult``      ``committed`` flag and ``unsupported`` tuple
``UnsupportedChild``  final child row with no support (``key``/``payload``)
``ParentRow`` / ``ChildRow``   read-only row views
``ConstraintViolation`` / ``TransactionClosed`` / ``StaleTransaction`` /
``UnsupportedChildren``
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "RefConstraints",
    "Transaction",
    "CommitResult",
    "UnsupportedChild",
    "ParentRow",
    "ChildRow",
    "ConstraintViolation",
    "TransactionClosed",
    "StaleTransaction",
    "UnsupportedChildren",
]

Key = Tuple[Any, ...]
_UNCHANGED = object()


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _freeze(value: Any) -> Any:
    """Hashable, order-stable stand-in for a key column value."""
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    if isinstance(value, dict):
        return tuple(sorted(((k, _freeze(v)) for k, v in value.items()), key=repr))
    try:
        hash(value)
    except TypeError:
        return ("<unhashable>", type(value).__name__, repr(value))
    return value


def _key(values: Iterable[Any]) -> Key:
    return tuple(_freeze(value) for value in values)


def _all_empty(key: Key) -> bool:
    return all(value is None for value in key)


def _matches(parent_key: Key, child_key: Key) -> bool:
    """True when ``parent_key`` supports ``child_key``.

    Exactly the child's non-empty columns participate in matching: for every
    index where the child holds a value the parent must hold that same value.
    Empty child columns place no restriction at all, so they accept any
    parent value (``None`` included).
    """
    if len(parent_key) != len(child_key):
        return False
    for parent_value, child_value in zip(parent_key, child_key):
        if child_value is None:
            continue
        if parent_value != child_value:
            return False
    return True


def _copy(payload: Any) -> Any:
    return dict(payload) if isinstance(payload, dict) else payload


# --------------------------------------------------------------------------
# views and results
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ParentRow:
    """Read-only view of one stored parent row (one alternative)."""

    id: Any
    key: Key
    payload: Any = None


@dataclass(frozen=True)
class ChildRow:
    """Read-only view of one stored child row."""

    id: Any
    key: Key
    payload: Any = None


@dataclass(frozen=True)
class UnsupportedChild:
    """A child row with no supporting parent row at commit time."""

    key: Key
    payload: Any = None
    child_id: Any = None

    @property
    def composite_key(self) -> Key:
        return self.key


@dataclass(frozen=True)
class CommitResult:
    """Outcome of :meth:`Transaction.commit`.

    ``unsupported`` is exactly the set of child rows without support in the
    final state (all-empty keys excluded).  When ``committed`` is false the
    transaction was rejected and the store is unchanged.
    """

    committed: bool
    unsupported: Tuple[UnsupportedChild, ...] = ()
    reason: str = ""

    def __iter__(self) -> Iterator[UnsupportedChild]:
        return iter(self.unsupported)

    def __len__(self) -> int:
        return len(self.unsupported)

    def __bool__(self) -> bool:
        return self.committed


class ConstraintViolation(Exception):
    """An operation cannot be expressed under the model."""


class TransactionClosed(ConstraintViolation):
    """The transaction was already committed or rolled back."""


class StaleTransaction(ConstraintViolation):
    """The store changed after this transaction started."""


class UnsupportedChildren(ConstraintViolation):
    """Raised by :meth:`Transaction.commit_or_raise` when commit is rejected."""

    def __init__(self, children: Tuple[UnsupportedChild, ...]) -> None:
        self.children = children
        super().__init__("%d child row(s) lost their last support" % len(children))


# --------------------------------------------------------------------------
# transaction
# ------------------------------------------------------------------

class Transaction:
    """An isolated working copy of a :class:`RefConstraints` store.

    All mutations are journaled and only applied to the store by a successful
    :meth:`commit`.  A rejected commit or an explicit :meth:`rollback` leaves
    the store completely untouched.
    """

    def __init__(self, store: "RefConstraints") -> None:
        self._store = store
        self._parents: Dict[Any, Dict[str, Any]] = {
            pid: {"key": record["key"], "payload": _copy(record["payload"])}
            for pid, record in store._parents.items()
        }
        self._children: Dict[Any, Dict[str, Any]] = {
            cid: {"key": record["key"], "payload": _copy(record["payload"])}
            for cid, record in store._children.items()
        }
        self._parent_seq = store._parent_seq
        self._child_seq = store._child_seq
        self._arity = store._arity
        self._base_version = store._version
        self._closed = False
        self._journal: List[Tuple[str, Any]] = []

    # -- lifecycle ---------------------------------------------------------
    def _ensure_open(self) -> None:
        if self._closed:
            raise TransactionClosed("transaction is already closed")

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def journal(self) -> Tuple[Tuple[str, Any], ...]:
        return tuple(self._journal)

    # -- key validation ----------------------------------------------------
    def _normalise(self, values: Iterable[Any]) -> Key:
        if isinstance(values, (str, bytes)):
            raise ConstraintViolation("a composite key must be a sequence, not a string")
        frozen = _key(values)
        if self._arity is None:
            self._arity = len(frozen)
        elif len(frozen) != self._arity:
            raise ConstraintViolation(
                "composite key has %d column(s), expected %d"
                % (len(frozen), self._arity)
            )
        return frozen

    def _probe(self, values: Iterable[Any]) -> Key:
        """Normalise a lookup key; a read must not establish the arity."""
        if isinstance(values, (str, bytes)):
            raise ConstraintViolation("a composite key must be a sequence, not a string")
        frozen = _key(values)
        if self._arity is not None and len(frozen) != self._arity:
            raise ConstraintViolation(
                "composite key has %d column(s), expected %d"
                % (len(frozen), self._arity)
            )
        return frozen

    # -- reads -------------------------------------------------------------
    def parent_rows(self) -> Tuple[ParentRow, ...]:
        return tuple(
            ParentRow(pid, record["key"], _copy(record["payload"]))
            for pid, record in self._parents.items()
        )

    def child_rows(self) -> Tuple[ChildRow, ...]:
        return tuple(
            ChildRow(cid, record["key"], _copy(record["payload"]))
            for cid, record in self._children.items()
        )

    def matching_parents(self, child_key: Sequence[Any]) -> Tuple[ParentRow, ...]:
        probe = self._probe(child_key)
        if _all_empty(probe):
            return ()
        return tuple(
            row for row in self.parent_rows() if _matches(row.key, probe)
        )

    def support_count(self, child_key: Sequence[Any]) -> int:
        """Number of parent rows supporting ``child_key``.

        The value ``-1`` is a sentinel meaning "all-empty key: the constraint
        is satisfied immediately and no parent row is required".
        """
        probe = self._probe(child_key)
        if _all_empty(probe):
            return -1
        return sum(
            1 for record in self._parents.values() if _matches(record["key"], probe)
        )

    def check(self, child_key: Sequence[Any]) -> bool:
        return self.support_count(child_key) != 0

    def explain(self, child_key: Sequence[Any]) -> str:
        probe = self._probe(child_key)
        if _all_empty(probe):
            return "satisfied immediately: all key columns are empty"
        known = [i for i, value in enumerate(probe) if value is not None]
        loose = [i for i, value in enumerate(probe) if value is None]
        count = self.support_count(probe)
        if count > 0:
            return "supported by %d parent row(s) on non-empty column(s) %r" % (
                count, known
            )
        if loose:
            return (
                "no support: no parent row matches non-empty column(s) %r; "
                "empty column(s) %r place no restriction" % (known, loose)
            )
        return "no support: no parent row holds this complete composite key"

    # -- parent mutations --------------------------------------------------
    def add_parent(self, key: Sequence[Any], payload: Any = None) -> Any:
        self._ensure_open()
        frozen = self._normalise(key)
        parent_id = self._parent_seq
        self._parent_seq += 1
        self._parents[parent_id] = {"key": frozen, "payload": _copy(payload)}
        self._journal.append(("parent.add", parent_id))
        return parent_id

    def update_parent(
        self,
        parent_id: Any,
        new_key: Optional[Sequence[Any]] = None,
        payload: Any = _UNCHANGED,
    ) -> None:
        """Update a parent row's key and/or payload.

        Moving an alternative can remove a child's last support; that is
        detected at commit time, never here.
        """
        self._ensure_open()
        record = self._require_parent(parent_id)
        if new_key is not None:
            record["key"] = self._normalise(new_key)
        if payload is not _UNCHANGED:
            record["payload"] = _copy(payload)
        self._journal.append(("parent.update", parent_id))

    def delete_parent(self, parent_id: Any) -> ParentRow:
        self._ensure_open()
        record = self._require_parent(parent_id)
        view = ParentRow(parent_id, record["key"], _copy(record["payload"]))
        del self._parents[parent_id]
        self._journal.append(("parent.delete", parent_id))
        return view

    def delete_parents(self, parent_ids: Iterable[Any]) -> Tuple[ParentRow, ...]:
        """Bulk-delete several alternatives as one atomic journaled operation.

        No intermediate state is validated, so a single call may drop a
        child's last two supports even though either deletion alone, checked
        against the initial table, looks harmless.
        """
        self._ensure_open()
        removed: List[ParentRow] = []
        seen = set()
        for parent_id in tuple(parent_ids):
            if parent_id in seen:
                continue
            seen.add(parent_id)
            record = self._require_parent(parent_id)
            removed.append(
                ParentRow(parent_id, record["key"], _copy(record["payload"]))
            )
            del self._parents[parent_id]
        if removed:
            self._journal.append(
                ("parents.delete_bulk", tuple(row.id for row in removed))
            )
        return tuple(removed)

    def delete_parents_by_key(
        self, keys: Iterable[Sequence[Any]]
    ) -> Tuple[ParentRow, ...]:
        """Bulk-delete every alternative whose stored key equals any target."""
        targets = {self._probe(key) for key in keys}
        matched = [
            parent_id
            for parent_id, record in self._parents.items()
            if record["key"] in targets
        ]
        return self.delete_parents(matched)

    # -- child mutations ---------------------------------------------------
    def add_child(self, key: Sequence[Any], payload: Any = None) -> Any:
        self._ensure_open()
        frozen = self._normalise(key)
        child_id = self._child_seq
        self._child_seq += 1
        self._children[child_id] = {"key": frozen, "payload": _copy(payload)}
        self._journal.append(("child.add", child_id))
        return child_id

    def update_child(
        self,
        child_id: Any,
        new_key: Sequence[Any],
        payload: Any = _UNCHANGED,
    ) -> None:
        """Re-point a child at another key group; validated only at commit."""
        self._ensure_open()
        record = self._require_child(child_id)
        record["key"] = self._normalise(new_key)
        if payload is not _UNCHANGED:
            record["payload"] = _copy(payload)
        self._journal.append(("child.update", child_id))

    def delete_child(self, child_id: Any) -> ChildRow:
        self._ensure_open()
        record = self._require_child(child_id)
        view = ChildRow(child_id, record["key"], _copy(record["payload"]))
        del self._children[child_id]
        self._journal.append(("child.delete", child_id))
        return view

    # -- validation / commit ----------------------------------------------
    def unsupported_children(self) -> Tuple[UnsupportedChild, ...]:
        """Children without support in the transaction's current state."""
        result: List[UnsupportedChild] = []
        for child_id, record in self._children.items():
            key = record["key"]
            if _all_empty(key):
                continue
            if not any(
                _matches(parent["key"], key) for parent in self._parents.values()
            ):
                result.append(
                    UnsupportedChild(
                        key=key,
                        payload=_copy(record["payload"]),
                        child_id=child_id,
                    )
                )
        return tuple(result)

    def commit(self) -> CommitResult:
        """Validate the final state and apply it, or roll everything back."""
        self._ensure_open()
        unsupported = self.unsupported_children()
        self._closed = True
        if unsupported:
            self._journal.clear()
            return CommitResult(
                committed=False,
                unsupported=unsupported,
                reason="rollback: %d child row(s) have no final support"
                % len(unsupported),
            )
        if self._store._version != self._base_version:
            raise StaleTransaction("store changed while this transaction was open")
        self._store._parents = {
            pid: {"key": record["key"], "payload": _copy(record["payload"])}
            for pid, record in self._parents.items()
        }
        self._store._children = {
            cid: {"key": record["key"], "payload": _copy(record["payload"])}
            for cid, record in self._children.items()
        }
        self._store._parent_seq = self._parent_seq
        self._store._child_seq = self._child_seq
        self._store._arity = self._arity
        self._store._version += 1
        self._store._commit_log.append(
            (self._base_version, tuple(self._journal))
        )
        return CommitResult(committed=True)

    def commit_or_raise(self) -> CommitResult:
        result = self.commit()
        if not result.committed:
            raise UnsupportedChildren(result.unsupported)
        return result

    def rollback(self) -> None:
        """Discard this working copy; the store was never touched."""
        self._ensure_open()
        self._closed = True
        self._journal.clear()

    # -- internals ---------------------------------------------------------
    def _require_parent(self, parent_id: Any) -> Dict[str, Any]:
        try:
            return self._parents[parent_id]
        except KeyError:
            raise ConstraintViolation(
                "unknown parent row id: %r" % (parent_id,)
            ) from None

    def _require_child(self, child_id: Any) -> Dict[str, Any]:
        try:
            return self._children[child_id]
        except KeyError:
            raise ConstraintViolation(
                "unknown child row id: %r" % (child_id,)
            ) from None

    def __repr__(self) -> str:
        return "<Transaction %s parents=%d children=%d>" % (
            "closed" if self._closed else "open",
            len(self._parents),
            len(self._children),
        )


# --------------------------------------------------------------------------
# store
# --------------------------------------------------------------------------

class RefConstraints:
    """In-memory composite-key referential constraint store.

    ``key_columns`` names the key columns used when rows are passed as
    mappings.  Keys passed as tuples/lists are accepted directly; when no
    column names are given the arity is inferred from the first key and then
    enforced for every later row.

    Example::

        store = RefConstraints(key_columns=("grp", "alt"))
        store.add_parent((1, 7))
        store.add_parent((1, 8))
        store.add_child((1, None))          # partial: needs >= 1 match
        tx = store.transaction()
        tx.delete_parents_by_key([(1, 7), (1, 8)])
        result = tx.commit()                # rejected, store untouched
    """

    def __init__(
        self,
        key_columns: Sequence[str] = (),
        parents: Iterable[Any] = (),
        children: Iterable[Any] = (),
        *,
        columns: Optional[Sequence[str]] = None,
    ) -> None:
        if columns is not None:
            if key_columns:
                raise ConstraintViolation("pass either key_columns or columns")
            key_columns = columns
        self.key_columns: Tuple[str, ...] = tuple(key_columns)
        self._parents: Dict[Any, Dict[str, Any]] = {}
        self._children: Dict[Any, Dict[str, Any]] = {}
        self._parent_seq = 0
        self._child_seq = 0
        self._arity: Optional[int] = len(self.key_columns) or None
        self._version = 0
        self._commit_log: List[Tuple[int, Tuple[Tuple[str, Any], ...]]] = []
        for row in parents:
            record_key, payload = self._coerce(row)
            self._seed_parent(record_key, payload)
        for row in children:
            record_key, payload = self._coerce(row)
            self._seed_child(record_key, payload)

    # -- construction ------------------------------------------------------
    def _coerce(self, row: Any) -> Tuple[Key, Any]:
        if isinstance(row, Mapping):
            if self.key_columns and all(
                column in row for column in self.key_columns
            ):
                record_key = _key(row[column] for column in self.key_columns)
            elif "key" in row:
                record_key = _key(row["key"])
            else:
                raise ConstraintViolation(
                    "row %r has no key columns %r and no 'key' field"
                    % (dict(row), self.key_columns)
                )
            payload = (
                _copy(row["payload"])
                if "payload" in row
                else {
                    k: _copy(v)
                    for k, v in row.items()
                    if k not in ("key", "payload", "role", "id")
                }
            )
            return record_key, payload
        if isinstance(row, (str, bytes)):
            raise ConstraintViolation("a row key must be a sequence, not a string")
        if isinstance(row, (tuple, list)):
            return _key(row), None
        raise ConstraintViolation("unsupported row: %r" % (row,))

    def _check_arity(self, record_key: Key) -> None:
        if self._arity is None:
            self._arity = len(record_key)
        elif len(record_key) != self._arity:
            raise ConstraintViolation(
                "composite key has %d column(s), expected %d"
                % (len(record_key), self._arity)
            )

    def _seed_parent(self, record_key: Key, payload: Any) -> Any:
        self._check_arity(record_key)
        parent_id = self._parent_seq
        self._parent_seq += 1
        self._parents[parent_id] = {"key": record_key, "payload": payload}
        return parent_id

    def _seed_child(self, record_key: Key, payload: Any) -> Any:
        self._check_arity(record_key)
        child_id = self._child_seq
        self._child_seq += 1
        self._children[child_id] = {"key": record_key, "payload": payload}
        return child_id

    # -- transactions and auto-committed writes ---------------------------
    def transaction(self) -> Transaction:
        return Transaction(self)

    def add_parent(self, key: Sequence[Any], payload: Any = None) -> Any:
        parent_id = self._seed_parent(self._fresh_key(key), _copy(payload))
        self._version += 1
        return parent_id

    def add_child(self, key: Sequence[Any], payload: Any = None) -> Any:
        """Add one child row as an immediate commit.

        The constraint is enforced right away: an unsupported non-empty key
        raises :class:`UnsupportedChildren`, exactly as a failed transaction
        commit would.  Use the ``children=`` constructor argument (or
        :meth:`seed_child`) to load pre-existing rows without validation.
        """
        frozen = self._fresh_key(key)
        if not _all_empty(frozen) and self.support_count(frozen) == 0:
            raise UnsupportedChildren(
                (
                    UnsupportedChild(
                        key=frozen, payload=_copy(payload), child_id=None
                    ),
                )
            )
        return self._seed_child(frozen, _copy(payload))

    def seed_child(self, key: Sequence[Any], payload: Any = None) -> Any:
        """Load a child row without validating support (bulk initial load)."""
        return self._seed_child(self._fresh_key(key), _copy(payload))

    def _fresh_key(self, values: Sequence[Any]) -> Key:
        if isinstance(values, (str, bytes)):
            raise ConstraintViolation("a composite key must be a sequence, not a string")
        frozen = _key(values)
        self._check_arity(frozen)
        return frozen

    def _probe_key(self, values: Sequence[Any]) -> Key:
        """Normalise a read-only key; a read must not establish the arity."""
        if isinstance(values, (str, bytes)):
            raise ConstraintViolation("a composite key must be a sequence, not a string")
        frozen = _key(values)
        if self._arity is not None and len(frozen) != self._arity:
            raise ConstraintViolation(
                "composite key has %d column(s), expected %d"
                % (len(frozen), self._arity)
            )
        return frozen

    # -- reads -------------------------------------------------------------
    def parent_rows(self) -> Tuple[ParentRow, ...]:
        return tuple(
            ParentRow(pid, record["key"], _copy(record["payload"]))
            for pid, record in self._parents.items()
        )

    def child_rows(self) -> Tuple[ChildRow, ...]:
        return tuple(
            ChildRow(cid, record["key"], _copy(record["payload"]))
            for cid, record in self._children.items()
        )

    def matching_parents(self, child_key: Sequence[Any]) -> Tuple[ParentRow, ...]:
        probe = self._probe_key(child_key)
        if _all_empty(probe):
            return ()
        return tuple(
            row for row in self.parent_rows() if _matches(row.key, probe)
        )

    def support_count(self, child_key: Sequence[Any]) -> int:
        """Number of parent rows supporting ``child_key``; ``-1`` for an
        all-empty key, which is satisfied without any parent row."""
        probe = self._probe_key(child_key)
        if _all_empty(probe):
            return -1
        return sum(
            1 for record in self._parents.values() if _matches(record["key"], probe)
        )

    def check(self, child_key: Sequence[Any]) -> bool:
        return self.support_count(child_key) != 0

    def explain(self, child_key: Sequence[Any]) -> str:
        probe = self._probe_key(child_key)
        if _all_empty(probe):
            return "satisfied immediately: all key columns are empty"
        known = [i for i, value in enumerate(probe) if value is not None]
        loose = [i for i, value in enumerate(probe) if value is None]
        count = self.support_count(probe)
        if count > 0:
            return "supported by %d parent row(s) on non-empty column(s) %r" % (
                count, known
            )
        if loose:
            return (
                "no support: no parent row matches non-empty column(s) %r; "
                "empty column(s) %r place no restriction" % (known, loose)
            )
        return "no support: no parent row holds this complete composite key"

    def unsupported_children(self) -> Tuple[UnsupportedChild, ...]:
        result: List[UnsupportedChild] = []
        for child_id, record in self._children.items():
            key = record["key"]
            if _all_empty(key) or self.support_count(key) > 0:
                continue
            result.append(
                UnsupportedChild(
                    key=key, payload=_copy(record["payload"]), child_id=child_id
                )
            )
        return tuple(result)

    # -- bookkeeping -------------------------------------------------------
    @property
    def version(self) -> int:
        return self._version

    @property
    def commit_log(self) -> Tuple[Tuple[int, Tuple[Tuple[str, Any], ...]], ...]:
        return tuple(self._commit_log)

    def snapshot(self) -> Tuple[Any, ...]:
        """Canonical parent/child state, convenient for rollback assertions."""
        parents = tuple(
            (pid, record["key"], _copy(record["payload"]))
            for pid, record in self._parents.items()
        )
        children = tuple(
            (cid, record["key"], _copy(record["payload"]))
            for cid, record in self._children.items()
        )
        return parents, children

    def __repr__(self) -> str:
        return "<RefConstraints columns=%r parents=%d children=%d version=%d>" % (
            self.key_columns,
            len(self._parents),
            len(self._children),
            self._version,
        )
