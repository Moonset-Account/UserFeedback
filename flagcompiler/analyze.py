"""Version comparison and reachable-cycle analysis.

For two versions of the same configuration space, :func:`compare_versions`
symbolically partitions the context space with boundaries taken from *both*
versions' rules, evaluates the target flag on one representative per cell in
each version, and aggregates exact integer counts by ``(old_outcome,
new_outcome)``.  Because each cell is uniform (see :mod:`flagcompiler.partition`),
the weighted aggregation is exact even when the context space has more than a
billion combinations.

The report also carries:

* the lexicographically minimal concrete input for every transition bucket
  and one global minimal changed-input witness;
* the set of *reachable* reference cycles in each version (cycles actually
  traversed in at least one cell/root evaluation, with witness contexts and
  affected context counts);
* the cycles newly reachable in the new version.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, NamedTuple

from .context import context_order_key
from .engine import Engine
from .errors import NoMatchingRuleError, ReferenceCycleError
from .model import AttributeSpec, Version
from .partition import (
    build_partitions,
    build_version_partitions,
    iter_cells,
)


# ---------------------------------------------------------------------------
# Outcomes
# ---------------------------------------------------------------------------

class Outcome(NamedTuple):
    """The semantic result of evaluating the target flag on one cell.

    Identity is ``(kind, value, cycle)`` so that cells hitting the same
    canonical cycle (possibly entered from different roots / rotated paths)
    aggregate into one bucket.  The concrete walked path and diagnostic
    error text live on :class:`CycleFinding` / the raised exceptions.

    ``kind`` is one of ``"variant"`` (``value`` is the variant name),
    ``"cycle"`` (``cycle`` is the rotation-normalized node tuple) or
    ``"no_match"``.
    """

    kind: str
    value: str | None = None
    cycle: tuple[str, ...] | None = None

    @property
    def label(self) -> str:
        if self.kind == "variant":
            return self.value  # type: ignore[return-value]
        if self.kind == "cycle":
            return "cycle:" + "->".join(self.cycle or ())
        if self.kind == "no_match":
            return "no_match"
        return "error"

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": self.kind, "label": self.label}
        if self.kind == "variant":
            d["variant"] = self.value
        if self.kind == "cycle":
            d["cycle"] = list(self.cycle or ())
        return d


def outcome_from_evaluation(ev) -> Outcome:
    return Outcome(kind="variant", value=ev.variant)


def classify(engine: Engine, target: str, context: dict[str, Any]) -> Outcome:
    """Evaluate one target on one concrete context, classifying failures."""
    try:
        ev = engine.evaluate(target, context)
    except ReferenceCycleError as exc:
        return Outcome(
            kind="cycle",
            cycle=canonical_cycle(exc.cycle_path),
        )
    except NoMatchingRuleError:
        return Outcome(kind="no_match")
    return Outcome(kind="variant", value=ev.variant)  # type: ignore[arg-type]


def is_changed(old: Outcome, new: Outcome) -> bool:
    """Whether the service variant (or evaluation status) changed."""
    return old != new


# ---------------------------------------------------------------------------
# Cycle canonicalization and reachability scan
# ---------------------------------------------------------------------------

def canonical_cycle(cycle_path: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Return the rotation-normalized simple cycle node tuple.

    ``("a", "b", "a")`` and ``("b", "a", "b")`` denote the same directed
    cycle, so the lexicographically smallest rotation is used as identity.
    """
    nodes = tuple(cycle_path[:-1]) if cycle_path and cycle_path[-1] == cycle_path[0] \
        else tuple(cycle_path)
    if len(nodes) <= 1:
        return nodes
    rotations = [nodes[i:] + nodes[:i] for i in range(len(nodes))]
    return min(rotations)


@dataclass
class CycleOccurrence:
    """One cell/root evaluation that walked a particular cycle."""

    cell_id: int
    region: str
    witness: dict[str, Any]
    weight: int
    path: tuple[str, ...]


@dataclass
class CycleFinding:
    """A reachable cycle plus every region in which it is traversed."""

    cycle: tuple[str, ...]
    occurrences: list[CycleOccurrence] = field(default_factory=list)

    @property
    def affected_context_count(self) -> int:
        seen_cells: set[int] = set()
        total = 0
        for occ in self.occurrences:
            if occ.cell_id not in seen_cells:
                seen_cells.add(occ.cell_id)
                total += occ.weight
        return total

    @property
    def witnesses(self) -> list[dict[str, Any]]:
        return [dict(occ.witness) for occ in self.occurrences]

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle": list(self.cycle),
            "affected_contexts": self.affected_context_count,
            "regions": [
                {
                    "cell_id": occ.cell_id,
                    "region": occ.region,
                    "witness": dict(occ.witness),
                    "context_count": occ.weight,
                    "walked_path": list(occ.path),
                }
                for occ in self.occurrences
            ],
        }


def find_reachable_cycles(version: Version) -> dict[tuple[str, ...], CycleFinding]:
    """Scan every cell and every root flag for actually-traversed cycles.

    A cycle counts as *reachable* only if some atomic cell's representative
    context walks into it during evaluation of some flag.  Cell uniformity
    guarantees the same traversal for every concrete context in the cell.
    """
    engine = Engine(version)
    partitions = build_version_partitions(version)
    findings: dict[tuple[str, ...], CycleFinding] = {}

    for cell in iter_cells(partitions):
        for root in version.flag_names():
            try:
                engine.evaluate(root, cell.context)
            except ReferenceCycleError as exc:
                key = canonical_cycle(exc.cycle_path)
                finding = findings.get(key)
                if finding is None:
                    finding = CycleFinding(cycle=key)
                    findings[key] = finding
                # One region occurrence per cell per canonical cycle: entering
                # the same ring from another root only rotates the walked path.
                if not any(occ.cell_id == cell.cell_id for occ in finding.occurrences):
                    finding.occurrences.append(
                        CycleOccurrence(
                            cell_id=cell.cell_id,
                            region=cell.region_label(),
                            witness=dict(cell.context),
                            weight=cell.weight,
                            path=exc.cycle_path,
                        )
                    )
            except NoMatchingRuleError:
                # A flag with no decision is not a reference cycle.
                continue
    return findings


# ---------------------------------------------------------------------------
# Comparison report
# ---------------------------------------------------------------------------

@dataclass
class TransitionBucket:
    """Aggregated contexts sharing one (old outcome, new outcome) pair."""

    old: Outcome
    new: Outcome
    count: int
    representative: dict[str, Any]
    representative_region: str
    representative_order: tuple[Any, ...]

    @property
    def key(self) -> tuple[str, str]:
        return (self.old.label, self.new.label)

    @property
    def changed(self) -> bool:
        return is_changed(self.old, self.new)

    def to_dict(self) -> dict[str, Any]:
        return {
            "old": self.old.to_dict(),
            "new": self.new.to_dict(),
            "count": self.count,
            "representative": dict(self.representative),
            "representative_region": self.representative_region,
            "changed": self.changed,
        }


@dataclass
class ComparisonReport:
    """Result of comparing two versions on one target flag."""

    old_version: str
    new_version: str
    target: str
    attributes: list[AttributeSpec]
    total_contexts: int
    buckets: list[TransitionBucket]
    old_cycles: dict[tuple[str, ...], CycleFinding]
    new_cycles: dict[tuple[str, ...], CycleFinding]
    added_cycles: list[CycleFinding]
    removed_cycles: list[CycleFinding]
    witness: dict[str, Any] | None
    witness_transition: tuple[Outcome, Outcome] | None
    witness_region: str | None
    cells_scanned: int

    # -- convenient views --------------------------------------------------

    @property
    def matrix(self) -> dict[tuple[Outcome, Outcome], int]:
        return {(b.old, b.new): b.count for b in self.buckets}

    @property
    def label_matrix(self) -> dict[tuple[str, str], int]:
        return {b.key: b.count for b in self.buckets}

    @property
    def representatives(self) -> dict[tuple[str, str], dict[str, Any]]:
        return {b.key: dict(b.representative) for b in self.buckets}

    @property
    def changed_buckets(self) -> list[TransitionBucket]:
        return [b for b in self.buckets if b.changed]

    @property
    def changed_context_count(self) -> int:
        return sum(b.count for b in self.changed_buckets)

    @property
    def has_new_reachable_cycle(self) -> bool:
        return bool(self.added_cycles)

    @property
    def old_target_cycle_count(self) -> int:
        return sum(
            b.count for b in self.buckets if b.old.kind == "cycle"
        )

    @property
    def new_target_cycle_count(self) -> int:
        return sum(
            b.count for b in self.buckets if b.new.kind == "cycle"
        )

    def count_for(self, old_value: str, new_value: str) -> int:
        """Look up a bucket by variant/cycle labels (missing → 0)."""
        return self.label_matrix.get((old_value, new_value), 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "old_version": self.old_version,
            "new_version": self.new_version,
            "target": self.target,
            "total_contexts": self.total_contexts,
            "cells_scanned": self.cells_scanned,
            "changed_contexts": self.changed_context_count,
            "has_new_reachable_cycle": self.has_new_reachable_cycle,
            "old_target_cycle_contexts": self.old_target_cycle_count,
            "new_target_cycle_contexts": self.new_target_cycle_count,
            "matrix": [b.to_dict() for b in sorted(self.buckets, key=lambda b: (-b.count, b.key))],
            "witness": self.witness,
            "witness_transition": (
                {
                    "old": self.witness_transition[0].to_dict(),
                    "new": self.witness_transition[1].to_dict(),
                }
                if self.witness_transition is not None else None
            ),
            "witness_region": self.witness_region,
            "added_reachable_cycles": [c.to_dict() for c in sorted(
                self.added_cycles, key=lambda c: c.cycle
            )],
            "removed_reachable_cycles": [c.to_dict() for c in sorted(
                self.removed_cycles, key=lambda c: c.cycle
            )],
            "old_reachable_cycles": [c.to_dict() for c in sorted(
                self.old_cycles.values(), key=lambda c: c.cycle
            )],
            "new_reachable_cycles": [c.to_dict() for c in sorted(
                self.new_cycles.values(), key=lambda c: c.cycle
            )],
        }

    def render_text(self) -> str:
        lines: list[str] = []
        lines.append(
            f"版本对比 {self.old_version!r} -> {self.new_version!r}  "
            f"目标开关 {self.target!r}"
        )
        lines.append(
            f"上下文总数 {self.total_contexts:,}；符号分区单元 {self.cells_scanned} 个；"
            f"发生变化的上下文 {self.changed_context_count:,}"
        )
        lines.append("")
        lines.append("按旧值/新值划分的上下文数:")
        lines.append(f"  {'old':<28} {'new':<28} {'count':>16}  最小代表输入")
        for b in sorted(self.buckets, key=lambda b: (-b.count, b.old.label, b.new.label)):
            flag = " *" if b.changed else "  "
            lines.append(
                f"{flag} {b.old.label:<26} {b.new.label:<26} {b.count:>16,}  "
                f"{_fmt_context(b.representative)}"
            )
        lines.append("")
        if self.witness is not None:
            assert self.witness_transition is not None
            lines.append(
                "最小变化代表输入: "
                f"{_fmt_context(self.witness)}  "
                f"({self.witness_transition[0].label} -> {self.witness_transition[1].label})"
            )
            lines.append(f"  所在区域: {self.witness_region}")
        else:
            lines.append("最小变化代表输入: 无（两个版本在目标开关上的结果完全一致）")
        lines.append("")
        lines.append(
            f"新增可达引用环: {'是' if self.has_new_reachable_cycle else '否'}"
        )
        for finding in self.added_cycles:
            lines.append(
                f"  + 环 {' -> '.join(finding.cycle)}  "
                f"影响上下文 {finding.affected_context_count:,} 个；"
                f"例: {_fmt_context(finding.witnesses[0])}"
            )
        for finding in self.removed_cycles:
            lines.append(f"  - 消失的环 {' -> '.join(finding.cycle)}")
        return "\n".join(lines)


def _fmt_context(ctx: dict[str, Any]) -> str:
    return "{" + ", ".join(
        f"{k}={'<missing>' if v is None else repr(v)}" for k, v in ctx.items()
    ) + "}"


# ---------------------------------------------------------------------------
# Schema merging
# ---------------------------------------------------------------------------

def merge_attributes(old: Version, new: Version) -> list[AttributeSpec]:
    """Use the shared attribute schema of two versions.

    The context universe must be identical for both sides of the comparison.
    Same-named attributes must agree on kind, domain bounds/values and the
    missing-value flag; otherwise :class:`ConfigError` is raised.
    """
    from .errors import ConfigError

    merged: list[AttributeSpec] = []
    by_name: dict[str, AttributeSpec] = {}
    for spec in old.attributes + new.attributes:
        existing = by_name.get(spec.name)
        if existing is None:
            by_name[spec.name] = spec
            merged.append(spec)
            continue
        if not _same_schema(existing, spec):
            raise ConfigError(
                f"attribute {spec.name!r} has incompatible schemas between versions: "
                f"{_schema_fingerprint(existing)} vs {_schema_fingerprint(spec)}"
            )
    # Preserve old declaration order, then append attributes only in new.
    old_names = [a.name for a in old.attributes]
    ordered = [by_name[n] for n in old_names]
    for spec in merged:
        if spec.name not in old_names:
            ordered.append(spec)
    return ordered


def _same_schema(a: AttributeSpec, b: AttributeSpec) -> bool:
    return (
        a.kind == b.kind
        and a.values == b.values
        and a.min_value == b.min_value
        and a.max_value == b.max_value
        and a.missing_allowed == b.missing_allowed
    )


def _schema_fingerprint(spec: AttributeSpec) -> str:
    if spec.kind == "enum":
        return f"enum{spec.values!r}+missing={spec.missing_allowed}"
    return (
        f"int[{spec.min_value},{spec.max_value}]+missing={spec.missing_allowed}"
    )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def compare_versions(
    old_version: Version,
    new_version: Version,
    target: str | None = None,
    scan_cycles: bool = True,
) -> ComparisonReport:
    """Compare ``old_version`` vs ``new_version`` for ``target``.

    Args:
        old_version: The released/previous configuration.
        new_version: The candidate configuration.
        target: Flag whose variants are compared. Defaults to
            ``new_version.target`` then ``old_version.target``.
        scan_cycles: Whether to run the all-flags reachable-cycle scan
            (required for the "new reachable cycle" output).

    Returns:
        A :class:`ComparisonReport` with exact counts, minimal reps and cycle
        diff.
    """
    from .errors import ConfigError

    if target is None:
        target = new_version.target or old_version.target
    if target is None:
        raise ConfigError(
            "compare_versions requires an explicit target flag (or set "
            "Version.target on both versions)"
        )
    if target not in new_version.flag_names() or target not in old_version.flag_names():
        raise ConfigError(
            f"target flag {target!r} must exist in both versions "
            f"(old flags={old_version.flag_names()}, new flags={new_version.flag_names()})"
        )

    attributes = merge_attributes(old_version, new_version)
    combined_conditions = old_version.all_conditions() + new_version.all_conditions()
    partitions = build_partitions(attributes, combined_conditions)

    old_engine = Engine(old_version)
    new_engine = Engine(new_version)

    counts: dict[tuple[Outcome, Outcome], int] = {}
    best: dict[tuple[Outcome, Outcome], tuple[tuple[Any, ...], dict[str, Any], str]] = {}
    cells_scanned = 0

    for cell in iter_cells(partitions):
        cells_scanned += 1
        # Each version's engine validates against its own schema; the merged
        # universe may contain attributes introduced only in the new version.
        old_ctx = {k: cell.context[k] for k in old_version.attribute_names()}
        new_ctx = {k: cell.context[k] for k in new_version.attribute_names()}
        old_outcome = classify(old_engine, target, old_ctx)
        new_outcome = classify(new_engine, target, new_ctx)
        key = (old_outcome, new_outcome)
        counts[key] = counts.get(key, 0) + cell.weight

        order_key = context_order_key(attributes, cell.context)
        incumbent = best.get(key)
        if incumbent is None or order_key < incumbent[0]:
            best[key] = (order_key, dict(cell.context), cell.region_label())

    buckets: list[TransitionBucket] = []
    for (old_outcome, new_outcome), count in counts.items():
        order_key, rep, region = best[(old_outcome, new_outcome)]
        buckets.append(
            TransitionBucket(
                old=old_outcome,
                new=new_outcome,
                count=count,
                representative=rep,
                representative_region=region,
                representative_order=order_key,
            )
        )
    buckets.sort(key=lambda b: (-b.count, b.old.label, b.new.label))

    # Global minimal witness among buckets where the result actually changed.
    witness: dict[str, Any] | None = None
    witness_key: tuple[Outcome, Outcome] | None = None
    witness_region: str | None = None
    witness_order: tuple[Any, ...] | None = None
    for bucket in buckets:
        if not bucket.changed:
            continue
        if witness_order is None or bucket.representative_order < witness_order:
            witness_order = bucket.representative_order
            witness = dict(bucket.representative)
            witness_key = (bucket.old, bucket.new)
            witness_region = bucket.representative_region

    if scan_cycles:
        old_cycles = find_reachable_cycles(old_version)
        new_cycles = find_reachable_cycles(new_version)
        old_keys = set(old_cycles)
        new_keys = set(new_cycles)
        added = [new_cycles[k] for k in sorted(new_keys - old_keys)]
        removed = [old_cycles[k] for k in sorted(old_keys - new_keys)]
    else:
        old_cycles = {}
        new_cycles = {}
        added = []
        removed = []

    # The merged attribute schema defines the comparison universe; the
    # partition covers it exactly, so the total is the product of domain
    # sizes (arbitrary-precision ints — safely beyond 1e9).
    total = 1
    for spec in attributes:
        total *= spec.domain_size()

    return ComparisonReport(
        old_version=old_version.name,
        new_version=new_version.name,
        target=target,
        attributes=attributes,
        total_contexts=total,
        buckets=buckets,
        old_cycles=old_cycles,
        new_cycles=new_cycles,
        added_cycles=added,
        removed_cycles=removed,
        witness=witness,
        witness_transition=witness_key,
        witness_region=witness_region,
        cells_scanned=cells_scanned,
    )
