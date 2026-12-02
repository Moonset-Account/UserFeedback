"""Evaluate selected location entries against a :class:`~varrestore.snapshot.Snapshot`.

The engine is intentionally a pure bit-accumulator:

* each atomic expression produces ``(value, known_mask)`` over its native
  LSB-numbered width;
* a :class:`~varrestore.model.Piece` cuts a contiguous bit window out of that
  source and places it at the variable's destination offset;
* every destination bit collects all known assertions from the pieces covering
  it;
* bits with no known assertion are unknown (snapshot holes only invalidate the
  exact bits their bytes/registers did not provide);
* bits with agreeing assertions are consistent; bits with disagreeing assertions
  become conflicts and every side is preserved in the result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from .bitutils import bit_mask
from .model import (
    AddressBase,
    BitConflict,
    ConflictOption,
    ConstExpr,
    InlinePath,
    LocationEntry,
    MemExpr,
    RegExpr,
    RegisterBase,
    SourceOrigin,
    VariableResult,
    VariableSpec,
    normalize_inline_path,
)
from .snapshot import Snapshot
from .table import LocationTable


@dataclass(frozen=True)
class SourceReading:
    """Result of evaluating one atomic expression."""

    value: int
    known_mask: int
    width: int  # native width in bits


@dataclass(frozen=True)
class _Contribution:
    bit: int
    value: int
    known: bool
    origin: SourceOrigin


# ---------------------------------------------------------------------------
# Atomic expression evaluation
# ---------------------------------------------------------------------------


def _eval_register(expr: RegExpr, snapshot: Snapshot, piece_index: int,
                   warnings: list[str]) -> SourceReading:
    read = snapshot.registers.read(expr.register)
    if read is None:
        native_width = expr.width or snapshot.registers.default_width
        warnings.append(
            f"piece #{piece_index}: register {expr.register!r} is not present "
            f"in the snapshot; all {native_width} source bits are unknown"
        )
        return SourceReading(0, 0, native_width)
    reg_value, reg_width = read
    native_width = expr.width if expr.width is not None else reg_width
    value = reg_value & bit_mask(native_width)
    known_width = max(0, min(native_width, reg_width))
    return SourceReading(value, bit_mask(known_width), native_width)


def _eval_memory(expr: MemExpr, snapshot: Snapshot, piece_index: int,
                 warnings: list[str]) -> tuple[SourceReading, int | None]:
    endian = expr.endianness if expr.endianness is not None else snapshot.endianness
    resolved_address: int | None = None
    if isinstance(expr.base, RegisterBase):
        reg_read = snapshot.registers.read(expr.base.register)
        if reg_read is None:
            warnings.append(
                f"piece #{piece_index}: frame-base register "
                f"{expr.base.register!r} is absent; cannot compute "
                f"memory address for {expr.describe()} - its bits are unknown"
            )
            return SourceReading(0, 0, expr.size * 8), None
        base_value = reg_read[0]
        resolved_address = base_value + expr.offset
    elif isinstance(expr.base, AddressBase):
        resolved_address = expr.base.address + expr.offset
    else:  # pragma: no cover - guarded by typing
        raise TypeError(f"unsupported memory base: {expr.base!r}")

    memory_read = snapshot.memory.read(resolved_address, expr.size, endian)
    return SourceReading(memory_read.value, memory_read.known_mask, expr.size * 8), resolved_address


def _eval_constant(expr: ConstExpr) -> SourceReading:
    width = expr.source_width()
    return SourceReading(expr.value & bit_mask(width), bit_mask(width), width)


def evaluate_atomic(expr: Any, snapshot: Snapshot, piece_index: int = 0,
                   warnings: list[str] | None = None) -> SourceReading:
    """Evaluate one atomic expression to a :class:`SourceReading`."""
    warnings = warnings if warnings is not None else []
    if isinstance(expr, RegExpr):
        return _eval_register(expr, snapshot, piece_index, warnings)
    if isinstance(expr, MemExpr):
        reading, _ = _eval_memory(expr, snapshot, piece_index, warnings)
        return reading
    if isinstance(expr, ConstExpr):
        return _eval_constant(expr)
    raise TypeError(f"unsupported location expression: {expr!r}")


def _origin_for(piece: Piece, piece_index: int, snapshot: Snapshot) -> SourceOrigin:
    """Build provenance for a piece without re-evaluating or emitting warnings."""
    expr = piece.source
    if isinstance(expr, RegExpr):
        return SourceOrigin(
            kind="register", piece_index=piece_index, detail=expr.describe(),
            register=expr.register,
        )
    if isinstance(expr, ConstExpr):
        return SourceOrigin(
            kind="constant", piece_index=piece_index, detail=expr.describe(),
        )
    if isinstance(expr, MemExpr):
        address: int | None = None
        if isinstance(expr.base, RegisterBase):
            reg_read = snapshot.registers.read(expr.base.register)
            if reg_read is not None:
                address = reg_read[0] + expr.offset
        elif isinstance(expr.base, AddressBase):
            address = expr.base.address + expr.offset
        return SourceOrigin(
            kind="memory", piece_index=piece_index,
            detail=expr.describe(address), address=address,
        )
    raise TypeError(f"unsupported piece source: {expr!r}")


# ---------------------------------------------------------------------------
# Entry evaluation
# ---------------------------------------------------------------------------


def evaluate_entry(
    spec: VariableSpec,
    entry: LocationEntry,
    snapshot: Snapshot,
    *,
    pc: int = 0,
    inline_path: InlinePath | Sequence[Any] | str | None = None,
) -> VariableResult:
    """Evaluate a single selected entry into a :class:`VariableResult`.

    This is the low-level entry point; most callers want
    :func:`restore_variable` which performs selection first.
    """
    path = normalize_inline_path(inline_path if inline_path is not None else entry.inline_path)
    warnings: list[str] = []
    per_bit: dict[int, list[_Contribution]] = {bit: [] for bit in range(spec.bits)}

    for piece_index, piece in enumerate(entry.pieces):
        reading = evaluate_atomic(piece.source, snapshot, piece_index, warnings)
        width = piece.slice_width(reading.width)
        piece.validate(spec.bits, reading.width)

        origin = _origin_for(piece, piece_index, snapshot)
        for k in range(width):
            source_bit = piece.bit_offset + k
            dest_bit = piece.var_offset + k
            bit_value = (reading.value >> source_bit) & 1
            bit_known = bool((reading.known_mask >> source_bit) & 1)
            per_bit[dest_bit].append(
                _Contribution(dest_bit, bit_value, bit_known, origin)
            )

    value = 0
    known_mask = 0
    covered_mask = 0
    unknown_mask = 0
    conflict_mask = 0
    conflicts: list[BitConflict] = []

    for bit in range(spec.bits):
        known_contribs = [c for c in per_bit[bit] if c.known]
        if not known_contribs:
            unknown_mask |= 1 << bit
            continue

        covered_mask |= 1 << bit
        distinct_values = {c.value for c in known_contribs}
        if len(distinct_values) == 1:
            value |= known_contribs[0].value << bit
            known_mask |= 1 << bit
        else:
            conflict_mask |= 1 << bit
            options = tuple(
                ConflictOption(value=c.value, source=c.origin)
                for c in known_contribs
            )
            conflicts.append(BitConflict(bit=bit, options=options))

    return VariableResult(
        name=spec.name,
        width=spec.bits,
        value=value,
        known_mask=known_mask,
        covered_mask=covered_mask,
        unknown_mask=unknown_mask,
        conflict_mask=conflict_mask,
        conflicts=tuple(conflicts),
        pc=pc,
        inline_path=path,
        selected_label=entry.label,
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Facade
# ---------------------------------------------------------------------------


class Restorer:
    """Bind a :class:`LocationTable` to a :class:`Snapshot` and restore vars."""

    def __init__(self, table: LocationTable, snapshot: Snapshot) -> None:
        self.table = table
        self.snapshot = snapshot

    def restore(
        self,
        name: str,
        pc: int | str,
        inline_path: InlinePath | Sequence[Any] | str | None = None,
    ) -> VariableResult:
        spec, entry = self.table.select(name, pc, inline_path)
        pc_int = LocationTable.normalize_pc(pc)
        path = normalize_inline_path(inline_path)
        return evaluate_entry(
            spec, entry, self.snapshot, pc=pc_int, inline_path=path
        )

    def restore_many(
        self,
        requests: Sequence[tuple[str, int | str] | dict[str, Any]],
        inline_path: InlinePath | Sequence[Any] | str | None = None,
    ) -> dict[str, VariableResult]:
        """Restore several variables at one PC / inline path.

        Each request is ``(name, pc)`` or ``{"name": ..., "pc": ...,
        "inline_path": ...}``.  Per-variable failures are not swallowed.
        """
        results: dict[str, VariableResult] = {}
        for request in requests:
            if isinstance(request, dict):
                name = request["name"]
                pc = request.get("pc", 0)
                path = request.get("inline_path", inline_path)
            else:
                name, pc = request
                path = inline_path
            results[name] = self.restore(name, pc, path)
        return results

    def restore_all_at(
        self,
        pc: int | str,
        inline_path: InlinePath | Sequence[Any] | str | None = None,
        names: Sequence[str] | None = None,
    ) -> dict[str, VariableResult]:
        """Restore every table name (or ``names``) at the given key."""
        target_names = tuple(names) if names is not None else self.table.names()
        return {name: self.restore(name, pc, inline_path) for name in target_names}


def restore_variable(
    table: LocationTable,
    snapshot: Snapshot,
    name: str,
    pc: int | str,
    inline_path: InlinePath | Sequence[Any] | str | None = None,
) -> VariableResult:
    """Select the entry for ``(name, pc, inline_path)`` and evaluate it.

    This is the primary public entry point.  Returns a
    :class:`VariableResult`; selection problems raise
    :class:`~varrestore.errors.LocationNotFoundError` /
    :class:`~varrestore.errors.AmbiguousLocationError`.
    """
    return Restorer(table, snapshot).restore(name, pc, inline_path)


# Descriptive aliases used by callers that prefer the domain vocabulary.
restore = restore_variable
resolve_variable = restore_variable
