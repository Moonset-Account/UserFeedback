"""Confidentiality-level ordering.

A label space is defined by an ordered list of label names from weakest (most
public) to strongest (most secret).  All comparisons in the replay are done
through :class:`LabelSpace`; nothing else assumes a numeric encoding.
"""

from __future__ import annotations

from typing import Iterable, List, Optional

from .errors import LabelError


class LabelSpace:
    """An ordered set of confidentiality labels (index 0 is the weakest)."""

    __slots__ = ("_names", "_rank", "_frozen")

    def __init__(self, names: Iterable[str]):
        ordered: List[str] = []
        for raw in names:
            if not isinstance(raw, str) or not raw.strip():
                raise LabelError(f"label names must be non-empty strings, got {raw!r}")
            name = raw.strip()
            if name in ordered:
                raise LabelError(f"duplicate label name {name!r}")
            ordered.append(name)
        if not ordered:
            raise LabelError("a label space needs at least one label")
        self._names = tuple(ordered)
        self._rank = {name: i for i, name in enumerate(ordered)}
        self._frozen = True

    # -- introspection --------------------------------------------------------
    @property
    def names(self) -> tuple:
        return self._names

    def __len__(self) -> int:
        return len(self._names)

    def __iter__(self):
        return iter(self._names)

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return f"LabelSpace({list(self._names)!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, LabelSpace) and other._names == self._names

    def __hash__(self) -> int:
        return hash(self._names)

    # -- validation -----------------------------------------------------------
    def check(self, label: object, *, where: str = "label") -> str:
        if not isinstance(label, str):
            raise LabelError(f"{where}: label must be a string, got {label!r}")
        if label not in self._rank:
            raise LabelError(
                f"{where}: unknown label {label!r}; declared order is {list(self._names)!r}"
            )
        return label

    # -- ordering -------------------------------------------------------------
    def rank(self, label: str) -> int:
        return self._rank[self.check(label)]

    def compare(self, left: str, right: str) -> int:
        """Return -1, 0 or 1 comparing two labels."""
        a, b = self.rank(left), self.rank(right)
        return (a > b) - (a < b)

    def stronger(self, left: str, right: str) -> bool:
        return self.rank(left) > self.rank(right)

    def max(self, left: Optional[str], right: str) -> str:
        """The stronger of the two; ``None`` is treated as "absent"."""
        if left is None:
            return right
        return left if self.rank(left) >= self.rank(right) else right

    def direction(self, old: Optional[str], new: Optional[str]) -> str:
        """Classify a transition as ``"none"``, ``"upgrade"`` or ``"downgrade"``.

        ``None`` means "unlabelled" and is weaker than every declared label, so
        going from a label to ``None`` is a downgrade.
        """
        if old == new:
            return "none"
        if old is None:
            return "upgrade"
        if new is None:
            return "downgrade"
        cmp = self.compare(old, new)
        if cmp == 0:
            return "none"
        return "upgrade" if cmp < 0 else "downgrade"
