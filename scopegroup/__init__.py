"""Structured-concurrency exception aggregation (event driven).

The module reconstructs the exception tree of a set of nested concurrent
tasks/scopes from a deterministic stream of lifecycle events:

* :class:`Created`         -- a task or nested scope was created
* :class:`Raised`          -- a task/scope body raised an exception
* :class:`ExternalCancel`  -- the outside world cancelled a task/scope
* :class:`CleanupDone`     -- a task finished cleanup (cleanup may itself fail)
* :class:`ScopeClosed`     -- a scope is closing (join point)

Design contract (see README.md for the full rationale):

1. *External* cancellation (an explicit :class:`ExternalCancel` event) is a
   first-class root cause and yields one :class:`ExternalCancellation` leaf.
   *Internal* cancellation, i.e. the teardown of still-running siblings once a
   sibling has already failed, is synthesized by the aggregator, attributed to
   that failure and absorbed -- it never appears as a leaf.
2. The same root cause appears exactly once.  Identical exception objects and
   cancellation events sharing a cause token are de-duplicated.
3. Errors raised while running cleanup are kept inside the subtree of the
   task whose cleanup failed.
4. Every level of the tree orders its entries by task *creation* order, even
   when two siblings finish on the same beat.
5. Empty wrapper groups are pruned; a group containing a single bare leaf is
   flattened to that leaf, so the output never carries empty/redundant layers.
"""

from .events import CleanupDone, Created, ExternalCancel, Raised, ScopeClosed
from .errors import (
    ErrorTree,
    ExternalCancellation,
    InternalCancellation,
    MalformedEventStream,
    StructuredError,
    drain,
    reraise,
    split_tree,
)
from .aggregator import ScopeAggregator, aggregate_events

__all__ = [
    # events
    "Created",
    "Raised",
    "ExternalCancel",
    "CleanupDone",
    "ScopeClosed",
    # errors / tree
    "StructuredError",
    "ExternalCancellation",
    "InternalCancellation",
    "MalformedEventStream",
    "ErrorTree",
    # engine
    "ScopeAggregator",
    "aggregate_events",
    # handlers
    "split_tree",
    "drain",
    "reraise",
]
