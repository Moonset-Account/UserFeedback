"""Exception types, the immutable exception tree and handler helpers."""

from __future__ import annotations

from typing import Any, Callable, Iterable

__all__ = [
    "StructuredError",
    "ExternalCancellation",
    "InternalCancellation",
    "MalformedEventStream",
    "ErrorTree",
    "split_tree",
    "drain",
    "reraise",
]


class StructuredError(Exception):
    """Base class for every error produced by this package."""


class ExternalCancellation(StructuredError):
    """A cancellation requested from outside the failing scope.

    It is a genuine root cause: external cancellations are never absorbed.
    """


class InternalCancellation(StructuredError):
    """Recorded for observability only when a sibling failure tears a node down.

    Internal cancellations are attributed to the first failure of their
    enclosing scope and are *absorbed* -- they never become tree leaves.
    ``cause`` holds the leaf exception they were attributed to.
    """

    def __init__(self, node_id: Any, cause: BaseException) -> None:
        super().__init__(f"node {node_id!r} internally cancelled")
        self.node_id = node_id
        self.cause = cause


class MalformedEventStream(StructuredError):
    """The event transcript violates the lifecycle ordering rules."""


class ErrorTree:
    """An immutable node of the aggregated exception tree.

    A group node owns an ordered, de-duplicated list of ``errors``.  Entries
    are either bare :class:`BaseException` leaves or nested :class:`ErrorTree`
    groups.  Empty groups and single-bare-leaf groups never exist: the engine
    prunes/flattens them while building the tree, and :meth:`split` applies the
    same rule to its results.
    """

    __slots__ = ("owner_id", "errors")

    def __init__(self, owner_id: Any, errors: Iterable[Any]) -> None:
        self.owner_id = owner_id
        self.errors: list[Any] = list(errors)

    # -- inspection -------------------------------------------------------

    def leaves(self) -> list[BaseException]:
        """All bare leaf exceptions in depth-first order."""
        out: list[BaseException] = []
        for entry in self.errors:
            if isinstance(entry, ErrorTree):
                out.extend(entry.leaves())
            else:
                out.append(entry)
        return out

    def split(
        self, predicate: Callable[[BaseException], bool]
    ) -> "tuple[Any, Any]":
        """Partition the tree into ``(matched, remaining)``.

        Mirrors ``ExceptionGroup.split``:

        * every leaf for which ``predicate`` is true goes to the matched tree;
        * every other leaf goes to the remaining tree;
        * group topology and creation order are preserved on both sides;
        * empty/redundant layers are pruned, so either side may be ``None`` or
          a bare leaf instead of an :class:`ErrorTree`.
        """
        matched, remaining = self._partition(predicate)
        return _prune(self.owner_id, matched), _prune(self.owner_id, remaining)

    def _partition(
        self, predicate: Callable[[BaseException], bool]
    ) -> "tuple[list[Any], list[Any]]":
        matched: list[Any] = []
        remaining: list[Any] = []
        for entry in self.errors:
            if isinstance(entry, ErrorTree):
                m, r = entry._partition(predicate)
                if m:
                    matched.append(ErrorTree(entry.owner_id, m))
                if r:
                    remaining.append(ErrorTree(entry.owner_id, r))
            elif predicate(entry):
                matched.append(entry)
            else:
                remaining.append(entry)
        return matched, remaining

    # -- dunder -----------------------------------------------------------

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ErrorTree):
            return NotImplemented
        return self.owner_id == other.owner_id and self.errors == other.errors

    def __repr__(self) -> str:
        return f"ErrorTree(owner_id={self.owner_id!r}, errors={self.errors!r})"

    def __str__(self) -> str:
        lines = [f"ErrorTree(owner={self.owner_id!r}):"]
        self._render(lines, 1)
        return "\n".join(lines)

    def _render(self, lines: list[str], depth: int) -> None:
        indent = "  " * depth
        for entry in self.errors:
            if isinstance(entry, ErrorTree):
                lines.append(f"{indent}scope {entry.owner_id!r}:")
                entry._render(lines, depth + 1)
            else:
                lines.append(f"{indent}- {type(entry).__name__}: {entry}")


def _prune(owner_id: Any, entries: list[Any]) -> Any:
    """Drop empty groups and flatten a single bare leaf into that leaf."""
    if not entries:
        return None
    if len(entries) == 1 and not isinstance(entries[0], ErrorTree):
        return entries[0]
    return ErrorTree(owner_id, entries)


def split_tree(
    tree: Any, predicate: Callable[[BaseException], bool]
) -> "tuple[Any, Any]":
    """Module-level variant of :meth:`ErrorTree.split` accepting bare leaves.

    Returns ``(matched, remaining)``; each element is an :class:`ErrorTree`,
    a bare :class:`BaseException`, or ``None`` when that side is empty.
    """
    if tree is None:
        return None, None
    if isinstance(tree, ErrorTree):
        return tree.split(predicate)
    # Bare leaf.
    return (tree, None) if predicate(tree) else (None, tree)


def drain(
    tree: Any,
    predicate: Callable[[BaseException], bool],
    handler: Callable[[list[BaseException]], None] | None = None,
) -> Any:
    """Take matching leaves out of ``tree`` and return the remaining tree.

    The matched leaves (in stable depth-first order) are handed to ``handler``
    if one is supplied; the returned value is everything that must still be
    re-raised, pruned by the same rules as :meth:`ErrorTree.split`.
    """
    matched, remaining = split_tree(tree, predicate)
    if handler is not None and matched is not None:
        leaves = matched.leaves() if isinstance(matched, ErrorTree) else [matched]
        handler(leaves)
    return remaining


def reraise(tree: Any) -> None:
    """Raise ``tree`` if it carries anything; ``None`` is a no-op."""
    if tree is None:
        return
    if isinstance(tree, ErrorTree):
        # ExceptionGroup keeps the same nesting topology and leaf order.
        raise ExceptionGroup(  # noqa: B904 - intentional translation
            f"structured errors under {tree.owner_id!r}",
            [_to_native(e) for e in tree.errors],
        )
    raise tree


def _to_native(entry: Any) -> BaseException:
    if isinstance(entry, ErrorTree):
        return ExceptionGroup(
            f"scope {entry.owner_id!r}",
            [_to_native(e) for e in entry.errors],
        )
    return entry
