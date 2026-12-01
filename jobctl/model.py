"""Core state machine for the virtual job-control layer.

The model is deliberately text-in / JSON-out.  A session is described by one
specification document (``Session(spec)``), a sequence of numbered events is
fed through ``Session.apply`` / ``Session.run``, and every event yields one
observation snapshot describing the resulting state.

Nothing here touches the real OS: no signals are sent, no processes exist.
The point is to explain *why* a pipeline job stalls on the terminal and why
it reads the keyboard again after being resumed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

RUNNING = "running"
STOPPED = "stopped"
#: Some (not all) live members of the group are stopped.
MIXED = "mixed"
EXITED = "exited"

SIGTSTP = "SIGTSTP"
SIGTTIN = "SIGTTIN"
SIGTTOU = "SIGTTOU"
SIGCONT = "SIGCONT"
SIGHUP = "SIGHUP"

#: Terminal flags that can be toggled at run time.  ``tostop`` mirrors the
#: POSIX ``TOSTOP`` local mode: only when it is set does a background write
#: stop the writing group.
TERMINAL_FLAGS = ("tostop",)


class SpecError(ValueError):
    """Raised when a session or event specification is malformed."""


# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------


def _as_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SpecError(f"{what} must be an integer, got {value!r}")
    return value


def _as_str(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise SpecError(f"{what} must be a string, got {value!r}")
    return value


def _as_bool(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise SpecError(f"{what} must be a boolean, got {value!r}")
    return value


def _as_list(value: Any, what: str) -> List[Any]:
    if not isinstance(value, list):
        raise SpecError(f"{what} must be a list, got {value!r}")
    return value


def _as_signal_list(value: Any, what: str) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (_as_str(value, what),)
    if isinstance(value, tuple):
        return tuple(_as_str(item, what) for item in value)
    return tuple(_as_str(item, what) for item in _as_list(value, what))


# ---------------------------------------------------------------------------
# Static descriptions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProcessSpec:
    """Static description of one process in the session."""

    pid: int
    group: int
    parent: Optional[int] = None
    #: Signals this process blocks.  A blocked stop signal is not delivered,
    #: so its default stop action never happens.
    blocks: Tuple[str, ...] = ()
    #: Session this process belongs to.  Defaults to the document's session.
    session: Optional[int] = None
    #: Initial state: ``running`` (default) or ``stopped``.
    initial_state: str = RUNNING

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "ProcessSpec":
        state = _as_str(raw.get("state", RUNNING), "process.state")
        if state not in (RUNNING, STOPPED):
            raise SpecError(
                f"process.state must be {RUNNING!r} or {STOPPED!r}, "
                f"got {state!r}")
        return cls(
            pid=_as_int(raw.get("pid"), "process.pid"),
            group=_as_int(raw.get("group"), "process.group"),
            parent=(
                None if raw.get("parent") is None
                else _as_int(raw.get("parent"), "process.parent")
            ),
            blocks=_as_signal_list(raw.get("blocks", ()), "process.blocks"),
            session=(
                None if raw.get("session") is None
                else _as_int(raw.get("session"), "process.session")
            ),
            initial_state=state,
        )

    def blocks_signal(self, signame: str) -> bool:
        return signame in self.blocks


@dataclass(frozen=True)
class GroupSpec:
    """Static description of one process group."""

    gid: int
    #: Members whose background reads report an error instead of stopping the
    #: group.  Equivalent to listing SIGTTIN in that process' ``blocks``.
    blocks_ttin: Tuple[int, ...] = ()

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "GroupSpec":
        return cls(
            gid=_as_int(raw.get("gid"), "group.gid"),
            blocks_ttin=tuple(
                _as_int(pid, "group.blocks_ttin[]")
                for pid in _as_list(raw.get("blocks_ttin", []),
                                    "group.blocks_ttin")
            ),
        )


@dataclass
class _ProcessState:
    spec: ProcessSpec
    state: str = RUNNING


@dataclass
class _GroupState:
    spec: GroupSpec
    members: List[int] = field(default_factory=list)
    state: str = RUNNING
    orphaned: bool = False
    #: Whether the orphaned-while-stopped HUP/CONT pair was already recorded.
    hung_up_announced: bool = False

    @property
    def gid(self) -> int:
        return self.spec.gid


@dataclass
class _TerminalState:
    foreground: Optional[int] = None
    tostop: bool = False
    #: A foreground read returns as soon as *some* input is available (up to
    #: the requested count).  When false, it completes only once the full
    #: count is buffered; otherwise it blocks and consumes nothing.
    partial_reads: bool = True
    #: Bytes typed at the terminal but not yet consumed by a completed read.
    input_buffer: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    """One normalised event.  ``kind`` selects which payload fields apply."""

    kind: str
    seq: int
    pid: Optional[int] = None
    gid: Optional[int] = None
    data: str = ""
    count: Optional[int] = None
    flag: Optional[str] = None
    enabled: Optional[bool] = None

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], seq: int) -> "Event":
        if not isinstance(raw, Mapping):
            raise SpecError(f"event #{seq} must be an object")

        if raw.get("seq") is not None:
            declared = _as_int(raw["seq"], f"event[{seq}].seq")
            if declared != seq:
                raise SpecError(
                    f"event #{seq} declares seq {declared}; events must be "
                    "numbered in order starting at 1")

        kind = _as_str(raw.get("type", raw.get("kind")), f"event[{seq}].type")
        kind = {
            "cont": "continue",
            "fg": "foreground",
            "flag": "terminal_flag",
            "set_flag": "terminal_flag",
        }.get(kind, kind)

        def pick_int(*names: str) -> Optional[int]:
            for name in names:
                if raw.get(name) is not None:
                    return _as_int(raw[name], f"event[{seq}].{name}")
            return None

        if kind == "write":
            pid = pick_int("pid", "writ")
            if pid is None:
                raise SpecError(f"event #{seq} (write) needs a pid")
            data = _as_str(raw.get("data", raw.get("bytes", "")),
                           f"event[{seq}].data")
            return cls(kind="write", seq=seq, pid=pid, data=data)

        if kind == "read":
            pid = pick_int("pid", "rd")
            if pid is None:
                raise SpecError(f"event #{seq} (read) needs a pid")
            count = pick_int("count", "nbytes")
            if count is None:
                raise SpecError(f"event #{seq} (read) needs a count")
            if count < 0:
                raise SpecError(f"event #{seq}.count must be non-negative")
            return cls(kind="read", seq=seq, pid=pid, count=count)

        if kind == "input":
            data = _as_str(raw.get("data", raw.get("bytes", "")),
                           f"event[{seq}].data")
            return cls(kind="input", seq=seq, data=data)

        if kind == "stop":
            gid = pick_int("gid", "group", "pid")
            if gid is None:
                raise SpecError(f"event #{seq} (stop) needs a gid")
            return cls(kind="stop", seq=seq, gid=gid)

        if kind == "continue":
            gid = pick_int("gid", "group", "pid")
            if gid is None:
                raise SpecError(f"event #{seq} (continue) needs a gid")
            return cls(kind="continue", seq=seq, gid=gid)

        if kind == "foreground":
            gid = pick_int("gid", "group")
            if gid is None:
                raise SpecError(f"event #{seq} (foreground) needs a gid")
            return cls(kind="foreground", seq=seq, gid=gid)

        if kind == "exit":
            pid = pick_int("pid")
            if pid is None:
                raise SpecError(f"event #{seq} (exit) needs a pid")
            return cls(kind="exit", seq=seq, pid=pid)

        if kind == "terminal_flag":
            flag = _as_str(raw.get("flag"), f"event[{seq}].flag")
            if flag not in TERMINAL_FLAGS:
                raise SpecError(f"event #{seq}: unknown terminal flag {flag!r}")
            enabled = _as_bool(raw.get("enabled", True),
                               f"event[{seq}].enabled")
            return cls(kind="terminal_flag", seq=seq, flag=flag,
                       enabled=enabled)

        raise SpecError(f"unknown event type {kind!r} at #{seq}")


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


class Session:
    """A virtual session with one controlling terminal.

    ``spec`` is a mapping::

        {
          "session": 100,                        # optional, informational
          "terminal": {"foreground": 10,         # foreground process group
                       "tostop": false},
          "groups": [{"gid": 10}, {"gid": 20}],
          "processes": [{"pid": 11, "group": 10, "parent": 1,
                         "session": 100,
                         "blocks": ["SIGTTIN"]}, ...]
        }

    A process with no ``session`` field inherits the document's session id.
    ``groups[*].foreground`` and ``terminal.foreground`` are redundant; an
    explicit ``terminal.foreground`` wins, otherwise the first group marked
    ``foreground: true`` is used.
    """

    def __init__(self, spec: Mapping[str, Any]):
        if not isinstance(spec, Mapping):
            raise SpecError("session spec must be an object")

        self.session_id = spec.get("session")
        if self.session_id is not None:
            self.session_id = _as_int(self.session_id, "session")

        terminal = spec.get("terminal", {})
        if not isinstance(terminal, Mapping):
            raise SpecError("terminal must be an object")
        self.terminal = _TerminalState(
            tostop=_as_bool(terminal.get("tostop", False), "terminal.tostop"),
            partial_reads=_as_bool(terminal.get("partial_reads", True),
                                   "terminal.partial_reads"),
        )
        if terminal.get("foreground") is not None:
            self.terminal.foreground = _as_int(
                terminal.get("foreground"), "terminal.foreground")

        self.groups: Dict[int, _GroupState] = {}
        implied_foreground: Optional[int] = None
        for raw in _as_list(spec.get("groups", []), "groups"):
            if not isinstance(raw, Mapping):
                raise SpecError("each group must be an object")
            gspec = GroupSpec.from_mapping(raw)
            if gspec.gid in self.groups:
                raise SpecError(f"duplicate group {gspec.gid}")
            self.groups[gspec.gid] = _GroupState(spec=gspec)
            if raw.get("foreground") is True and implied_foreground is None:
                implied_foreground = gspec.gid
        if self.terminal.foreground is None:
            self.terminal.foreground = implied_foreground

        self.processes: Dict[int, _ProcessState] = {}
        for raw in _as_list(spec.get("processes", []), "processes"):
            if not isinstance(raw, Mapping):
                raise SpecError("each process must be an object")
            pspec = ProcessSpec.from_mapping(raw)
            if pspec.pid in self.processes:
                raise SpecError(f"duplicate process {pspec.pid}")
            if pspec.group not in self.groups:
                raise SpecError(
                    f"process {pspec.pid} references unknown group "
                    f"{pspec.group}")
            if pspec.session is None:
                pspec = ProcessSpec(
                    pid=pspec.pid, group=pspec.group, parent=pspec.parent,
                    blocks=pspec.blocks, session=self.session_id,
                    initial_state=pspec.initial_state)
            self.groups[pspec.group].members.append(pspec.pid)
            self.processes[pspec.pid] = _ProcessState(
                spec=pspec, state=pspec.initial_state)

        if (self.terminal.foreground is not None
                and self.terminal.foreground not in self.groups):
            raise SpecError(
                f"terminal foreground group {self.terminal.foreground} is "
                "unknown")

        for group in self.groups.values():
            self._sync_group_state(group.gid)

        self.event_index = 0
        self.observations: List[Dict[str, Any]] = []
        self.signal_history: List[Dict[str, Any]] = []

        # A group that is orphaned from the very beginning never experiences
        # the orphan *transition*, so it must not emit a spurious HUP later.
        for gid, group in self.groups.items():
            group.orphaned = self.is_orphaned(gid)
            if group.orphaned:
                group.hung_up_announced = True

    # -- topology helpers --------------------------------------------------

    def group_of(self, pid: int) -> Optional[int]:
        proc = self.processes.get(pid)
        return proc.spec.group if proc else None

    def parent_of(self, pid: int) -> Optional[int]:
        proc = self.processes.get(pid)
        return proc.spec.parent if proc else None

    def _same_session(self, a: int, b: int) -> bool:
        """Whether two described processes share one session."""
        pa = self.processes.get(a)
        pb = self.processes.get(b)
        if pa is None or pb is None:
            return False
        if pa.spec.session is None or pb.spec.session is None:
            return True
        return pa.spec.session == pb.spec.session

    def _live_members(self, gid: int) -> List[int]:
        return [pid for pid in self.groups[gid].members
                if self.processes[pid].state != EXITED]

    def is_orphaned(self, gid: int) -> bool:
        """POSIX orphaned-process-group test, virtualised.

        A group is orphaned when *no* live member has a parent that is:

        * described in the same session as that member,
        * not exited, and
        * in a *different* group.

        Conversely, if any member's parent is still in another group of the
        same session, the group is not orphaned yet.
        """
        live = self._live_members(gid)
        if not live:
            return False
        for pid in live:
            parent = self.parent_of(pid)
            if parent is None or parent not in self.processes:
                continue
            if not self._same_session(parent, pid):
                continue
            parent_proc = self.processes[parent]
            if parent_proc.state == EXITED:
                continue
            if parent_proc.spec.group == gid:
                continue
            return False
        return True

    def _sync_group_state(self, gid: int) -> None:
        """Derive the group state from its live members.

        A group counts as *stopped* only when every live member is stopped
        (that is what job control reports as a stopped job).  If only some
        members stopped -- e.g. one of them masks the stop signal -- the
        group is *mixed*: it is not fully stopped, but it is not cleanly
        running either.
        """
        group = self.groups[gid]
        live = self._live_members(gid)
        if not live:
            group.state = EXITED
            return
        states = [self.processes[pid].state for pid in live]
        if all(state == STOPPED for state in states):
            group.state = STOPPED
        elif any(state == STOPPED for state in states):
            group.state = MIXED
        else:
            group.state = RUNNING

    # -- signal helpers ----------------------------------------------------

    def _blocked_ttin(self, gid: int, pid: int) -> bool:
        return self._masks(gid, pid, SIGTTIN)

    def _blocked_ttou(self, pid: int) -> bool:
        return self.processes[pid].spec.blocks_signal(SIGTTOU)

    def _masks(self, gid: int, pid: int, signame: str) -> bool:
        """Whether ``pid`` masks ``signame``.

        ``blocks_ttin`` is a group-level shorthand for "this member masks
        SIGTTIN"; it applies to every SIGTTIN delivered to that member, not
        only to reads it initiates.
        """
        if signame == SIGTTIN and pid in self.groups[gid].spec.blocks_ttin:
            return True
        return self.processes[pid].spec.blocks_signal(signame)

    def _send_stop(self, gid: int, pid: int, signame: str,
                   signals: List[Dict[str, Any]]) -> bool:
        """Deliver one stop signal to one process and record the attempt.

        Returns ``True`` when the process is stopped as a result (either it
        just stopped, or it already was stopped).
        """
        proc = self.processes.get(pid)
        if proc is None or proc.state == EXITED:
            return False
        record: Dict[str, Any] = {"signal": signame, "pid": pid,
                                  "group": gid, "delivered": False}
        if self._masks(gid, pid, signame):
            record["reason"] = "blocked"
            signals.append(record)
            return False
        if proc.state == STOPPED:
            record["reason"] = "already_stopped"
            record["delivered"] = True
            signals.append(record)
            return True
        proc.state = STOPPED
        record["delivered"] = True
        record["reason"] = "stopped"
        signals.append(record)
        self._sync_group_state(gid)
        return True

    def _stop_group(self, gid: int, signame: str,
                    signals: List[Dict[str, Any]],
                    targets: Optional[Iterable[int]] = None) -> List[int]:
        """Send a stop signal to the whole group (or to ``targets``)."""
        members = (list(targets) if targets is not None
                   else list(self.groups[gid].members))
        stopped: List[int] = []
        for pid in members:
            if self._send_stop(gid, pid, signame, signals):
                stopped.append(pid)
        self._sync_group_state(gid)
        return stopped

    def _record_cont(self, gid: int,
                     signals: List[Dict[str, Any]]) -> List[int]:
        """Send SIGCONT to every live member; return those actually resumed."""
        resumed: List[int] = []
        for pid in self.groups[gid].members:
            proc = self.processes[pid]
            if proc.state == EXITED:
                continue
            if proc.spec.blocks_signal(SIGCONT):
                signals.append({"signal": SIGCONT, "pid": pid, "group": gid,
                                "delivered": False, "reason": "blocked"})
                continue
            signals.append({"signal": SIGCONT, "pid": pid, "group": gid,
                            "delivered": True})
            if proc.state == STOPPED:
                proc.state = RUNNING
                resumed.append(pid)
        self._sync_group_state(gid)
        return resumed

    def _record_hangup(self, gid: int,
                       signals: List[Dict[str, Any]]) -> None:
        for pid in self._live_members(gid):
            signals.append({"signal": SIGHUP, "pid": pid, "group": gid,
                            "delivered": True})

    def _continue_group(self, gid: int,
                        signals: List[Dict[str, Any]]) -> List[int]:
        # An explicit continue only resumes members.  The HUP+CONT pair is
        # tied to the moment a stopped group *becomes* orphaned and is emitted
        # by _refresh_orphans, which is what the scenario language specifies.
        return self._record_cont(gid, signals)

    def _refresh_orphans(self) -> List[Dict[str, Any]]:
        """Recompute orphan status and record stop -> orphaned transitions.

        POSIX: when a process group becomes orphaned and has stopped members,
        SIGHUP is sent to each member, then SIGCONT.  Both are recorded in
        that order, and the stopped members are resumed.  A group that was
        already orphaned when the session started (or that was orphaned while
        running and only stopped later) never makes this transition, so it
        does not get the pair.
        """
        signals: List[Dict[str, Any]] = []
        for gid, group in self.groups.items():
            was = group.orphaned
            now = self.is_orphaned(gid)
            group.orphaned = now
            if not (now and not was):
                continue
            live = self._live_members(gid)
            has_stopped = any(self.processes[pid].state == STOPPED
                              for pid in live)
            if has_stopped and not group.hung_up_announced:
                group.hung_up_announced = True
                self._record_hangup(gid, signals)
                self._record_cont(gid, signals)
        return signals

    # -- event application -------------------------------------------------

    def apply(self, event: Event) -> Dict[str, Any]:
        """Apply one event and return its observation snapshot."""
        if not isinstance(event, Event):
            raise SpecError("apply() expects an Event")

        signals: List[Dict[str, Any]] = []
        if event.kind == "write":
            detail = self._do_write(event, signals)
        elif event.kind == "read":
            detail = self._do_read(event, signals)
        elif event.kind == "input":
            self.terminal.input_buffer.extend(event.data)
            detail = {"buffered": event.data}
        elif event.kind == "stop":
            detail = self._do_stop(event, signals)
        elif event.kind == "continue":
            detail = self._do_continue(event, signals)
        elif event.kind == "foreground":
            detail = self._do_foreground(event)
        elif event.kind == "exit":
            detail = self._do_exit(event)
        elif event.kind == "terminal_flag":
            setattr(self.terminal, event.flag, event.enabled)
            detail = {"flag": event.flag, "enabled": event.enabled}
        else:  # pragma: no cover - Event.from_mapping guards this
            raise SpecError(f"unknown event {event.kind!r}")

        # Orphan transitions may be caused by any mutation (most commonly an
        # exit removing the last cross-group parent).  Their signals are
        # appended after the signals caused by the event itself.
        signals.extend(self._refresh_orphans())

        self.event_index += 1
        observation = self.observe(event, detail, signals)
        self.observations.append(observation)
        self.signal_history.extend(signals)
        return observation

    # -- individual events -------------------------------------------------

    def _known_process(self, pid: int, verb: str) -> _ProcessState:
        if pid not in self.processes:
            raise SpecError(f"{verb} from unknown pid {pid}")
        proc = self.processes[pid]
        if proc.state == EXITED:
            raise SpecError(f"{verb} from exited pid {pid}")
        return proc

    def _do_write(self, event: Event,
                  signals: List[Dict[str, Any]]) -> Dict[str, Any]:
        assert event.pid is not None
        pid = event.pid
        proc = self._known_process(pid, "write")
        gid = proc.spec.group
        detail: Dict[str, Any] = {"pid": pid, "group": gid,
                                  "bytes": len(event.data)}

        if proc.state == STOPPED:
            # A stopped process is never scheduled, so nothing is written.
            detail["outcome"] = "deferred"
            detail["reason"] = "not_scheduled"
            return detail

        if gid == self.terminal.foreground:
            detail["outcome"] = "written"
            detail["foreground"] = True
            return detail

        if not self.terminal.tostop:
            # Background writes are allowed unless the terminal sets TOSTOP.
            detail["outcome"] = "written"
            detail["background"] = True
            return detail

        if self._blocked_ttou(pid):
            # The writer masks SIGTTOU, so the background write completes; the
            # blocked signal is recorded as attempted but not delivered.
            signals.append({"signal": SIGTTOU, "pid": pid, "group": gid,
                            "delivered": False, "reason": "blocked"})
            detail["outcome"] = "written"
            detail["background"] = True
            detail["signal_blocked"] = SIGTTOU
            return detail

        stopped = self._stop_group(gid, SIGTTOU, signals)
        detail["outcome"] = "stopped"
        detail["signal"] = SIGTTOU
        detail["stopped"] = stopped
        return detail

    def _do_read(self, event: Event,
                 signals: List[Dict[str, Any]]) -> Dict[str, Any]:
        assert event.pid is not None
        pid = event.pid
        proc = self._known_process(pid, "read")
        gid = proc.spec.group
        want = event.count or 0
        detail: Dict[str, Any] = {"pid": pid, "group": gid, "requested": want,
                                  "consumed": ""}

        if proc.state == STOPPED:
            detail["outcome"] = "deferred"
            detail["reason"] = "not_scheduled"
            return detail

        if want == 0:
            detail["outcome"] = "empty"
            return detail

        if gid == self.terminal.foreground:
            available = len(self.terminal.input_buffer)
            if self.terminal.partial_reads:
                take = min(available, want)
            else:
                take = want if available >= want else 0
            if take == 0:
                # Nothing (enough) typed yet: the call has not completed and
                # therefore consumes no bytes.  The process remains running,
                # blocked in read, which is different from being stopped.
                detail["outcome"] = "blocked"
                detail["available"] = available
                return detail
            consumed = "".join(self.terminal.input_buffer[:take])
            del self.terminal.input_buffer[:take]
            detail["consumed"] = consumed
            detail["outcome"] = "consumed"
            detail["foreground"] = True
            detail["available"] = len(self.terminal.input_buffer)
            return detail

        # Background read.
        if self._blocked_ttin(gid, pid):
            signals.append({"signal": SIGTTIN, "pid": pid, "group": gid,
                            "delivered": False, "reason": "blocked"})
            detail["outcome"] = "error"
            detail["errno"] = "EIO"
            detail["signal_blocked"] = SIGTTIN
            return detail

        if self.groups[gid].orphaned:
            detail["outcome"] = "error"
            detail["errno"] = "EIO"
            detail["orphaned"] = True
            return detail

        # A background read stops the whole group, not just the reader.
        stopped = self._stop_group(gid, SIGTTIN, signals)
        detail["outcome"] = "stopped"
        detail["signal"] = SIGTTIN
        detail["stopped"] = stopped
        return detail

    def _do_stop(self, event: Event,
                 signals: List[Dict[str, Any]]) -> Dict[str, Any]:
        assert event.gid is not None
        gid = event.gid
        if gid not in self.groups:
            raise SpecError(f"stop of unknown group {gid}")
        stopped = self._stop_group(gid, SIGTSTP, signals)
        return {"group": gid, "signal": SIGTSTP, "stopped": stopped}

    def _do_continue(self, event: Event,
                     signals: List[Dict[str, Any]]) -> Dict[str, Any]:
        assert event.gid is not None
        gid = event.gid
        if gid not in self.groups:
            raise SpecError(f"continue of unknown group {gid}")
        resumed = self._continue_group(gid, signals)
        return {"group": gid, "resumed": resumed}

    def _do_foreground(self, event: Event) -> Dict[str, Any]:
        assert event.gid is not None
        gid = event.gid
        if gid not in self.groups:
            raise SpecError(f"foreground transfer to unknown group {gid}")
        if self.groups[gid].state == EXITED:
            raise SpecError(f"cannot foreground finished group {gid}")
        previous = self.terminal.foreground
        self.terminal.foreground = gid
        # Transfer does not continue the group; "foreground" and "continue"
        # are two independent steps, so a stopped group stays stopped.
        return {"group": gid, "previous": previous}

    def _do_exit(self, event: Event) -> Dict[str, Any]:
        assert event.pid is not None
        pid = event.pid
        if pid not in self.processes:
            raise SpecError(f"exit of unknown pid {pid}")
        proc = self.processes[pid]
        if proc.state == EXITED:
            raise SpecError(f"pid {pid} already exited")
        gid = proc.spec.group
        proc.state = EXITED
        live = self._live_members(gid)
        # The group leader may exit while another pipeline member keeps the
        # group alive: the gid is not reused and the group stays in the model.
        self._sync_group_state(gid)
        return {"pid": pid, "group": gid, "members_left": live,
                "group_finished": not live}

    # -- observation -------------------------------------------------------

    def observe(self, event: Optional[Event] = None,
                detail: Optional[Dict[str, Any]] = None,
                signals: Optional[List[Dict[str, Any]]] = None
                ) -> Dict[str, Any]:
        """Build a deterministic snapshot of the whole session."""
        groups: Dict[str, Any] = {}
        for gid in sorted(self.groups):
            group = self.groups[gid]
            groups[str(gid)] = {
                "state": group.state,
                "foreground": gid == self.terminal.foreground,
                "orphaned": group.orphaned,
                "members": {str(pid): self.processes[pid].state
                            for pid in group.members},
            }
        return {
            "event": self.event_index,
            "event_type": event.kind if event else None,
            "detail": detail or {},
            "foreground_group": self.terminal.foreground,
            "groups": groups,
            "processes": {
                str(pid): {
                    "state": proc.state,
                    "group": proc.spec.group,
                    "session": proc.spec.session,
                    "parent": proc.spec.parent,
                }
                for pid, proc in sorted(self.processes.items())
            },
            "signals": signals or [],
            "signal_history": list(self.signal_history) + list(signals or []),
            "terminal": {
                "tostop": self.terminal.tostop,
                "unconsumed_input": "".join(self.terminal.input_buffer),
                "unconsumed_length": len(self.terminal.input_buffer),
            },
        }

    # -- sequence driver ---------------------------------------------------

    def run(self, events: Iterable[Mapping[str, Any]]
            ) -> List[Dict[str, Any]]:
        """Apply raw event mappings in order, returning observations."""
        results = []
        for index, raw in enumerate(events, start=1):
            results.append(self.apply(Event.from_mapping(raw, index)))
        return results


def describe_event(event: Event) -> Dict[str, Any]:
    """Public, JSON-friendly view of an event (useful for diagnostics)."""
    out: Dict[str, Any] = {"seq": event.seq, "type": event.kind}
    for name in ("pid", "gid", "data", "count", "flag", "enabled"):
        value = getattr(event, name)
        if value is not None and value != "":
            out[name] = value
    return out
