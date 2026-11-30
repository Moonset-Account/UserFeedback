"""Shared-volume byte-range lock service model.

The model covers the two advisory-lock families a shared volume exposes at the
same time:

* a process-scoped family (``fcntl`` style): records belong to a process.
  Closing *any* descriptor for a file drops every process lock that process
  holds on that file.
* an open-description-scoped family (``flock`` style): records belong to an
  open file description.  Descriptors copied with ``dup`` and descriptors
  inherited across ``fork`` share the description, and its records survive
  every close until the last reference to the description goes away.

Both families are tracked side by side and conflict with each other according
to the lock's actual owner (see :meth:`LockService.conflicts`).  Ranges may
extend to a symbolic "future EOF" (``INF``) that keeps growing with the file.

Everything is deterministic: no wall-clock time, no real filesystem.
"""

from __future__ import annotations

import itertools
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

__all__ = [
    "INF",
    "PROC",
    "DESC",
    "RD",
    "WR",
    "HeldLock",
    "LockService",
    "ConflictError",
    "OpError",
    "InvalidArgument",
    "render_end",
]

#: Symbolic offset meaning "all bytes through a continually growing EOF".
INF = float("inf")

PROC = "proc"
DESC = "desc"
RD = "rd"
WR = "wr"


class ConflictError(Exception):
    """A non-blocking request is refused because a conflicting lock exists."""


class OpError(Exception):
    """An operation cannot be applied to the current state (e.g. unknown owner)."""


class InvalidArgument(Exception):
    """An event or request carries a malformed argument."""


# ---------------------------------------------------------------------------
# range helpers
# ---------------------------------------------------------------------------


def render_end(value: float) -> str:
    """Render an end offset: ``EOF`` stands for ``INF``."""
    return "EOF" if value is INF else str(int(value))


def _check_type(lock_type: str) -> None:
    if lock_type not in (RD, WR):
        raise InvalidArgument("lock type must be %r or %r, got %r" % (RD, WR, lock_type))


def _check_offset(name: str, value, allow_inf: bool) -> None:
    if value is INF:
        if allow_inf:
            return
        raise InvalidArgument("%s may not be INF" % name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidArgument("%s must be an int%s" % (name, " or INF" if allow_inf else ""))
    if value < 0:
        raise InvalidArgument("%s must be >= 0" % name)


def _check_span(start: int, end: float) -> None:
    _check_offset("start", start, allow_inf=False)
    _check_offset("end", end, allow_inf=True)
    if end is not INF and end <= start:
        raise InvalidArgument("empty or negative span [%s, %s)" % (start, end))


def _canonical(records: Iterable[Tuple[int, float, str]]) -> List[List]:
    """Sort and merge adjacent same-type records into ``[start, end, type]``."""
    ordered = sorted(records, key=lambda r: (r[0], r[1]))
    out: List[List] = []
    for start, end, lock_type in ordered:
        if out and out[-1][1] == start and out[-1][2] == lock_type:
            out[-1][1] = end
        else:
            out.append([start, end, lock_type])
    return out


def _subtract(records: Iterable[Tuple[int, float, str]], lo: int, hi: float
              ) -> List[Tuple[int, float, str]]:
    """Remove ``[lo, hi)`` from records, splitting an enclosing record in two."""
    out: List[Tuple[int, float, str]] = []
    for start, end, lock_type in records:
        if end <= lo or start >= hi:
            out.append((start, end, lock_type))
            continue
        if start < lo:
            out.append((start, lo, lock_type))
        if end > hi:
            out.append((hi, end, lock_type))
    return out


def _covers(records: Iterable[Tuple[int, float]], start: int, end: float) -> bool:
    """True when the union of same-type ``records`` covers ``[start, end)``."""
    span = sorted(records)
    if end is INF:
        reach = start
        for s, e in span:
            if s > reach:
                return False
            if e is INF:
                return True
            reach = max(reach, e)
        return False
    cursor = start
    for s, e in span:
        if s > cursor:
            return False
        cursor = max(cursor, e)
        if cursor >= end:
            return True
    return False


# ---------------------------------------------------------------------------
# public value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HeldLock:
    """One normalised lock record."""

    owner: str          # PROC or DESC
    owner_id: int       # pid or description id
    file: str
    start: int
    end: float          # int, or INF for "through future EOF"
    type: str           # RD or WR

    def intersects(self, start: int, end: float) -> bool:
        return self.start < end and start < self.end

    def tag(self) -> str:
        return "%s#%d=%s" % (self.owner, self.owner_id, self.type)


@dataclass
class _Request:
    seq: int
    kind: str
    owner_id: int
    file: str
    lock_type: str
    start: int
    end: float
    waiting: bool = False
    conversion: bool = False


@dataclass
class _FdState:
    pid: int
    file: str
    desc: int


# ---------------------------------------------------------------------------
# the service
# ---------------------------------------------------------------------------


class LockService:
    """Model of mixed process-scoped and open-description-scoped byte locks.

    Owner identity
    --------------
    A process-family record is owned by its pid.  A description-family record
    is owned by the open file description and is shared by every process that
    currently references it (``dup`` inside a process does not add an owner;
    ``fork`` adds the child; the last close removes the record).

    Conflict rule, always "by actual owner":

    * same family: two different pids, or two different descriptions, conflict
      when their ranges intersect and at least one side is a write lock; the
      same pid or the same description never conflicts with itself, however
      many descriptors share it;
    * across families: a process lock and a description lock conflict under
      the same rule unless the process is one of the description's current
      users, in which case it is the same actual owner and both coexist.

    That last clause is what keeps the two families from deadlocking a process
    against its own descriptor while still making them exclude each other for
    unrelated processes.
    """

    def __init__(self) -> None:
        self._next_pid = 1000
        self._next_desc = 1
        self._next_fd = 10
        self._seq = itertools.count(0)

        # (owner id, file, start, end) -> type
        self._proc: Dict[Tuple[int, str, int, float], str] = {}
        self._desc: Dict[Tuple[int, str, int, float], str] = {}

        self._processes = {0}                 # root process starts alive
        self._fds: Dict[int, _FdState] = {}   # fd -> (pid, file, description)
        self._desc_refs: Dict[int, int] = {}  # description -> reference count
        self._desc_file: Dict[int, str] = {}  # description -> file

        self._waiters: Dict[str, List[_Request]] = {}  # file -> FIFO by input seq
        self._grants: List[dict] = []                  # woken requests, in order
        self._defer = 0                                # >0: same-tick batching

    # ------------------------------------------------------------------
    # introspection
    # ------------------------------------------------------------------

    def locks(self, file: Optional[str] = None) -> List[HeldLock]:
        """Every held record from both families, sorted."""
        out: List[HeldLock] = []
        for (pid, path, start, end), lock_type in self._proc.items():
            if file is None or path == file:
                out.append(HeldLock(PROC, pid, path, start, end, lock_type))
        for (did, path, start, end), lock_type in self._desc.items():
            if file is None or path == file:
                out.append(HeldLock(DESC, did, path, start, end, lock_type))
        return sorted(out, key=lambda l: (l.file, l.owner, l.owner_id, l.start, l.end))

    def canonical(self, file: str) -> Dict[Tuple[str, int], List[List]]:
        """Per-owner normalised view: ``{(owner, id): [[start, end, type], ...]}``.

        Adjacent records of one owner and type are merged, so a record split by
        a partial unlock appears as two ranges and adjacent same-type pieces
        appear as one.
        """
        buckets: Dict[Tuple[str, int], List[Tuple[int, float, str]]] = {}
        for lock in self.locks(file):
            buckets.setdefault((lock.owner, lock.owner_id), []).append(
                (lock.start, lock.end, lock.type)
            )
        return {key: _canonical(records) for key, records in buckets.items()}

    def segments(self, file: str) -> List[List]:
        """Normalised coverage: ``[[start, end, [(kind, id, type), ...]], ...]``.

        The file is cut at every record boundary; neighbouring slices with the
        same holder set are merged.
        """
        locks = self.locks(file)
        if not locks:
            return []
        points = {l.start for l in locks} | {l.end for l in locks if l.end is not INF}
        bounds = sorted(points)
        spans = list(zip(bounds, bounds[1:])) + [(bounds[-1], INF)]

        out: List[List] = []
        for start, end in spans:
            holders = tuple(sorted(
                (l.owner, l.owner_id, l.type)
                for l in locks if l.start < end and start < l.end
            ))
            if not holders:
                continue
            if out and out[-1][1] == start and out[-1][2] == holders:
                out[-1][1] = end
            else:
                out.append([start, end, holders])
        return out

    def render(self, file: str) -> List[str]:
        """Human-readable form of :meth:`segments`."""
        return [
            "[%d, %s): %s" % (start, render_end(end),
                              ", ".join("%s#%d=%s" % h for h in holders))
            for start, end, holders in self.segments(file)
        ]

    def blocks(self, a: HeldLock, b: HeldLock) -> bool:
        """True when two held records cannot coexist (same file, by owner)."""
        return (a.file == b.file
                and a.intersects(b.start, b.end)
                and WR in (a.type, b.type)
                and not self._same_actual_owner(a.owner, a.owner_id,
                                                b.owner, b.owner_id))

    def owner_set(self, lock: HeldLock) -> Set[int]:
        """Processes that actually hold ``lock`` right now."""
        return self._owners_of(lock)

    def owner_set_for(self, kind: str, owner_id: int) -> Set[int]:
        """Owner set of a hypothetical record in one family."""
        return set(self._owners_of(HeldLock(kind, owner_id, "", 0, 1, RD)))

    def _owners_of(self, lock: HeldLock) -> Set[int]:
        if lock.owner == PROC:
            return {lock.owner_id}
        return self.desc_users(lock.owner_id)

    def req_conflicts(self, req: _Request) -> List[HeldLock]:
        """Records blocking a request (its own old records never block it)."""
        _check_span(req.start, req.end)
        out: List[HeldLock] = []
        for lock in self.locks(req.file):
            if not lock.intersects(req.start, req.end):
                continue
            if WR not in (req.lock_type, lock.type):
                continue
            if self._same_actual_owner(req.kind, req.owner_id,
                                       lock.owner, lock.owner_id):
                continue
            out.append(lock)
        return out

    def _same_actual_owner(self, a_kind: str, a_id: int,
                           b_kind: str, b_id: int) -> bool:
        """Whether two records belong to the same actual owner.

        Within a family the owner id decides: the same description is one
        owner through every ``dup``/``fork`` copy, and two separate opens are
        two owners even inside one process (like ``flock``).  Across families
        the process lock belongs to its pid, and the description lock to the
        processes currently referencing that description, so a process never
        conflicts with its own descriptor; unrelated processes do.
        """
        if a_kind == b_kind:
            return a_id == b_id
        if a_kind == DESC:
            return b_id in self.desc_users(a_id)
        return a_id in self.desc_users(b_id)

    def conflicts(self, file: str, start: int, end: float, lock_type: str,
                  owner: Tuple[str, int]) -> List[HeldLock]:
        """Public conflict probe for a hypothetical request."""
        return self.req_conflicts(_Request(-1, owner[0], owner[1], file,
                                           lock_type, start, end))

    def blocked(self, req: _Request) -> bool:
        """Conflict test for a request, ignoring its position in the queue."""
        return bool(self.req_conflicts(req))

    def pending(self, file: Optional[str] = None) -> List[dict]:
        """Waiting requests in input order, as plain dictionaries."""
        paths = [file] if file is not None else list(self._waiters)
        out: List[dict] = []
        for path in paths:
            for req in sorted(self._waiters.get(path, []), key=lambda r: r.seq):
                if req.waiting:
                    out.append({
                        "file": path,
                        "kind": req.kind,
                        "owner": req.owner_id,
                        "seq": req.seq,
                        "start": req.start,
                        "end": req.end,
                        "type": req.lock_type,
                        "conversion": req.conversion,
                    })
        return out

    def snapshot(self, file: str) -> dict:
        """Canonical ranges, segments and pending queue of ``file``."""
        return {
            "file": file,
            "canonical": self.canonical(file),
            "segments": self.segments(file),
            "rendered": self.render(file),
            "pending": self.pending(file),
        }

    # ------------------------------------------------------------------
    # process / descriptor lifecycle
    # ------------------------------------------------------------------

    def spawn(self, parent: int = 0) -> int:
        """Fork a child process; it inherits every descriptor of ``parent``."""
        return self.spawn_with_fds(parent)[0]

    def spawn_with_fds(self, parent: int = 0) -> Tuple[int, Dict[int, int]]:
        """Fork and return ``(child pid, {parent fd: child fd})``.

        Every inherited descriptor shares the parent's open file description,
        so the child keeps description locks alive after the parent closes.
        """
        if parent not in self._processes:
            raise OpError("unknown parent process %r" % (parent,))
        pid = self._next_pid
        self._next_pid += 1
        self._processes.add(pid)
        mapping: Dict[int, int] = {}
        for fd, state in sorted(self._fds.items()):
            if state.pid != parent:
                continue
            child_fd = self._next_fd
            self._next_fd += 1
            self._fds[child_fd] = _FdState(pid, state.file, state.desc)
            self._desc_refs[state.desc] += 1
            mapping[fd] = child_fd
        return pid, mapping

    def exit(self, pid: int) -> None:
        """Terminate ``pid``: close its descriptors and drop its process locks.

        Closing the descriptors is sufficient to release description locks
        once the description's last reference goes away; process locks are
        dropped for every file, independent of how many descriptors ``pid``
        still had.
        """
        if pid not in self._processes:
            raise OpError("unknown process %r" % (pid,))
        for fd in [fd for fd, state in self._fds.items() if state.pid == pid]:
            self._close_fd(fd)
        self._processes.discard(pid)
        self._drop_proc_locks(pid)
        self._cancel_waiters(kind=PROC, owner=pid)
        self._note_mutation()

    def open(self, pid: int, file: str) -> int:
        """Open ``file`` in ``pid``; a fresh open file description is created."""
        if not isinstance(file, str) or not file:
            raise InvalidArgument("file must be a non-empty string")
        if pid not in self._processes:
            raise OpError("unknown process %r" % (pid,))
        fd = self._next_fd
        self._next_fd += 1
        did = self._next_desc
        self._next_desc += 1
        self._fds[fd] = _FdState(pid, file, did)
        self._desc_refs[did] = 1
        self._desc_file[did] = file
        return fd

    def dup(self, pid: int, fd: int) -> int:
        """Copy a descriptor inside ``pid``; the copy shares the description."""
        state = self._owned_fd(pid, fd)
        return self._clone(state)

    def close(self, pid: int, fd: int) -> None:
        """Close one descriptor.

        Description locks vanish only with the last reference to their
        description.  Process locks ``pid`` holds on the descriptor's file are
        all dropped immediately, even if other descriptors for that file stay
        open; process locks on other files are untouched.
        """
        state = self._owned_fd(pid, fd)
        file = state.file
        self._close_fd(fd)
        self._drop_proc_locks(pid, file)
        self._note_mutation()

    def fd_info(self, pid: int, fd: int) -> Tuple[str, int]:
        """``(file, description id)`` behind a descriptor of ``pid``."""
        state = self._owned_fd(pid, fd)
        return state.file, state.desc

    def fd_view(self, pid: int) -> Dict[int, Tuple[str, int]]:
        """``{fd: (file, description id)}`` for every descriptor open in ``pid``."""
        if pid not in self._processes:
            raise OpError("unknown process %r" % (pid,))
        return {
            fd: (state.file, state.desc)
            for fd, state in sorted(self._fds.items())
            if state.pid == pid
        }

    def desc_users(self, did: int) -> Set[int]:
        """Pids that currently reference open file description ``did``."""
        return {state.pid for state in self._fds.values() if state.desc == did}

    # ------------------------------------------------------------------
    # lock requests
    # ------------------------------------------------------------------

    def acquire(self, *, kind: str, owner: int, file: str, start: int,
                end: float, type: str, block: bool = True,
                convert: bool = False) -> _Request:
        """Request one record in one family.

        * A request fully covered by the owner's own same-type records is a
          no-op and is reported as granted.
        * A request with no conflict and an empty file queue is applied at
          once; it may wake queued requests.
        * Otherwise ``block=False`` raises :class:`ConflictError`, while
          ``block=True`` appends the request to the file's FIFO keyed by input
          sequence.  Waiters are always granted strictly in input order, so a
          later request cannot barge past an earlier one even when the later
          one is read-only.

        ``convert=True`` declares a read-to-write conversion: the request is
        marked as such in :meth:`pending` and, because it is only applied when
        granted, the owner's old records stay in place while it waits.
        """
        self._validate_owner(kind, owner, file)
        _check_span(start, end)
        _check_type(type)
        req = _Request(next(self._seq), kind, owner, file, type, start, end)
        if convert:
            req.conversion = bool(self._records(kind, owner, file))
        if self._is_noop(req):
            return req
        blocking = self.conflicts(file, start, end, type, owner=(kind, owner))
        queued = bool(self.pending(file))
        if not blocking and not queued:
            self._apply(req)
            self._note_mutation()
            return req
        if not block:
            if blocking:
                raise ConflictError(
                    "%s %s lock on %s [%d, %s) conflicts with %s"
                    % (kind, type, file, start, render_end(end),
                       ", ".join(l.tag() for l in blocking))
                )
            raise ConflictError(
                "%s %s lock on %s [%d, %s) refused: earlier requests are queued"
                % (kind, type, file, start, render_end(end))
            )
        req.waiting = True
        self._waiters.setdefault(file, []).append(req)
        return req

    def hold(self, pid: int, file: str, start: int, end: float, type: str,
             block: bool = True, convert: bool = False) -> _Request:
        """Process-family lock request."""
        return self.acquire(kind=PROC, owner=pid, file=file, start=start,
                            end=end, type=type, block=block, convert=convert)

    def release(self, pid: int, file: str, start: int, end: float) -> None:
        """Unlock ``[start, end)`` in the process family.

        Unlocking a hole is a no-op; unlocking inside a record splits it and
        the kept edges keep their type.
        """
        if pid not in self._processes:
            raise OpError("unknown process %r" % (pid,))
        _check_span(start, end)
        self._remove_span(self._proc, pid, file, start, end)
        self._note_mutation()

    def hold_desc(self, did: int, file: str, start: int, end: float, type: str,
                  block: bool = True, convert: bool = False) -> _Request:
        """Description-family lock request by description id."""
        return self.acquire(kind=DESC, owner=did, file=file, start=start,
                            end=end, type=type, block=block, convert=convert)

    def hold_desc_fd(self, pid: int, fd: int, start: int, end: float, type: str,
                     block: bool = True, convert: bool = False) -> _Request:
        """Description-family lock request through ``pid``'s descriptor ``fd``."""
        file, did = self.fd_info(pid, fd)
        return self.hold_desc(did, file, start, end, type, block, convert)

    def release_desc(self, did: int, file: str, start: int, end: float) -> None:
        """Unlock ``[start, end)`` in the description family by description id."""
        if did not in self._desc_refs:
            raise OpError("unknown open file description %r" % (did,))
        _check_span(start, end)
        self._remove_span(self._desc, did, file, start, end)
        self._note_mutation()

    def release_desc_fd(self, pid: int, fd: int, start: int, end: float) -> None:
        """Unlock ``[start, end)`` in the description family through ``fd``."""
        file, did = self.fd_info(pid, fd)
        self.release_desc(did, file, start, end)

    # ------------------------------------------------------------------
    # same-tick batching and wake auditing
    # ------------------------------------------------------------------

    @contextmanager
    def deferred(self) -> Iterator["LockService"]:
        """Apply mutations without waking anyone until the block ends.

        This models events that land in the same tick: their combined effect is
        visible before any queued request is reconsidered.  Fully covered
        requests and non-conflicting requests still take effect immediately.
        """
        self._defer += 1
        try:
            yield self
        finally:
            self._defer -= 1
            if self._defer == 0:
                self._wake_all()

    def drain_grants(self) -> List[dict]:
        """Return and clear the requests woken since the last drain."""
        out, self._grants = self._grants, []
        return out

    def dump(self, file: Optional[str] = None) -> dict:
        """Full deterministic state: descriptors, descriptions, locks, queue."""
        files = sorted({s.file for s in self._fds.values()} |
                       {k[1] for k in self._proc} | {k[1] for k in self._desc} |
                       ([] if file is None else [file]))
        return {
            "processes": sorted(self._processes),
            "fds": {fd: {"pid": s.pid, "file": s.file, "desc": s.desc}
                    for fd, s in sorted(self._fds.items())},
            "descriptions": {did: {"file": self._desc_file[did],
                                   "refs": self._desc_refs[did],
                                   "users": sorted(self.desc_users(did))}
                             for did in sorted(self._desc_refs)},
            "files": {f: self.snapshot(f) for f in files},
        }

    def check_invariants(self) -> None:
        """Raise ``AssertionError`` if the internal tables are inconsistent."""
        for fd, state in self._fds.items():
            assert state.pid in self._processes, "fd %d has dead pid" % fd
            assert state.desc in self._desc_refs, "fd %d has dead desc" % fd
            assert self._desc_file[state.desc] == state.file
        for did, refs in self._desc_refs.items():
            live = sum(1 for s in self._fds.values() if s.desc == did)
            assert live == refs, "desc %d refs %d != live %d" % (did, refs, live)
        for (owner, path, start, end), lock_type in list(self._proc.items()):
            assert end is INF or start < end, "empty record"
            assert lock_type in (RD, WR), "bad type"
            assert owner in self._processes, "proc lock with dead pid"
        for (owner, path, start, end), lock_type in list(self._desc.items()):
            assert end is INF or start < end, "empty record"
            assert lock_type in (RD, WR), "bad type"
            assert owner in self._desc_refs, "desc lock with dead desc"
            assert self._desc_file[owner] == path, "desc record on wrong file"
        # no two held records that conflict may coexist
        held = self.locks()
        for i, a in enumerate(held):
            for b in held[i + 1:]:
                assert not self.blocks(a, b), \
                    "conflicting records coexist: %s vs %s" % (a.tag(), b.tag())
        seen: List[Tuple[str, int, int]] = []
        for file in self._waiters:
            for req in self._waiters[file]:
                assert req.waiting, "granted request left in queue"
                assert req.file == file, "queue holds request for other file"
                if req.kind == PROC:
                    assert req.owner_id in self._processes, "queued dead pid"
                else:
                    assert req.owner_id in self._desc_refs, "queued dead desc"
                seen.append((file, req.seq, req.owner_id))
        assert len({(f, s) for f, s, _ in seen}) == len(seen), "duplicate seq"
        # per-file queues are kept in input order
        for file in self._waiters:
            seqs = [r.seq for r in self._waiters[file]]
            assert seqs == sorted(seqs), "queue not in input order"
            # outside a same-tick batch the head must still be blocked,
            # otherwise a wake-up was missed
            if self._defer == 0:
                head = self._waiters[file][0]
                assert self.req_conflicts(head), \
                    "grantable head %d left queued on %s" % (head.seq, file)

    # ------------------------------------------------------------------
    # event scripts
    # ------------------------------------------------------------------

    def run_events(self, events: Iterable[dict]) -> List[dict]:
        """Apply a script of events in order and return a step trace.

        Event ``kind`` values::

            open     pid, file, as
            dup      pid, fd, as
            fork     parent, as
            close    pid, fd
            exit     pid                  (a child name or a literal pid)
            hold     pid, fd, start, end?, type, block?   process family
            hdesc    pid, fd, start, end?, type, block?   description family
            release  pid, fd, start, end?                 process family
            rdesc    pid, fd, start, end?                 description family
            readfile file                                 snapshot
            tick     events:[...]                         one atomic step

        Each non-snapshot step reports ``woken`` (requests granted by that
        step) and ``queued`` (the sequence number if the step's own request
        had to wait).
        """
        fds: Dict[Tuple[int, str], int] = {}
        names: Dict[str, int] = {}
        trace: List[dict] = []

        handlers = {
            "open": self._ev_open, "dup": self._ev_dup, "fork": self._ev_fork,
            "close": self._ev_close, "exit": self._ev_exit, "hold": self._ev_hold,
            "hdesc": self._ev_hdesc, "release": self._ev_release,
            "rdesc": self._ev_rdesc, "readfile": self._ev_readfile,
        }

        def run_one(index: int, event: dict, at: str) -> dict:
            kind = event.get("kind")
            handler = handlers.get(kind)
            if handler is None:
                raise InvalidArgument("unknown event kind %r" % (kind,))
            step = {"i": index, "at": at, "event": kind}
            handler(event, step, fds, names)
            step.setdefault("woken", self.drain_grants())
            return step

        for index, event in enumerate(events):
            if event.get("kind") == "tick":
                inner: List[dict] = []
                with self.deferred():
                    for j, child in enumerate(event["events"]):
                        inner.append(run_one(index, child, "%d.%d" % (index, j)))
                trace.append({"i": index, "at": str(index), "event": "tick",
                              "steps": inner, "woken": self.drain_grants()})
            else:
                trace.append(run_one(index, event, str(index)))
        return trace

    # -- event handlers ----------------------------------------------------

    @staticmethod
    def _pid_of(names: Dict[str, int], value) -> int:
        return names[value] if isinstance(value, str) else value

    @staticmethod
    def _fd_of(fds: Dict[Tuple[int, str], int], event: dict, name_key: str,
               pid_key: str, names: Dict[str, int]) -> int:
        pid = LockService._pid_of(names, event[pid_key])
        try:
            return fds[(pid, event[name_key])]
        except KeyError:
            raise OpError("no descriptor alias %r for process %d"
                          % (event[name_key], pid)) from None

    def _ev_open(self, event, step, fds, names) -> None:
        pid = self._pid_of(names, event["pid"])
        fds[(pid, event["as"])] = self.open(pid, event["file"])
        step["pid"] = pid
        step["fd"] = fds[(pid, event["as"])]

    def _ev_dup(self, event, step, fds, names) -> None:
        pid = self._pid_of(names, event["pid"])
        fds[(pid, event["as"])] = self.dup(
            pid, self._fd_of(fds, event, "fd", "pid", names))
        step["pid"] = pid
        step["fd"] = fds[(pid, event["as"])]

    def _ev_fork(self, event, step, fds, names) -> None:
        parent = self._pid_of(names, event["parent"])
        child, mapping = self.spawn_with_fds(parent)
        names[event["as"]] = child
        for (pid, name), fd in list(fds.items()):
            if pid == parent and fd in mapping:
                fds[(child, name)] = mapping[fd]
        step["pid"] = child
        step["inherited"] = dict(sorted(mapping.items()))

    def _ev_close(self, event, step, fds, names) -> None:
        fd = self._fd_of(fds, event, "fd", "pid", names)
        pid = self._pid_of(names, event["pid"])
        file, did = self.fd_info(pid, fd)
        refs_before = self._desc_refs[did]
        self.close(pid, fd)
        step["pid"] = pid
        step["file"] = file
        step["desc_remaining"] = refs_before - 1
        step.setdefault("woken", self.drain_grants())

    def _ev_exit(self, event, step, fds, names) -> None:
        pid = self._pid_of(names, event["pid"])
        held = sorted({k[1] for k in self._proc if k[0] == pid})
        self.exit(pid)
        step["pid"] = pid
        step["dropped_proc_locks_on"] = held
        step.setdefault("woken", self.drain_grants())

    def _ev_hold(self, event, step, fds, names) -> None:
        pid = self._pid_of(names, event["pid"])
        fd = self._fd_of(fds, event, "fd", "pid", names)
        file, _ = self.fd_info(pid, fd)
        req = self.hold(pid, file, event["start"], event.get("end", INF),
                        event["type"], event.get("block", True),
                        event.get("convert", False))
        step["pid"] = pid
        step["file"] = file
        step["queued"] = req.seq if req.waiting else None

    def _ev_hdesc(self, event, step, fds, names) -> None:
        pid = self._pid_of(names, event["pid"])
        fd = self._fd_of(fds, event, "fd", "pid", names)
        file, _ = self.fd_info(pid, fd)
        req = self.hold_desc_fd(pid, fd, event["start"], event.get("end", INF),
                                event["type"], event.get("block", True),
                                event.get("convert", False))
        step["pid"] = pid
        step["file"] = file
        step["queued"] = req.seq if req.waiting else None

    def _ev_release(self, event, step, fds, names) -> None:
        pid = self._pid_of(names, event["pid"])
        fd = self._fd_of(fds, event, "fd", "pid", names)
        file, _ = self.fd_info(pid, fd)
        self.release(pid, file, event["start"], event.get("end", INF))
        step["pid"] = pid
        step["file"] = file

    def _ev_rdesc(self, event, step, fds, names) -> None:
        pid = self._pid_of(names, event["pid"])
        fd = self._fd_of(fds, event, "fd", "pid", names)
        file, _ = self.fd_info(pid, fd)
        self.release_desc_fd(pid, fd, event["start"], event.get("end", INF))
        step["pid"] = pid
        step["file"] = file

    def _ev_readfile(self, event, step, fds, names) -> None:
        step.update(self.snapshot(event["file"]))

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _owned_fd(self, pid: int, fd: int) -> _FdState:
        if pid not in self._processes:
            raise OpError("unknown process %r" % (pid,))
        state = self._fds.get(fd)
        if state is None or state.pid != pid:
            raise OpError("process %d has no descriptor %r" % (pid, fd))
        return state

    def _clone(self, state: _FdState) -> int:
        new_fd = self._next_fd
        self._next_fd += 1
        self._fds[new_fd] = _FdState(state.pid, state.file, state.desc)
        self._desc_refs[state.desc] += 1
        return new_fd

    def _close_fd(self, fd: int) -> None:
        state = self._fds.pop(fd)
        self._desc_refs[state.desc] -= 1
        if self._desc_refs[state.desc] == 0:
            del self._desc_refs[state.desc]
            self._desc_file.pop(state.desc, None)
            self._drop_desc_locks(state.desc)

    def _drop_proc_locks(self, pid: int, file: Optional[str] = None) -> None:
        for key in [k for k in self._proc
                    if k[0] == pid and (file is None or k[1] == file)]:
            del self._proc[key]

    def _drop_desc_locks(self, did: int) -> None:
        for key in [k for k in self._desc if k[0] == did]:
            del self._desc[key]
        self._cancel_waiters(kind=DESC, owner=did)

    def _cancel_waiters(self, kind: str, owner: int) -> None:
        """Drop queued requests whose owner no longer exists."""
        for file in list(self._waiters):
            queue = [r for r in self._waiters[file]
                     if not (r.kind == kind and r.owner_id == owner)]
            if queue:
                self._waiters[file] = queue
            else:
                del self._waiters[file]

    def _validate_owner(self, kind: str, owner: int, file: str) -> None:
        if kind not in (PROC, DESC):
            raise InvalidArgument("kind must be %r or %r" % (PROC, DESC))
        if not isinstance(file, str) or not file:
            raise InvalidArgument("file must be a non-empty string")
        if kind == PROC:
            if owner not in self._processes:
                raise OpError("unknown process %r" % (owner,))
        elif owner not in self._desc_refs:
            raise OpError("unknown open file description %r" % (owner,))

    def _records(self, kind: str, owner: int, file: str):
        table = self._proc if kind == PROC else self._desc
        for (oid, path, start, end), lock_type in table.items():
            if oid == owner and path == file:
                yield start, end, lock_type

    def _is_noop(self, req: _Request) -> bool:
        covered = [(s, e) for s, e, t in
                   self._records(req.kind, req.owner_id, req.file)
                   if t == req.lock_type]
        return _covers(covered, req.start, req.end)

    def _apply(self, req: _Request) -> None:
        table = self._proc if req.kind == PROC else self._desc
        own = [(s, e, t) for (oid, path, s, e), t in table.items()
               if oid == req.owner_id and path == req.file]
        kept = _subtract(own, req.start, req.end)
        for key in [k for k in table if k[0] == req.owner_id and k[1] == req.file]:
            del table[key]
        for s, e, t in kept:
            table[(req.owner_id, req.file, s, e)] = t
        table[(req.owner_id, req.file, req.start, req.end)] = req.lock_type

    def _remove_span(self, table, owner: int, file: str, start: int, end: float) -> None:
        own = [(s, e, t) for (oid, path, s, e), t in table.items()
               if oid == owner and path == file]
        kept = _subtract(own, start, end)
        for key in [k for k in table if k[0] == owner and k[1] == file]:
            del table[key]
        for s, e, t in kept:
            table[(owner, file, s, e)] = t

    def _note_mutation(self) -> None:
        if self._defer == 0:
            self._wake_all()

    def _wake_file(self, file: str) -> None:
        """Grant the maximal grantable prefix of the file's FIFO, by input seq.

        A waiter at the head is granted when no held record conflicts with it;
        a waiter that is not at the head is granted only when every request
        ahead of it has already been granted (they are the ones removed from
        the queue) and it has no conflict of its own.  The scan stops at the
        first waiter that cannot be granted.
        """
        queue = self._waiters.get(file)
        if not queue:
            return
        while queue:
            head = queue[0]
            if self.req_conflicts(head):
                break
            queue.pop(0)
            head.waiting = False
            self._apply(head)
            self._grants.append({
                "file": file,
                "kind": head.kind,
                "owner": head.owner_id,
                "seq": head.seq,
                "start": head.start,
                "end": head.end,
                "type": head.lock_type,
            })
        if not queue:
            self._waiters.pop(file, None)

    def _wake_all(self) -> None:
        for file in list(self._waiters):
            self._wake_file(file)
