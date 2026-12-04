"""Transfer-time table between lines.

Changing from line ``a`` to line ``b`` at any stop costs the table entry for
the ordered pair ``(a, b)``.  The table is directed: walking/transferring in
the opposite direction may take a different time.  Changing to the same line
never costs a transfer time (``(L, L)`` is always zero).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Union

Number = Union[int, float]


class TransferTable:
    """Ordered line-pair -> minutes lookup with a default and optional symmetry."""

    def __init__(
        self,
        entries: Mapping[tuple[str, str], Number]
        | Iterable[tuple[str, str, Number]]
        | None = None,
        *,
        default_minutes: Number = 0,
        symmetric: bool = False,
    ) -> None:
        self._entries: dict[tuple[str, str], float] = {}
        self.default_minutes = float(default_minutes)
        self.symmetric = bool(symmetric)
        if entries is not None:
            if isinstance(entries, Mapping):
                for (a, b), minutes in entries.items():
                    self.add(a, b, minutes)
            else:
                for item in entries:
                    a, b, minutes = item
                    self.add(a, b, minutes)

    def add(self, from_line: str, to_line: str, minutes: Number) -> "TransferTable":
        minutes = float(minutes)
        if minutes < 0:
            raise ValueError(f"transfer minutes must be non-negative, got {minutes}")
        self._entries[(str(from_line), str(to_line))] = minutes
        return self

    def minutes(self, from_line: str | None, to_line: str | None) -> float:
        """Transfer time for ``from_line -> to_line``.

        ``None`` means the traveller is not currently on a line (journey start),
        which costs zero.  Same-line changes cost zero.
        """
        if from_line is None or to_line is None:
            return 0.0
        if from_line == to_line:
            return 0.0
        key = (from_line, to_line)
        if key in self._entries:
            return self._entries[key]
        if self.symmetric and (to_line, from_line) in self._entries:
            return self._entries[(to_line, from_line)]
        return self.default_minutes

    def pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(self._entries))

    def as_dict(self) -> dict[str, float]:
        """JSON-friendly mapping with ``"A->B"`` keys."""
        return {f"{a}->{b}": m for (a, b), m in sorted(self._entries.items())}

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Number],
        *,
        default_minutes: Number = 0,
        symmetric: bool = False,
    ) -> "TransferTable":
        """Build from ``{"A->B": 5, ...}`` keys or ``{"A|B": ...}``."""
        table = cls(default_minutes=default_minutes, symmetric=symmetric)
        for key, minutes in data.items():
            for sep in ("->", "|", "->", ":"):
                if sep in key:
                    a, b = key.split(sep, 1)
                    table.add(a.strip(), b.strip(), minutes)
                    break
            else:
                raise ValueError(
                    f"cannot parse transfer table key {key!r}; use 'A->B' form"
                )
        return table
