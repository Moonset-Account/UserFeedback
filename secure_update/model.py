"""Data model for the secure update simulator.

All collections are stored as immutable, order-preserving tuples so that a
database state can be diffed between steps and reused safely by the planner's
backtracking search.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import AbstractSet, Iterable, Sequence

# Database targets -----------------------------------------------------------

ALLOW_DIGESTS = "allow_digests"
ALLOW_ISSUERS = "allow_issuers"
REVOKED_DIGESTS = "revoked_digests"
REVOKED_ISSUERS = "revoked_issuers"

TARGETS = frozenset(
    {ALLOW_DIGESTS, ALLOW_ISSUERS, REVOKED_DIGESTS, REVOKED_ISSUERS}
)

APPEND = "append"
REPLACE = "replace"

# Image roles -----------------------------------------------------------------

ROLE_LEGACY = "legacy"
ROLE_RECOVERY = "recovery"
ROLE_OTHER = "other"
ROLES = frozenset({ROLE_LEGACY, ROLE_RECOVERY, ROLE_OTHER})


class EntrySet:
    """An immutable, hashable set of digest or issuer identifier strings."""

    __slots__ = ("_items",)

    def __init__(self, items: Iterable[str] = ()) -> None:
        values = tuple(dict.fromkeys(str(item) for item in items))
        object.__setattr__(self, "_items", values)

    @property
    def items(self) -> tuple[str, ...]:
        return self._items

    def contains(self, item: str) -> bool:
        return item in self._items

    def union(self, other: "EntrySet") -> "EntrySet":
        return EntrySet((*self._items, *other._items))

    def difference(self, other: "EntrySet") -> "EntrySet":
        blocked = set(other._items)
        return EntrySet(item for item in self._items if item not in blocked)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EntrySet):
            return NotImplemented
        return self._items == other._items

    def __hash__(self) -> int:
        return hash(frozenset(self._items))

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def __contains__(self, item: str) -> bool:
        return item in self._items

    def __repr__(self) -> str:
        return f"EntrySet({list(self._items)!r})"


_EMPTY = EntrySet()


@dataclass(frozen=True)
class Image:
    """A firmware image identified by its digest.

    ``signed_by`` lists the issuer identifiers of already-verified signatures.
    Signatures are assumed to have passed cryptographic verification already;
    the simulator only decides whether each issuer's *trust path* is valid
    against the current databases.
    """

    digest: str
    role: str = ROLE_OTHER
    signed_by: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.digest, str) or not self.digest:
            raise ValueError("image digest must be a non-empty string")
        if self.role not in ROLES:
            raise ValueError(f"unknown image role: {self.role!r}")
        raw = tuple(self.signed_by)
        if any(not isinstance(issuer, str) or not issuer for issuer in raw):
            raise ValueError("signature issuers must be non-empty strings")
        issuers = tuple(dict.fromkeys(str(issuer) for issuer in raw))
        object.__setattr__(self, "signed_by", issuers)


@dataclass(frozen=True)
class Package:
    """An atomic update touching exactly one database.

    ``mode`` is :data:`REPLACE` (the target database is atomically replaced by
    ``entries``) or :data:`APPEND` (``entries`` are atomically added).  An
    empty replace is a deliberate wipe; an empty append is rejected because it
    would not change any database.
    """

    package_id: str
    target: str
    mode: str
    entries: EntrySet
    depends_on: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.package_id, str) or not self.package_id:
            raise ValueError("package id must be a non-empty string")
        if self.target not in TARGETS:
            raise ValueError(f"unknown database target: {self.target!r}")
        if self.mode not in (APPEND, REPLACE):
            raise ValueError(f"unknown update mode: {self.mode!r}")
        if not isinstance(self.entries, EntrySet):
            raise ValueError("package entries must be an EntrySet")
        if self.mode == APPEND and len(self.entries) == 0:
            raise ValueError("append package must contain at least one entry")
        deps = tuple(dict.fromkeys(str(dep) for dep in self.depends_on))
        if any(not dep for dep in deps):
            raise ValueError("dependency ids must be non-empty strings")
        if self.package_id in deps:
            raise ValueError(f"package {self.package_id!r} cannot depend on itself")
        object.__setattr__(self, "depends_on", deps)


@dataclass(frozen=True)
class DatabaseState:
    """An immutable snapshot of the four trust databases."""

    allow_digests: EntrySet = _EMPTY
    allow_issuers: EntrySet = _EMPTY
    revoked_digests: EntrySet = _EMPTY
    revoked_issuers: EntrySet = _EMPTY

    def apply(self, package: Package) -> "DatabaseState":
        """Return a new snapshot after the atomic update in ``package``."""
        current = getattr(self, package.target)
        if package.mode == APPEND:
            updated = current.union(package.entries)
        else:  # REPLACE
            updated = package.entries
        return self._replace(package.target, updated)

    def _replace(self, target: str, value: EntrySet) -> "DatabaseState":
        return DatabaseState(
            allow_digests=value if target == ALLOW_DIGESTS else self.allow_digests,
            allow_issuers=value if target == ALLOW_ISSUERS else self.allow_issuers,
            revoked_digests=value
            if target == REVOKED_DIGESTS
            else self.revoked_digests,
            revoked_issuers=value
            if target == REVOKED_ISSUERS
            else self.revoked_issuers,
        )

    def as_dict(self) -> dict[str, EntrySet]:
        return {
            ALLOW_DIGESTS: self.allow_digests,
            ALLOW_ISSUERS: self.allow_issuers,
            REVOKED_DIGESTS: self.revoked_digests,
            REVOKED_ISSUERS: self.revoked_issuers,
        }


def as_entry_set(values: Sequence[str] | AbstractSet[str] | EntrySet) -> EntrySet:
    """Coerce a plain sequence/set of strings into an :class:`EntrySet`."""
    if isinstance(values, EntrySet):
        return values
    return EntrySet(values)
