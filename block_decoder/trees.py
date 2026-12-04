"""Small conditional token-probability trees.

A tree is a mapping from a *prefix* (tuple of integer token ids already
emitted) to a conditional distribution over the next token::

    {
        ():            {0: Fraction(1, 2), 1: Fraction(1, 3), 2: Fraction(1, 6)},
        (0,):          {0: Fraction(1),   1: Fraction(0),   2: Fraction(0)},
        ...
    }

The same vocabulary / terminator convention is shared by the target and
draft trees.  Only the nodes actually reached by a decoding run need to be
present; :meth:`TokenTree.distribution` raises :class:`MissingPrefixError`
for an unreachable/missing context so malformed synthetic inputs fail loudly.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .rational import Fraction, normalize_distribution

Prefix = tuple[int, ...]


class TreeError(ValueError):
    """Base class for tree construction / lookup errors."""


class MissingPrefixError(TreeError):
    """A decoder queried a prefix that the tree does not define."""

    def __init__(self, tree_name: str, prefix: Prefix):
        self.tree_name = tree_name
        self.prefix = tuple(prefix)
        super().__init__(
            f"tree {tree_name!r} has no conditional distribution for prefix {self.prefix}"
        )


@dataclass(frozen=True)
class TokenTree:
    """An exact rational conditional probability tree.

    Parameters
    ----------
    name:
        Human-readable tree name (e.g. ``"target"`` / ``"draft"``); it is
        recorded on every :class:`~block_decoder.decoder.Visit`.
    tables:
        Mapping ``prefix -> {token: probability}``.  Probabilities may be
        ``Fraction``, ``int`` or fraction strings such as ``"1/3"``.  Every
        node must be non-negative and sum to exactly 1.  Explicit zero
        entries are preserved.
    validate:
        When ``True`` (default), validate every node up front.
    """

    name: str
    tables: Mapping[Prefix, Mapping[int, object]]
    validate: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise TreeError("tree name must be a non-empty string")
        raw_tables = dict(self.tables)
        stored: dict[Prefix, dict[int, Fraction]] = {}
        for raw_prefix, dist in raw_tables.items():
            try:
                prefix = tuple(int(t) for t in raw_prefix)
            except (TypeError, ValueError) as exc:
                raise TreeError(f"tree {self.name!r}: invalid prefix {raw_prefix!r}") from exc
            if prefix in stored:
                raise TreeError(f"tree {self.name!r}: duplicate prefix {prefix}")
            node = normalize_distribution(
                dist, what=f"tree {self.name!r} node {prefix}"
            ) if self.validate else {
                int(t): (p if isinstance(p, Fraction) else Fraction(p))
                for t, p in dist.items()
            }
            stored[prefix] = node
        # dataclass(frozen=True) + object.__setattr__ because __init__ is generated.
        object.__setattr__(self, "tables", stored)

    # -- queries ---------------------------------------------------------

    @property
    def prefixes(self) -> tuple[Prefix, ...]:
        return tuple(self.tables.keys())

    def has_prefix(self, prefix: Mapping | tuple | list) -> bool:
        return tuple(int(t) for t in prefix) in self.tables

    def distribution(self, prefix) -> Mapping[int, Fraction]:
        """Return the exact distribution at ``prefix``.

        Raises :class:`MissingPrefixError` if the tree has no node there.
        """
        key = tuple(int(t) for t in prefix)
        try:
            return self.tables[key]
        except KeyError:
            raise MissingPrefixError(self.name, key) from None

    def prob(self, prefix, token: int) -> Fraction:
        """Exact probability of ``token`` at ``prefix`` (0 if not listed)."""
        return self.distribution(prefix).get(int(token), Fraction(0))

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"TokenTree(name={self.name!r}, nodes={len(self.tables)})"
