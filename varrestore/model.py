"""Core domain model: location expressions, table entries and results.

The model mirrors the task statement's vocabulary:

* A :class:`LocationEntry` is selected by a half-open PC interval
  (:class:`LocationRange`, ``start <= pc < end``) and an inline call instance
  path (a tuple of instance keys, root being ``()``).
* A :class:`Piece` is one location expression placed into a variable: an atomic
  source (:class:`RegExpr` / :class:`MemExpr` / :class:`ConstExpr`) optionally
  sliced with ``bit_offset`` / ``bit_width`` and written at
  ``var_offset`` bits into the variable (LSB-first numbering).
* :class:`VariableResult` carries the assembled value, a same-width known mask,
  the finer coverage/conflict/unknown masks and one
  :class:`BitConflict` per contradictory bit with *both* sources preserved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Sequence

from .bitutils import Endianness, bit_mask


class ExprKind(str, Enum):
    REGISTER = "register"
    MEMORY = "memory"
    CONSTANT = "constant"


class BitState(str, Enum):
    """Per-bit resolution state."""

    UNKNOWN = "unknown"      # no known source covered this bit
    CONSISTENT = "consistent"  # all known sources agree
    CONFLICT = "conflict"    # known sources disagree


# ---------------------------------------------------------------------------
# Base references for memory expressions ("frame base plus offset")
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RegisterBase:
    """Frame base is the current value of ``register`` (e.g. ``rbp``)."""

    register: str

    def describe(self) -> str:
        return f"register {self.register}"


@dataclass(frozen=True)
class AddressBase:
    """Frame base is a fixed address (e.g. a known stack frame address)."""

    address: int

    def describe(self) -> str:
        return f"address 0x{self.address:x}"


BaseRef = RegisterBase | AddressBase


# ---------------------------------------------------------------------------
# Atomic location expressions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RegExpr:
    """Value of a register.

    ``width`` optionally overrides the number of bits read from the register;
    when omitted the register file's declared width is used.
    """

    register: str
    width: int | None = None
    kind: ExprKind = field(default=ExprKind.REGISTER, init=False)

    def source_width(self, register_width: int) -> int:
        return self.width if self.width is not None else register_width

    def describe(self) -> str:
        w = f"[{self.width}]" if self.width is not None else ""
        return f"reg:{self.register}{w}"


@dataclass(frozen=True)
class MemExpr:
    """Dereference ``base + offset`` for ``size`` bytes.

    The bytes are interpreted with ``endianness`` (or the snapshot default when
    ``None``).  The resulting integer is then eligible for bit slicing like any
    other source.
    """

    base: BaseRef
    offset: int
    size: int
    endianness: Endianness | None = None
    kind: ExprKind = field(default=ExprKind.MEMORY, init=False)

    def resolve_address(self, frame_base: int | None) -> int:
        if isinstance(self.base, AddressBase):
            return self.base.address + self.offset
        if frame_base is None:
            raise ValueError(f"frame base register {self.base.register!r} is unavailable")
        return frame_base + self.offset

    def describe(self, resolved_address: int | None = None) -> str:
        base = self.base.describe()
        endian = self.endianness.value if self.endianness is not None else "snapshot-endian"
        addr = f" @0x{resolved_address:x}" if resolved_address is not None else ""
        return f"mem[{base} + 0x{self.offset:x}] {self.size}B {endian}{addr}"


@dataclass(frozen=True)
class ConstExpr:
    """A compile-time constant (interpreted as an unsigned bit pattern)."""

    value: int
    width: int | None = None
    kind: ExprKind = field(default=ExprKind.CONSTANT, init=False)

    def source_width(self) -> int:
        if self.width is not None:
            return self.width
        return max(1, int(self.value).bit_length())

    def describe(self) -> str:
        w = f":{self.width}" if self.width is not None else ""
        return f"const:0x{int(self.value) & ((1 << max(1, self.width or int(self.value).bit_length())) - 1):x}{w}"


Expr = RegExpr | MemExpr | ConstExpr


# ---------------------------------------------------------------------------
# Pieces and location entries
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Piece:
    """One placed fragment of a variable.

    Parameters
    ----------
    source:
        Atomic expression yielding a source integer.
    var_offset:
        Destination bit offset inside the variable (LSB numbering).
    bit_offset:
        Starting bit inside the source integer (LSB numbering), default 0.
    bit_width:
        Number of bits to cut from the source.  ``None`` means "from
        ``bit_offset`` to the end of the source's native width".
    """

    source: Expr
    var_offset: int = 0
    bit_offset: int = 0
    bit_width: int | None = None

    def slice_width(self, source_native_width: int) -> int:
        if self.bit_width is not None:
            return self.bit_width
        return source_native_width - self.bit_offset

    def validate(self, variable_bits: int, source_native_width: int) -> None:
        from .errors import InvalidLocationError

        if self.var_offset < 0:
            raise InvalidLocationError(f"var_offset must be >= 0, got {self.var_offset}")
        if self.bit_offset < 0:
            raise InvalidLocationError(f"bit_offset must be >= 0, got {self.bit_offset}")
        width = self.slice_width(source_native_width)
        if width <= 0:
            raise InvalidLocationError(
                f"piece slice width must be positive (bit_offset={self.bit_offset}, "
                f"source width={source_native_width}, bit_width={self.bit_width})"
            )
        if self.bit_offset + width > source_native_width and self.bit_width is not None:
            # Slicing past the source end is allowed only for bits the snapshot
            # simply does not provide?  No: an explicit slice must be within the
            # expression's declared width.
            raise InvalidLocationError(
                f"piece reads source bits [{self.bit_offset}, {self.bit_offset + width}) "
                f"but source width is {source_native_width}"
            )
        if self.var_offset + width > variable_bits:
            raise InvalidLocationError(
                f"piece lands at variable bits [{self.var_offset}, {self.var_offset + width}) "
                f"but variable is only {variable_bits} bits wide"
            )

    def describe(self) -> str:
        width = self.bit_width if self.bit_width is not None else "to-end"
        return (
            f"{self.source.describe()} -> var[{self.var_offset}:"
            f"{self.var_offset + (self.bit_width or 0)}] "
            f"src_bit={self.bit_offset} width={width}"
        )


@dataclass(frozen=True)
class LocationRange:
    """Half-open instruction-address interval ``[start, end)``."""

    start: int
    end: int

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError(f"invalid address range [0x{self.start:x}, 0x{self.end:x})")

    def contains(self, pc: int) -> bool:
        return self.start <= pc < self.end

    def __repr__(self) -> str:
        return f"LocationRange(0x{self.start:x}, 0x{self.end:x})"


InlinePath = tuple[Any, ...]


def normalize_inline_path(path: "Sequence[Any] | str | None") -> InlinePath:
    """Normalize an inline instance path to a tuple.

    ``None``/``()`` denotes the outermost (root) instance.  A plain string is
    treated as a single instance key.
    """
    if path is None:
        return ()
    if isinstance(path, str):
        return (path,)
    return tuple(path)


@dataclass(frozen=True)
class LocationEntry:
    """A location expression valid for PCs in ``range`` and inline path."""

    range: LocationRange
    pieces: tuple[Piece, ...]
    inline_path: InlinePath = ()
    label: str | None = None

    def matches(self, pc: int, inline_path: InlinePath) -> bool:
        return self.inline_path == inline_path and self.range.contains(pc)


@dataclass(frozen=True)
class VariableSpec:
    """A named variable instance in one source/inline layer.

    ``scope`` identifies the lexical/inline layer where the variable is
    declared (``()`` for the outermost function).  The entries themselves carry
    the concrete inline instance path at which each expression is valid; two
    ``VariableSpec`` objects may share ``name`` (same-named variables in
    different inline layers).
    """

    name: str
    bits: int
    entries: tuple[LocationEntry, ...] = ()
    scope: InlinePath = ()

    def __post_init__(self) -> None:
        if self.bits <= 0:
            raise ValueError(f"variable {self.name!r} width must be positive, got {self.bits}")
        for entry in self.entries:
            if not entry.pieces:
                raise ValueError(f"variable {self.name!r} has an entry without pieces")


# ---------------------------------------------------------------------------
# Evaluation result model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceOrigin:
    """Provenance of one bit contribution (kept for conflict reporting)."""

    kind: str
    piece_index: int
    detail: str
    register: str | None = None
    address: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "piece_index": self.piece_index,
            "detail": self.detail,
            "register": self.register,
            "address": None if self.address is None else f"0x{self.address:x}",
        }


@dataclass(frozen=True)
class ConflictOption:
    """One known source's asserted value for a conflicted bit."""

    value: int  # 0 or 1
    source: SourceOrigin

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "source": self.source.to_dict()}


@dataclass(frozen=True)
class BitConflict:
    """A single variable bit where >=2 known sources disagree.

    All known contributions are retained in ``options`` so neither side is
    silently dropped.
    """

    bit: int
    options: tuple[ConflictOption, ...]

    @property
    def values(self) -> tuple[int, ...]:
        seen: list[int] = []
        for opt in self.options:
            if opt.value not in seen:
                seen.append(opt.value)
        return tuple(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bit": self.bit,
            "bit_position": f"bit {self.bit} (LSB numbering)",
            "values": list(self.values),
            "sources": [opt.to_dict() for opt in self.options],
        }


@dataclass
class VariableResult:
    """Restoration result for one variable at one ``(pc, inline_path)``.

    Masks are all exactly ``width`` bits wide (no bits above ``width-1``).

    * ``value`` — assembled integer.  Bits where all known sources agree carry
      the agreed value; fully unknown bits and conflicted bits are zero in
      ``value`` (a deterministic placeholder, **not** a claim about the bit).
    * ``known_mask`` — bits whose ``value`` bit is authoritative: exactly one
      consistent known assertion.  This is the "same-width known-bit mask"
      returned alongside ``value``.
    * ``covered_mask`` — bits covered by at least one known snapshot source
      (includes conflicted bits).
    * ``unknown_mask`` — bits with no readable source (memory holes / absent
      registers / slices past source width).
    * ``conflict_mask`` — bits with contradictory known sources.
    """

    name: str
    width: int
    value: int
    known_mask: int
    covered_mask: int
    unknown_mask: int
    conflict_mask: int
    conflicts: tuple[BitConflict, ...] = ()
    pc: int = 0
    inline_path: InlinePath = ()
    selected_label: str | None = None
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        width_mask = bit_mask(self.width)
        self.value &= width_mask
        self.known_mask &= width_mask
        self.covered_mask &= width_mask
        self.unknown_mask &= width_mask
        self.conflict_mask &= width_mask
        # Invariant: the three states partition the variable bits.
        assert (self.known_mask | self.unknown_mask | self.conflict_mask) == width_mask
        assert (self.known_mask & self.unknown_mask) == 0
        assert (self.known_mask & self.conflict_mask) == 0
        assert (self.unknown_mask & self.conflict_mask) == 0
        assert self.covered_mask == (self.known_mask | self.conflict_mask)

    # -- convenience ------------------------------------------------------
    def bit_state(self, bit: int) -> BitState:
        if (self.conflict_mask >> bit) & 1:
            return BitState.CONFLICT
        if (self.known_mask >> bit) & 1:
            return BitState.CONSISTENT
        return BitState.UNKNOWN

    def known_value(self) -> int:
        """Return ``value`` with only authoritative bits (unknown/conflict zero)."""
        return self.value & self.known_mask

    def conflicting_bits(self) -> list[int]:
        return [c.bit for c in self.conflicts]

    def conflict_at(self, bit: int) -> BitConflict | None:
        for conflict in self.conflicts:
            if conflict.bit == bit:
                return conflict
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "width": self.width,
            "pc": f"0x{self.pc:x}",
            "inline_path": list(self.inline_path),
            "value": f"0x{self.value:x}",
            "known_mask": f"0x{self.known_mask:x}",
            "covered_mask": f"0x{self.covered_mask:x}",
            "unknown_mask": f"0x{self.unknown_mask:x}",
            "conflict_mask": f"0x{self.conflict_mask:x}",
            "known_value": f"0x{self.known_value():x}",
            "conflicts": [c.to_dict() for c in self.conflicts],
            "warnings": list(self.warnings),
            "selected_label": self.selected_label,
        }

    # -- ergonomic access -------------------------------------------------
    def __iter__(self):
        """Allow ``value, known_mask = result``."""
        return iter((self.value, self.known_mask))

    def __getitem__(self, key: str) -> Any:
        if isinstance(key, str):
            data = self.to_dict()
            if key not in data:
                raise KeyError(key)
            return data[key]
        return (self.value, self.known_mask)[key]

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"VariableResult(name={self.name!r}, width={self.width}, "
            f"value=0x{self.value:x}, known_mask=0x{self.known_mask:x}, "
            f"conflicts={len(self.conflicts)})"
        )
