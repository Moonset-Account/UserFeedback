"""The aggregation engine: folds lifecycle events into an exception tree."""

from __future__ import annotations

from typing import Any, Iterable

from .errors import (
    ErrorTree,
    ExternalCancellation,
    InternalCancellation,
    MalformedEventStream,
)
from .events import CleanupDone, Created, ExternalCancel, Raised, ScopeClosed

__all__ = ["ScopeAggregator", "aggregate_events"]


class _Node:
    __slots__ = (
        "node_id",
        "parent",
        "is_scope",
        "creation_index",
        "children",
        "own_errors",
        "external_cancelled",
        "finished",
        "closed",
    )

    def __init__(
        self, node_id: Any, parent: "_Node | None", is_scope: bool, index: int
    ) -> None:
        self.node_id = node_id
        self.parent = parent
        self.is_scope = is_scope
        self.creation_index = index
        self.children: list[_Node] = []
        # Body errors, external-cancellation leaves and cleanup errors, in the
        # exact order their events arrived (already de-duplicated).
        self.own_errors: list[BaseException] = []
        self.external_cancelled = False
        self.finished = False
        self.closed = False


class ScopeAggregator:
    """Incrementally fold an event transcript into an exception tree.

    Usage::

        agg = ScopeAggregator()
        for event in transcript:
            agg.feed(event)
        tree = agg.result()          # ErrorTree, bare exception, or None
    """

    def __init__(self) -> None:
        self._nodes: dict[Any, _Node] = {}
        self._root: _Node | None = None
        self._creation_counter = 0
        # Root-cause de-duplication.
        self._seen_error_ids: set[int] = set()
        self._seen_cause_tokens: set[Any] = set()
        # leaf exception id -> id of the node whose subtree owns it.
        self._owner_of: dict[int, Any] = {}
        # Internal cancellations synthesized at scope close (absorbed leaves).
        self._internal: dict[Any, InternalCancellation] = {}

    # -- public API -------------------------------------------------------

    def feed(self, event: Any) -> None:
        """Apply one lifecycle event."""
        if isinstance(event, Created):
            self._on_created(event)
        elif isinstance(event, Raised):
            self._on_raised(event)
        elif isinstance(event, ExternalCancel):
            self._on_external_cancel(event)
        elif isinstance(event, CleanupDone):
            self._on_cleanup_done(event)
        elif isinstance(event, ScopeClosed):
            self._on_scope_closed(event)
        else:
            raise MalformedEventStream(f"unknown event type: {event!r}")

    def result(self, node_id: Any = None) -> Any:
        """Return the pruned exception tree of ``node_id`` (default: root).

        The result is an :class:`ErrorTree`, a bare :class:`BaseException`
        when the subtree contains exactly one leaf, or ``None`` on success.
        Raises :class:`MalformedEventStream` if the transcript is incomplete.
        """
        node = self._root if node_id is None else self._require_node(node_id)
        if node is None:
            raise MalformedEventStream("no root scope was ever created")
        if not node.is_scope or not node.closed:
            raise MalformedEventStream(
                f"scope {node.node_id!r} was not closed before reading result"
            )
        self._require_complete(node)
        return self._outcome(node)

    # -- observability ----------------------------------------------------

    def owner_of(self, error: BaseException) -> Any:
        """Return the id of the node whose subtree owns ``error``."""
        try:
            return self._owner_of[id(error)]
        except KeyError:
            raise MalformedEventStream("error is not part of the tree") from None

    def internal_cancellation(self, node_id: Any) -> InternalCancellation | None:
        """Return the absorbed internal cancellation recorded for a task."""
        return self._internal.get(node_id)

    def internal_cancellations(self) -> dict[Any, InternalCancellation]:
        """All synthesized internal cancellations, keyed by node id."""
        return dict(self._internal)

    def externally_cancelled(self, node_id: Any) -> bool:
        """Whether ``node_id`` was reached by an external cancellation event."""
        return self._require_node(node_id).external_cancelled

    def is_finished(self, node_id: Any) -> bool:
        """Whether the task reported cleanup completion."""
        return self._require_node(node_id).finished

    def is_closed(self, node_id: Any) -> bool:
        """Whether the scope reported closure."""
        return self._require_node(node_id).closed

    def creation_order(self, node_id: Any) -> int:
        """The 0-based creation index of a node."""
        return self._require_node(node_id).creation_index

    def descendants(self, node_id: Any) -> list[Any]:
        """All descendant node ids in creation order (depth-first)."""
        node = self._root if node_id is None else self._require_node(node_id)
        return [n.node_id for n in self._descendants(node)]

    # -- event handlers ---------------------------------------------------

    def _on_created(self, event: Created) -> None:
        if event.node_id in self._nodes:
            raise MalformedEventStream(
                f"duplicate Created for node {event.node_id!r}"
            )
        if event.parent_id is None:
            if self._root is not None:
                raise MalformedEventStream("a root scope already exists")
            if not event.is_scope:
                raise MalformedEventStream("the root node must be a scope")
            parent = None
        else:
            parent = self._nodes.get(event.parent_id)
            if parent is None:
                raise MalformedEventStream(
                    f"unknown parent {event.parent_id!r} for node "
                    f"{event.node_id!r}"
                )
            if not parent.is_scope:
                raise MalformedEventStream(
                    f"parent {parent.node_id!r} of {event.node_id!r} is a task, "
                    "not a scope"
                )
            if parent.closed:
                raise MalformedEventStream(
                    f"node {event.node_id!r} created after scope "
                    f"{parent.node_id!r} closed"
                )
        node = _Node(
            event.node_id, parent, event.is_scope, self._creation_counter
        )
        self._creation_counter += 1
        self._nodes[event.node_id] = node
        if parent is None:
            self._root = node
        else:
            parent.children.append(node)

    def _on_raised(self, event: Raised) -> None:
        node = self._require_node(event.node_id)
        if node.finished or node.closed:
            raise MalformedEventStream(
                f"Raised on finished/closed node {node.node_id!r}"
            )
        # The same root-cause object appears at most once in the whole tree.
        if id(event.error) in self._seen_error_ids:
            return
        self._seen_error_ids.add(id(event.error))
        node.own_errors.append(event.error)
        self._owner_of[id(event.error)] = node.node_id

    def _on_external_cancel(self, event: ExternalCancel) -> None:
        node = self._require_node(event.node_id)
        if node.finished or node.closed:
            raise MalformedEventStream(
                f"ExternalCancel on finished/closed node {node.node_id!r}"
            )
        node.external_cancelled = True
        token = event if event.cause is None else event.cause
        # All observations of one external cancellation share one root-cause
        # leaf, which stays on the first node that observed it.
        if token in self._seen_cause_tokens:
            return
        self._seen_cause_tokens.add(token)
        leaf = ExternalCancellation(
            f"external cancellation of {node.node_id!r}"
        )
        node.own_errors.append(leaf)
        self._owner_of[id(leaf)] = node.node_id

    def _on_cleanup_done(self, event: CleanupDone) -> None:
        node = self._require_node(event.node_id)
        if node.is_scope:
            raise MalformedEventStream(
                f"CleanupDone on scope {node.node_id!r}; scopes use ScopeClosed"
            )
        if node.finished:
            raise MalformedEventStream(
                f"duplicate CleanupDone for task {node.node_id!r}"
            )
        node.finished = True
        if event.error is not None:
            # A cleanup failure is a new root cause, kept inside this task's
            # subtree (appended after its body errors).
            if id(event.error) in self._seen_error_ids:
                return
            self._seen_error_ids.add(id(event.error))
            node.own_errors.append(event.error)
            self._owner_of[id(event.error)] = node.node_id

    def _on_scope_closed(self, event: ScopeClosed) -> None:
        node = self._require_node(event.node_id)
        if not node.is_scope:
            raise MalformedEventStream(
                f"ScopeClosed on task {node.node_id!r}"
            )
        if node.closed:
            raise MalformedEventStream(
                f"duplicate ScopeClosed for scope {node.node_id!r}"
            )
        self._require_complete(node)
        node.closed = True
        # Once the scope has any failure, still-error-free descendants are
        # torn down: that is *internal* cancellation, attributed to the
        # scope's first failure leaf and absorbed.
        cause = self._first_failure_leaf(node)
        if cause is not None:
            for descendant in self._descendants(node):
                if descendant.is_scope:
                    continue
                if descendant.node_id in self._internal:
                    continue
                if descendant.own_errors or descendant.external_cancelled:
                    continue
                self._internal[descendant.node_id] = InternalCancellation(
                    descendant.node_id, cause
                )

    # -- internals --------------------------------------------------------

    def _require_node(self, node_id: Any) -> _Node:
        node = self._nodes.get(node_id)
        if node is None:
            raise MalformedEventStream(f"unknown node {node_id!r}")
        return node

    def _require_complete(self, scope: _Node) -> None:
        for descendant in self._descendants(scope):
            if descendant.is_scope:
                if not descendant.closed:
                    raise MalformedEventStream(
                        f"scope {descendant.node_id!r} not closed before "
                        f"enclosing scope {scope.node_id!r} closes"
                    )
            elif not descendant.finished:
                raise MalformedEventStream(
                    f"task {descendant.node_id!r} did not finish cleanup "
                    f"before scope {scope.node_id!r} closes"
                )

    def _descendants(self, node: _Node) -> list[_Node]:
        out: list[_Node] = []
        for child in node.children:  # children already in creation order
            out.append(child)
            out.extend(self._descendants(child))
        return out

    def _first_failure_leaf(self, node: _Node) -> BaseException | None:
        if node.own_errors:
            return node.own_errors[0]
        for child in node.children:
            leaf = self._first_failure_leaf(child)
            if leaf is not None:
                return leaf
        return None

    def _outcome(self, node: _Node) -> Any:
        """Build the subtree result of one node.

        Only *scopes* introduce a group layer.  A task's errors (body error,
        external-cancellation leaf and possible cleanup error) are flat leaves
        inside its enclosing scope's group, so a task never creates a wrapper;
        ownership of each leaf is still tracked separately via ``owner_of``.
        """
        if not node.is_scope:
            # A task contributes its own leaves directly; multiple errors stay
            # ordered and will be grouped by the parent scope if needed.
            return list(node.own_errors)

        entries: list[Any] = list(node.own_errors)
        for child in node.children:
            child_outcome = self._outcome(child)
            if isinstance(child_outcome, list):
                entries.extend(child_outcome)
            elif child_outcome is not None:
                entries.append(child_outcome)
        if not entries:
            return None
        # Flatten a single bare leaf; never emit empty/singleton wrappers.
        if len(entries) == 1 and isinstance(entries[0], BaseException):
            return entries[0]
        return ErrorTree(node.node_id, entries)


def aggregate_events(
    events: Iterable[Any], root_id: Any = "root"
) -> tuple[Any, ScopeAggregator]:
    """Functional one-shot entry point.

    A root scope named ``root_id`` is created automatically; the events only
    need to describe its children.  Returns ``(tree, aggregator)`` where
    ``tree`` is an :class:`ErrorTree`, a bare exception or ``None``.
    """
    aggregator = ScopeAggregator()
    aggregator.feed(Created(node_id=root_id, parent_id=None, is_scope=True))
    for event in events:
        aggregator.feed(event)
    aggregator.feed(ScopeClosed(node_id=root_id))
    return aggregator.result(root_id), aggregator
