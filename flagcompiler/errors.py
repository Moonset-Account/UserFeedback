"""Exceptions for the multi-value feature flag compiler.

All errors raised by :mod:`flagcompiler` derive from
:class:`FlagCompilerError`, so callers can catch the whole family with one
``except`` clause while still handling specific failure modes.
"""

from __future__ import annotations

from typing import Any


class FlagCompilerError(Exception):
    """Base class for every error raised by the compiler."""


class ConfigError(FlagCompilerError):
    """The version / attribute / rule configuration is invalid."""


class ContextError(FlagCompilerError):
    """A concrete context does not match the declared attribute schema."""


class NoMatchingRuleError(FlagCompilerError):
    """A flag has no matching rule and no ``default`` fallback.

    This is a runtime error for one concrete context; the bulk comparison
    records such outcomes separately instead of crashing the whole analysis.
    """

    def __init__(self, flag_name: str, context: dict[str, Any], rule_count: int):
        self.flag_name = flag_name
        self.context = dict(context)
        self.rule_count = rule_count
        super().__init__(
            f"flag {flag_name!r}: none of its {rule_count} rule(s) matched "
            f"for context {self.context!r} and no default variant is set"
        )


class ReferenceCycleError(FlagCompilerError):
    """A reference cycle was actually traversed while evaluating a context.

    The cycle is *lazy*: merely declaring a cyclic reference graph does not
    raise.  This exception is raised only when recursive evaluation re-enters a
    flag that is already on the evaluation stack.

    Attributes:
        cycle_path: Flag names in traversal order, with the first flag
            repeated at the end, e.g. ``("a", "b", "a")``.
        cycle: The simple cycle nodes without the repeated closing name,
            e.g. ``("a", "b")``.
        context: The concrete context that triggered the cycle (when known).
    """

    def __init__(self, cycle_path: tuple[str, ...], context: dict[str, Any] | None = None):
        self.cycle_path = tuple(cycle_path)
        self.cycle = tuple(cycle_path[:-1]) if cycle_path else ()
        self.context = dict(context) if context is not None else None
        chain = " -> ".join(self.cycle_path)
        super().__init__(f"reachable reference cycle detected: {chain}")
