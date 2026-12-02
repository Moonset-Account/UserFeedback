"""Exception types for the variable restoration library.

All errors raised by :mod:`varrestore` derive from :class:`VarRestoreError`,
so callers can catch the whole family with a single ``except`` clause.
"""

from __future__ import annotations

from typing import Any


class VarRestoreError(Exception):
    """Base class for every error raised by ``varrestore``."""


class LocationNotFoundError(VarRestoreError):
    """No location entry matches the variable / PC / inline instance key.

    The half-open interval rule is ``start <= pc < end``; an address equal to
    an interval's *end* belongs to the next interval (or to no interval if no
    next entry starts there).
    """

    def __init__(
        self,
        name: str,
        pc: int,
        inline_path: tuple[Any, ...],
        *,
        available: list[str] | None = None,
    ) -> None:
        self.name = name
        self.pc = pc
        self.inline_path = inline_path
        self.available = available or []
        path_repr = "/".join(str(part) for part in inline_path) or "<root>"
        msg = (
            f"no location for variable {name!r} at pc=0x{pc:x} "
            f"with inline instance path [{path_repr}]"
        )
        if self.available:
            msg += "; known variables: " + ", ".join(self.available)
        super().__init__(msg)


class AmbiguousLocationError(VarRestoreError):
    """More than one location entry matches the same selection key.

    A well-formed table gives exactly one match for ``(name, pc, inline_path)``
    because intervals are half-open and should be disjoint.
    """

    def __init__(self, name: str, pc: int, inline_path: tuple[Any, ...], matches: list[Any]) -> None:
        self.name = name
        self.pc = pc
        self.inline_path = inline_path
        self.matches = matches
        super().__init__(
            f"ambiguous location for variable {name!r} at pc=0x{pc:x} "
            f"with inline path {inline_path!r}: {len(matches)} entries match"
        )


class InvalidLocationError(VarRestoreError):
    """A location expression or piece is malformed or out of bounds."""


class SnapshotError(VarRestoreError):
    """The snapshot cannot supply data required to evaluate an expression."""
