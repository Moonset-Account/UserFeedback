"""Exception types for the type-resolution module.

The resolver itself reports "no feasible signature" vs "multiple optimal
solutions" through :class:`~type_resolver.resolver.ResolutionResult` statuses;
the exceptions here are used for malformed inputs and for the optional
convenience helpers that prefer to raise.
"""

from __future__ import annotations

from typing import Any


class TypeResolverError(Exception):
    """Base class for all errors raised by :mod:`type_resolver`."""


class GraphError(TypeResolverError):
    """A conversion graph is malformed (bad numbering, negative cost, ...)."""


class SignatureDefinitionError(TypeResolverError):
    """A signature violates the supported shape (e.g. several variables)."""


class QueryShapeError(TypeResolverError):
    """The query expression is malformed (conflicting placeholder hints, ...)."""


class NoFeasibleSignatureError(TypeResolverError):
    """No signature / placeholder typing / conversion combination is feasible."""


class AmbiguousResolutionError(TypeResolverError):
    """A unique solution was requested but several optimal solutions exist."""

    def __init__(self, message: str, solutions: list[Any] | None = None):
        super().__init__(message)
        self.solutions = solutions or []


class GreedySharedParameterConflict(TypeResolverError):
    """The naive per-subtree greedy strategy bound one placeholder to two types.

    ``bindings`` maps a placeholder name to a description of the conflicting
    subtree bindings::

        {"p": {"first": ("arg0", Scalar("int")),
               "conflicts": [(1, Scalar("float"))]}}
    """

    def __init__(self, message: str, bindings: dict[str, Any]):
        super().__init__(message)
        self.bindings = bindings
