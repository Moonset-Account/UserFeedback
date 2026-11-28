"""Trace events.

A trace is a finite, explicitly ordered sequence of events that describes one
concrete schedule of cooperating tasks.  Two event families exist.

Scheduler events
    ``spawn TASK``    the task exists and is runnable.  Once per task.
    ``run TASK``      TASK begins to run from an empty stack; the single-core
                      scheduler must be idle.  A task with retained frames is
                      brought back with ``resume`` instead, never ``run``.
    ``pause TASK``    TASK yields: its live frames move to the retained area.
                      They keep occupying memory -- only the running area is
                      emptied.  The scheduler becomes idle.
    ``resume TASK``   TASK's retained frames move back to its running area and
                      it runs again.  Nothing is pushed or duplicated.
    ``exit TASK``     TASK is done.  It must hold no live frames (every frame
                      returned exactly once) and must not be running.

Stack events (these act on the task that currently runs)
    ``enter CALL``    normal call: push ``CALL``'s frame.
    ``tail CALL``     tail call: overwrite the current top frame with ``CALL``'s
                      frame instead of pushing.  The overwritten call's frame is
                      not released here; it is released when the replacement
                      returns, exactly once.
    ``branch CALL BR``  select branch ``BR`` of callback ``CALL`` and push it like
                      a normal call.  At most one branch of a callback group may
                      be live at a time (scope configurable on the description).
    ``return``        pop exactly one frame.  After a tail replacement this pops
                      the replacement frame, which satisfies the original call.
    ``expect N``      assert that the total occupied memory equals N bytes.

Input formats accepted by :func:`parse_events`
-----------------------------------------------
* one command per line, or several separated by ``;``::

      run A; enter work; pause A

* a list of command strings;
* a list of tuples such as ``[("run", "A"), ("enter", "work"), ("return",)]``.

Text after ``#`` (outside of a task/call token) is a comment.  Blank lines and
blank commands are ignored.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Sequence, Tuple, Union

from .errors import InvalidEventError

SPAWN = "spawn"
RUN = "run"
PAUSE = "pause"
RESUME = "resume"
EXIT = "exit"
ENTER = "enter"
TAIL = "tail"
BRANCH = "branch"
RETURN = "return"
EXPECT = "expect"

SCHEDULER_EVENTS = frozenset({SPAWN, RUN, PAUSE, RESUME, EXIT})
STACK_EVENTS = frozenset({ENTER, TAIL, BRANCH, RETURN})
EVENT_KINDS = SCHEDULER_EVENTS | STACK_EVENTS | {EXPECT}

ARITY = {
    SPAWN: 1,
    RUN: 1,
    PAUSE: 1,
    RESUME: 1,
    EXIT: 1,
    ENTER: 1,
    TAIL: 1,
    BRANCH: 2,
    RETURN: 0,
    EXPECT: 1,
}


@dataclass(frozen=True)
class Event:
    """One validated trace event.

    ``seq`` is the 1-based position of the event in the trace, kept so error
    messages and reports can point at ``the first event that exceeded``.
    """

    kind: str
    task: "str | None" = None
    call: "str | None" = None
    branch: "str | None" = None
    amount: "int | None" = None
    seq: int = 0

    def describe(self) -> str:
        parts: List[str] = [self.kind]
        if self.task is not None:
            parts.append(self.task)
        if self.call is not None:
            parts.append(self.call)
        if self.branch is not None:
            parts.append(self.branch)
        if self.amount is not None:
            parts.append(str(self.amount))
        return " ".join(parts)


def _as_int(value, what: str) -> int:
    if isinstance(value, bool):
        raise InvalidEventError(f"{what} must be an integer, got a bool")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip(), 10)
        except ValueError:
            raise InvalidEventError(f"{what} must be an integer, got {value!r}") from None
    raise InvalidEventError(f"{what} must be an integer, got {value!r}")


def _tokens(raw) -> List[str]:
    """Flatten a raw event into whitespace-free tokens."""
    if isinstance(raw, str):
        return raw.split()
    if isinstance(raw, (list, tuple)):
        tokens: List[str] = []
        for item in raw:
            if not isinstance(item, str):
                raise InvalidEventError(
                    f"event field {item!r} is not a string"
                )
            tokens.extend(item.split())
        return tokens
    raise InvalidEventError(
        f"an event must be a string or a tuple of strings, got {type(raw).__name__}"
    )


def _parse_one(raw, seq: int) -> Event:
    tokens = _tokens(raw)
    if not tokens:
        raise InvalidEventError(f"event #{seq}: empty event")

    kind = tokens[0]
    args = tokens[1:]
    if kind not in EVENT_KINDS:
        raise InvalidEventError(
            f"event #{seq}: unknown event {kind!r}; expected one of "
            f"{', '.join(sorted(EVENT_KINDS))}"
        )

    arity = ARITY[kind]
    if len(args) != arity:
        raise InvalidEventError(
            f"event #{seq}: {kind!r} expects {arity} argument(s), got {len(args)}"
        )

    if kind in SCHEDULER_EVENTS:
        task = args[0]
        if not task:
            raise InvalidEventError(f"event #{seq}: empty task name")
        return Event(kind, task=task, seq=seq)

    if kind in (ENTER, TAIL):
        call = args[0]
        if not call:
            raise InvalidEventError(f"event #{seq}: empty call name")
        return Event(kind, call=call, seq=seq)

    if kind == BRANCH:
        call, branch = args
        if not call or not branch:
            raise InvalidEventError(
                f"event #{seq}: branch needs both a call and a branch name"
            )
        return Event(BRANCH, call=call, branch=branch, seq=seq)

    if kind == RETURN:
        return Event(RETURN, seq=seq)

    # kind == EXPECT
    amount = _as_int(args[0], f"event #{seq}: expect amount")
    if amount < 0:
        raise InvalidEventError(f"event #{seq}: expect amount must be >= 0")
    return Event(EXPECT, amount=amount, seq=seq)


def _strip_comment(text: str) -> str:
    return text.split("#", 1)[0]


def _expand(source) -> List[object]:
    if isinstance(source, str):
        raws: List[object] = []
        for line in source.splitlines():
            line = _strip_comment(line)
            if line.strip():
                raws.append(line)
        return raws

    if isinstance(source, (list, tuple)):
        raws = []
        for item in source:
            if isinstance(item, str):
                for line in item.splitlines():
                    line = _strip_comment(line)
                    if line.strip():
                        raws.append(line)
            else:
                raws.append(item)
        return raws

    raise InvalidEventError(
        f"trace must be a string or a sequence of events, got {type(source).__name__}"
    )


def parse_events(source: Union[str, Sequence]) -> List[Event]:
    """Parse ``source`` into a list of validated :class:`Event` objects."""
    events: List[Event] = []
    seq = 0
    for raw in _expand(source):
        if isinstance(raw, str) and ";" in raw:
            pieces: List[object] = [piece for piece in raw.split(";") if piece.strip()]
        else:
            pieces = [raw]
        for piece in pieces:
            seq += 1
            events.append(_parse_one(piece, seq))
    return events
