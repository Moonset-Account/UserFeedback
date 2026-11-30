"""Lifecycle events that feed the aggregation engine.

An event stream is an ordered, deterministic transcript of what happened to a
tree of tasks and scopes at runtime.  The engine never executes anything; it
only folds this transcript into an exception tree.

Node identifiers are arbitrary hashable values chosen by the caller (ints,
strings, ...).  The node with ``parent_id=None`` is the root scope.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "Created",
    "Raised",
    "ExternalCancel",
    "CleanupDone",
    "ScopeClosed",
]


@dataclass(frozen=True)
class Created:
    """A task (``is_scope=False``) or nested scope (``is_scope=True``) starts.

    ``parent_id`` references an already-created scope.  The relative order of
    ``Created`` events inside one parent defines the stable creation order used
    everywhere in the output tree.
    """

    node_id: Any
    parent_id: Any = None
    is_scope: bool = False


@dataclass(frozen=True)
class Raised:
    """A task/scope body failed with ``error``.

    The same exception instance delivered twice is the same root cause and is
    recorded only once.
    """

    node_id: Any
    error: BaseException


@dataclass(frozen=True)
class ExternalCancel:
    """The *outside world* cancelled ``node_id``.

    Several events may describe one external cancellation (e.g. the scope and
    one of its children both observe it).  Events carrying the same
    ``cause`` token collapse into a single :class:`ExternalCancellation`
    root-cause leaf.  When ``cause`` is omitted the event object itself is the
    token, so two distinct events remain two distinct cancellations.
    """

    node_id: Any
    cause: Any = field(default=None)


@dataclass(frozen=True)
class CleanupDone:
    """A task finished its cleanup phase.

    If cleanup itself failed, pass the exception as ``error``; that error stays
    in the subtree of this task.  Every task must report exactly one
    ``CleanupDone`` before its enclosing scope closes.
    """

    node_id: Any
    error: BaseException | None = None


@dataclass(frozen=True)
class ScopeClosed:
    """A scope reaches its closing/join point.

    All descendant tasks must have reported :class:`CleanupDone` and all
    descendant scopes their own :class:`ScopeClosed` first.  At this point the
    engine synthesizes internal cancellation for any still-error-free
    descendant when the scope already has a failure in its tree.
    """

    node_id: Any
