"""Boundary-driven symbolic partition of the (potentially huge) context space.

The total number of concrete contexts can exceed one billion, so contexts are
never enumerated.  Instead, all predicate constants appearing in the rules
induce a small partition into *atoms* on each attribute:

* integer attributes are split at interval endpoints (``lo`` and ``hi+1``,
  plus comparison boundaries) into maximal closed integer ranges on which
  every predicate has constant truth value;
* enum attributes are grouped by the signature of all predicate truth values
  over each enum value — values with identical signatures share one atom, so
  a large enum does not blow up the cell count;
* the explicit missing value is its own singleton atom.

A :class:`Cell` is one Cartesian product of one atom per attribute.  Every
rule condition (including cross-flag references evaluated afterwards) has a
constant outcome throughout a cell: base predicates are constant by
construction, and flag variants are deterministic functions of the base
context (lazy cycle traversal is likewise cell-uniform).  Each cell carries
its exact number of concrete contexts (``weight``) and its coordinate-wise
minimal representative context.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from typing import Any, Iterable, Iterator

from .conditions import AttrCond, attr_predicate_holds
from .context import Context
from .model import AttributeSpec, Version


@dataclass(frozen=True)
class Atom:
    """One indivisible region of a single attribute's domain."""

    attr: str
    atom_id: int
    kind: str  # "missing" | "range" | "enum_group"
    size: int
    representative: Any
    lo: int | None = None
    hi: int | None = None
    values: tuple[str, ...] | None = None

    def contains(self, value: Any) -> bool:
        if self.kind == "missing":
            return value is None
        if self.kind == "range":
            return isinstance(value, int) and not isinstance(value, bool) \
                and self.lo <= value <= self.hi  # type: ignore[operator]
        return value in (self.values or ())

    def describe(self) -> str:
        if self.kind == "missing":
            return f"{self.attr}=<missing>"
        if self.kind == "range":
            if self.lo == self.hi:
                return f"{self.attr}={self.lo}"
            return f"{self.attr}∈[{self.lo},{self.hi}]"
        vals = self.values or ()
        if len(vals) <= 6:
            shown = "{" + ", ".join(map(repr, vals)) + "}"
        else:
            shown = "{" + ", ".join(map(repr, vals[:3])) + f", …({len(vals)} values)}}"
        return f"{self.attr}∈{shown}"


@dataclass
class AttrPartition:
    spec: AttributeSpec
    atoms: list[Atom] = field(default_factory=list)

    @property
    def total_size(self) -> int:
        return sum(a.size for a in self.atoms)


@dataclass(frozen=True)
class Cell:
    """A Cartesian product of atoms — the unit of symbolic analysis."""

    cell_id: int
    context: Context
    weight: int
    atoms: dict[str, Atom]

    def region_label(self) -> str:
        return "; ".join(self.atoms[name].describe() for name in self.atoms)


def numeric_cuts(pred: AttrCond) -> set[int]:
    """Return cut coordinates that make ``pred`` constant between cuts.

    With sorted cuts ``c0 < c1 < ...`` the atoms are integer ranges
    ``[c_i, c_{i+1}-1]``; every transition point of the predicate must be a
    cut.
    """
    op = pred.op
    if op == "between":
        return {int(pred.lo), int(pred.hi) + 1}  # type: ignore[arg-type]
    if op in ("eq", "ne"):
        v = int(pred.value)
        return {v, v + 1}
    if op == "gt":  # x > v  <=>  x >= v+1
        return {int(pred.value) + 1}
    if op == "gte":
        return {int(pred.value)}
    if op == "lt":  # x < v  <=>  x <= v-1
        return {int(pred.value)}
    if op == "lte":
        return {int(pred.value) + 1}
    return set()  # is_missing / not_missing split off as the missing atom


def build_partition(spec: AttributeSpec, leaves: Iterable[AttrCond]) -> AttrPartition:
    """Build the atoms for one attribute from its base predicate leaves."""
    attr_leaves = [p for p in leaves if p.attr == spec.name]
    if spec.kind == "int":
        return _build_int_partition(spec, attr_leaves)
    return _build_enum_partition(spec, attr_leaves)


def _build_int_partition(spec: AttributeSpec, leaves: list[AttrCond]) -> AttrPartition:
    assert spec.min_value is not None and spec.max_value is not None
    cuts: set[int] = {spec.min_value, spec.max_value + 1}
    for pred in leaves:
        cuts.update(numeric_cuts(pred))
    ordered = sorted(cuts)

    atoms: list[Atom] = []
    for left, right in zip(ordered, ordered[1:]):
        lo = max(left, spec.min_value)
        hi = min(right - 1, spec.max_value)
        if lo <= hi:
            atoms.append(
                Atom(
                    attr=spec.name,
                    atom_id=len(atoms),
                    kind="range",
                    size=hi - lo + 1,
                    representative=lo,
                    lo=lo,
                    hi=hi,
                )
            )
    if spec.missing_allowed:
        atoms.insert(
            0,
            Atom(
                attr=spec.name,
                atom_id=0,
                kind="missing",
                size=1,
                representative=None,
            ),
        )
        for i, atom in enumerate(atoms):
            object.__setattr__(atom, "atom_id", i)  # frozen dataclass workaround
    return AttrPartition(spec=spec, atoms=atoms)


def _build_enum_partition(spec: AttributeSpec, leaves: list[AttrCond]) -> AttrPartition:
    values = spec.values or ()
    # Signature of every leaf predicate's truth over each declared value.
    groups: dict[tuple[bool, ...], list[str]] = {}
    for value in values:
        signature = tuple(attr_predicate_holds(p, value) for p in leaves)
        groups.setdefault(signature, []).append(value)

    atoms: list[Atom] = []
    if spec.missing_allowed:
        atoms.append(
            Atom(attr=spec.name, atom_id=0, kind="missing", size=1, representative=None)
        )
    next_id = len(atoms)
    for group_values in groups.values():
        vals = tuple(group_values)
        atoms.append(
            Atom(
                attr=spec.name,
                atom_id=next_id,
                kind="enum_group",
                size=len(vals),
                representative=vals[0],
                values=vals,
            )
        )
        next_id += 1
    return AttrPartition(spec=spec, atoms=atoms)


def build_partitions(
    attributes: Iterable[AttributeSpec], conditions: Iterable[Any]
) -> list[AttrPartition]:
    """Build partitions for all attributes from all rule condition trees."""
    from .conditions import collect_attr_leaves

    leaves = collect_attr_leaves(conditions)
    return [build_partition(spec, leaves) for spec in attributes]


def build_version_partitions(version: Version) -> list[AttrPartition]:
    return build_partitions(version.attributes, version.all_conditions())


def iter_cells(partitions: list[AttrPartition]) -> Iterator[Cell]:
    """Yield all Cartesian-product cells with exact weights.

    Cells are streamed so callers can aggregate without holding the (small
    by design) cell list in memory.
    """
    names = [p.spec.name for p in partitions]
    atom_lists = [p.atoms for p in partitions]
    cell_id = 0
    for combo in product(*atom_lists):
        atoms_map = {name: atom for name, atom in zip(names, combo)}
        context: Context = {name: atom.representative for name, atom in atoms_map.items()}
        weight = 1
        for atom in combo:
            weight *= atom.size
        yield Cell(cell_id=cell_id, context=context, weight=weight, atoms=atoms_map)
        cell_id += 1


def total_domain_size(version: Version) -> int:
    """Exact number of concrete contexts in the declared attribute space."""
    total = 1
    for spec in version.attributes:
        total *= spec.domain_size()
    return total
