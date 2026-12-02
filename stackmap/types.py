"""Type system: the single primitive ``int`` and a single-inheritance tree
of reference types.

Reference types are named by strings (JVM-style internal names such as
``"java/lang/Object"``).  The hierarchy is given as a ``sub -> super`` map;
every reference has at most one direct parent (single inheritance).  Merging
two reference values at a control-flow join yields their nearest common
ancestor.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .errors import ProgramSpecError

INT_NAME = "int"
THROWABLE_NAME = "java/lang/Throwable"


class Type:
    """Abstract base for stack / local-slot types."""

    __slots__ = ()

    def is_reference(self) -> bool:
        return isinstance(self, RefType)


@dataclass(frozen=True)
class PrimitiveType(Type):
    name: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.name


INT = PrimitiveType(INT_NAME)


@dataclass(frozen=True)
class RefType(Type):
    """A reference type named by a binary-style internal name."""

    name: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.name


#: Internal top type used only during best-effort fixpoint transfer when a
#: value's type cannot be determined yet (a defect is reported separately).
@dataclass(frozen=True)
class UnknownType(Type):
    def __str__(self) -> str:  # pragma: no cover - trivial
        return "?"


UNKNOWN = UnknownType()


def parse_type(spec: object) -> Type:
    """Parse a type specification.

    Accepted forms:

    * :class:`Type` instances (returned unchanged);
    * ``"int"`` -> :data:`INT`;
    * any other non-empty string -> :class:`RefType`;
    * ``{"ref": "java/lang/Foo"}`` / ``{"int": true}`` dictionaries.
    """
    if isinstance(spec, Type):
        return spec
    if isinstance(spec, str):
        if spec == INT_NAME:
            return INT
        if not spec:
            raise ProgramSpecError("type names must be non-empty")
        return RefType(spec)
    if isinstance(spec, Mapping):
        if spec.get("int") is True or spec.get("primitive") == INT_NAME:
            return INT
        ref = spec.get("ref") or spec.get("name") or spec.get("type")
        if isinstance(ref, str) and ref and ref != INT_NAME:
            return RefType(ref)
        if ref == INT_NAME:
            return INT
    raise ProgramSpecError(f"cannot parse type specification: {spec!r}")


def type_name(t: Type | None) -> str | None:
    if t is None:
        return None
    return str(t)


class TypeHierarchy:
    """Single-inheritance tree of reference types.

    Parameters
    ----------
    parents:
        Mapping of ``subtype name -> direct supertype name``.  A value of
        ``None`` (or a missing key) marks a root.  The graph must be acyclic
        and each type has at most one parent (guaranteed by the mapping).
    strict_tree:
        When ``True`` (default for explicit construction), all declared
        reference names must trace to a single root.  When ``False``,
        disconnected roots are allowed and LCA across trees raises
        :class:`ProgramSpecError`.
    """

    def __init__(
        self,
        parents: Mapping[str, str | None] | None = None,
        *,
        strict_tree: bool = True,
        default_root: str | None = None,
    ) -> None:
        self._parents: dict[str, str | None] = {}
        if parents:
            for sub, sup in parents.items():
                if not isinstance(sub, str) or not sub:
                    raise ProgramSpecError(f"invalid hierarchy subtype name: {sub!r}")
                if sup is not None and (not isinstance(sup, str) or not sup):
                    raise ProgramSpecError(
                        f"invalid supertype for {sub!r}: {sup!r}"
                    )
                self._parents[sub] = sup
        self.strict_tree = strict_tree
        self.default_root = default_root
        self._validate()

    # ------------------------------------------------------------------ build
    def _validate(self) -> None:
        for name in self._parents:
            seen: list[str] = []
            cur: str | None = name
            while cur is not None:
                if cur in seen:
                    cycle = " -> ".join(seen[seen.index(cur):] + [cur])
                    raise ProgramSpecError(f"cycle in reference inheritance tree: {cycle}")
                seen.append(cur)
                cur = self._parents.get(cur)
        if self.strict_tree:
            chain_ends: set[str] = set()
            for name in self._parents:
                cur: str | None = name
                while cur is not None and self._parents.get(cur) is not None:
                    cur = self._parents[cur]
                if cur is not None:
                    chain_ends.add(cur)
            if len(chain_ends) > 1:
                raise ProgramSpecError(
                    "reference inheritance must be a single tree; "
                    f"found roots: {sorted(chain_ends)}"
                )

    # ------------------------------------------------------------- introspect
    def parent(self, name: str) -> str | None:
        return self._parents.get(name)

    def ancestors(self, name: str) -> list[str]:
        """Return ``[name, parent, ..., root]`` (including ``name``)."""
        chain: list[str] = []
        cur: str | None = name
        while cur is not None:
            chain.append(cur)
            cur = self._parents.get(cur)
        return chain

    def is_subtype_name(self, sub: str, super_: str) -> bool:
        return super_ in self.ancestors(sub)

    def is_assignable(self, actual: Type, expected: Type) -> bool:
        """Assignment compatibility.

        * ``int`` is compatible only with ``int`` (no implicit widening in
          this model);
        * ``UNKNOWN`` is treated as compatible (best-effort recovery path; a
          real diagnostic is emitted elsewhere);
        * references are compatible when ``actual`` is the same type or a
          descendant of ``expected`` in the tree.
        """
        if isinstance(actual, UnknownType) or isinstance(expected, UnknownType):
            return True
        if isinstance(actual, PrimitiveType) or isinstance(expected, PrimitiveType):
            return isinstance(actual, PrimitiveType) and isinstance(
                expected, PrimitiveType
            ) and actual.name == expected.name
        assert isinstance(actual, RefType) and isinstance(expected, RefType)
        return self.is_subtype_name(actual.name, expected.name)

    def lca_name(self, a: str, b: str) -> str:
        """Nearest common ancestor of two reference names."""
        if a == b:
            return a
        ancestors_a = set(self.ancestors(a))
        cur: str | None = b
        while cur is not None:
            if cur in ancestors_a:
                return cur
            cur = self._parents.get(cur)
        raise ProgramSpecError(
            f"reference types {a!r} and {b!r} have no common parent in the "
            "single inheritance tree"
        )

    def join_refs(self, a: RefType, b: RefType) -> RefType:
        return RefType(self.lca_name(a.name, b.name))

    def all_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._parents))


# A permissive empty hierarchy: every reference is its own root.  Used only
# when the caller does not supply a tree; LCA of unrelated refs then fails
# with a clear spec error at merge time.
EMPTY_HIERARCHY = TypeHierarchy({}, strict_tree=False)


def join_types(
    a: Type,
    b: Type,
    hierarchy: TypeHierarchy,
) -> Type:
    """Merge two types at a control-flow join.

    Raises :class:`TypeConflict` (a :class:`ValueError` subclass here is not
    used; the analyzer converts failures into ``Conflict`` diagnostics) for
    incompatible categories (``int`` vs reference).
    """
    if isinstance(a, UnknownType):
        return b
    if isinstance(b, UnknownType):
        return a
    if isinstance(a, PrimitiveType) and isinstance(b, PrimitiveType):
        if a.name != b.name:
            raise TypeJoinError(f"primitive type mismatch at merge: {a.name} vs {b.name}")
        return a
    if isinstance(a, PrimitiveType) or isinstance(b, PrimitiveType):
        raise TypeJoinError(
            f"cannot merge primitive {a} with reference {b} at a join"
        )
    return hierarchy.join_refs(a, b)


class TypeJoinError(Exception):
    """Raised when two stack/local types cannot be merged."""
