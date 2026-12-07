"""Core data structures for reel/strip audit.

Conventions
-----------
* Reel physical positions are 0-based integers in ``range(reel.length)``.
* The cyclic edge counter satisfies ``code(position) == position % reel.modulus``.
* Strip *local positions* are physical offsets measured along the strip, so
  a missing cell (gap) still occupies one local position.  Readings, anchors
  and fingerprints are keyed by local position.
* A placement pins a strip to the reel via an orientation (``FORWARD`` /
  ``REVERSE``) and ``start`` = reel position of local position 0:

  - forward: ``reel_position(i) = start + i``
  - reverse: ``reel_position(i) = start - i``
"""

from dataclasses import dataclass, field
from typing import Any, Mapping, Tuple

from .errors import AuditError

#: Strip scanned in the same direction as reel frame numbering.
FORWARD = 1
#: Strip scanned in the opposite direction (whole-strip flip only).
REVERSE = -1

_ABSOLUTE_KIND = "absolute"
_FINGERPRINT_KIND = "fingerprint"


def _check_int(name: str, value: Any, *, min_value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AuditError(f"{name} must be an integer, got {type(value).__name__}")
    if value < min_value:
        raise AuditError(f"{name} must be >= {min_value}, got {value}")


@dataclass(frozen=True)
class ReelSpec:
    """A finite reel of ``length`` physical positions with a cyclic code."""

    length: int
    modulus: int

    def __post_init__(self) -> None:
        _check_int("length", self.length, min_value=1)
        _check_int("modulus", self.modulus, min_value=1)


@dataclass(frozen=True)
class Identity:
    """Identifier of a physical frame across strips.

    Frames carrying a known absolute frame number are identified by that
    number; otherwise a distinguishable picture fingerprint is used.  Use the
    :meth:`absolute` / :meth:`fingerprint` constructors rather than building
    instances directly.
    """

    kind: str
    value: Any

    @classmethod
    def absolute(cls, frame_no: int) -> "Identity":
        return cls(_ABSOLUTE_KIND, frame_no)

    @classmethod
    def fingerprint(cls, value: Any) -> "Identity":
        return cls(_FINGERPRINT_KIND, value)

    @property
    def is_absolute(self) -> bool:
        return self.kind == _ABSOLUTE_KIND

    @property
    def is_fingerprint(self) -> bool:
        return self.kind == _FINGERPRINT_KIND

    def _sort_key(self) -> Tuple[str, str]:
        # repr keeps ordering total even when values have mixed types.
        return self.kind, repr(self.value)

    def __lt__(self, other: "Identity") -> bool:
        if not isinstance(other, Identity):
            return NotImplemented
        return self._sort_key() < other._sort_key()

    def __str__(self) -> str:
        if self.is_absolute:
            return f"absolute(frame={self.value})"
        return f"fingerprint({self.value!r})"


@dataclass(frozen=True)
class Strip:
    """One scanned film strip.

    Parameters
    ----------
    strip_id:
        Unique non-empty label.
    span:
        Number of local positions on the strip (including gaps).  Valid local
        positions are ``range(span)``.
    readings:
        Local position -> edge counter value read there.  Values must satisfy
        ``0 <= value < reel.modulus``.
    anchors:
        Local position -> known absolute reel frame number.  Values must be
        within ``range(reel.length)``.
    fingerprints:
        Local position -> hashable picture fingerprint of a distinguishable
        frame.
    gaps:
        Half-open missing-cell intervals ``(lo, hi)`` over local positions.
        No reading/anchor/fingerprint may sit inside a gap.
    """

    strip_id: str
    span: int
    readings: Mapping[int, int] = field(default_factory=dict)
    anchors: Mapping[int, int] = field(default_factory=dict)
    fingerprints: Mapping[int, Any] = field(default_factory=dict)
    gaps: Tuple[Tuple[int, int], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.strip_id, str) or not self.strip_id:
            raise AuditError("strip_id must be a non-empty string")
        _check_int("span", self.span, min_value=1)

        normalized_gaps = self._normalize_gaps()
        gap_positions = set()
        for lo, hi in normalized_gaps:
            gap_positions.update(range(lo, hi))

        readings = self._check_position_map(
            "readings", self.readings, gap_positions, hashable_values=False
        )
        anchors = self._check_position_map(
            "anchors", self.anchors, gap_positions, hashable_values=False
        )
        fingerprints = self._check_position_map(
            "fingerprints", self.fingerprints, gap_positions, hashable_values=True
        )

        # Frozen dataclass: install immutable normalized copies once.
        object.__setattr__(self, "gaps", normalized_gaps)
        object.__setattr__(self, "readings", readings)
        object.__setattr__(self, "anchors", anchors)
        object.__setattr__(self, "fingerprints", fingerprints)

    def _normalize_gaps(self) -> Tuple[Tuple[int, int], ...]:
        raw = list(self.gaps)
        intervals = []
        for item in raw:
            try:
                lo, hi = item
            except (TypeError, ValueError) as exc:
                raise AuditError(
                    f"gap {item!r} must be a (lo, hi) pair"
                ) from exc
            _check_int("gap lo", lo, min_value=0)
            _check_int("gap hi", hi, min_value=1)
            if hi > self.span:
                raise AuditError(f"gap {item!r} exceeds strip span {self.span}")
            if lo >= hi:
                raise AuditError(f"gap {item!r} must satisfy lo < hi")
            intervals.append((lo, hi))
        intervals.sort()
        for (_, prev_hi), (lo, _) in zip(intervals, intervals[1:]):
            if lo < prev_hi:
                raise AuditError("gaps must not overlap")
        return tuple(intervals)

    def _check_position_map(
        self,
        name: str,
        mapping: Any,
        gap_positions: set,
        *,
        hashable_values: bool,
    ) -> Mapping[int, Any]:
        if not isinstance(mapping, Mapping):
            raise AuditError(f"{name} must be a mapping")
        checked = {}
        for key, value in mapping.items():
            if isinstance(key, bool) or not isinstance(key, int):
                raise AuditError(
                    f"{name} position must be an integer, got {type(key).__name__}"
                )
            if key >= self.span:
                raise AuditError(
                    f"{name} position {key} exceeds strip span {self.span}"
                )
            if key in gap_positions:
                raise AuditError(f"{name} position {key} falls inside a gap")
            if hashable_values:
                try:
                    hash(value)
                except TypeError as exc:
                    raise AuditError(
                        f"{name} value at position {key} must be hashable"
                    ) from exc
            else:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise AuditError(
                        f"{name} value must be an integer, got "
                        f"{type(value).__name__}"
                    )
                if value < 0:
                    raise AuditError(
                        f"{name} value must be non-negative, got {value}"
                    )
            checked[key] = value
        return dict(sorted(checked.items()))


@dataclass(frozen=True)
class Placement:
    """One feasible (orientation, start) placement of a strip."""

    strip_id: str
    orientation: int
    start: int

    def __post_init__(self) -> None:
        if self.orientation not in (FORWARD, REVERSE):
            raise AuditError(
                f"orientation must be FORWARD ({FORWARD}) or REVERSE ({REVERSE})"
            )
        _check_int("start", self.start, min_value=0)

    def reel_position(self, local_position: int) -> int:
        """Reel physical position of a local strip position."""
        if self.orientation == FORWARD:
            return self.start + local_position
        return self.start - local_position

    @property
    def direction(self) -> str:
        return "forward" if self.orientation == FORWARD else "reverse"


@dataclass(frozen=True)
class Evidence:
    """A frame adjacency that holds in every feasible whole-reel reading."""

    identity_a: Identity
    position_a: int
    identity_b: Identity
    position_b: int

    def __post_init__(self) -> None:
        if self.position_b != self.position_a + 1:
            raise AuditError("evidence positions must be consecutive")


@dataclass(frozen=True)
class AuditReport:
    """Result of :func:`reel_audit.audit`.

    Attributes
    ----------
    feasible:
        ``True`` iff at least one complete whole-reel interpretation exists.
    candidates:
        Every feasible :class:`Placement` per strip id, independently of the
        global overlap constraints.
    solutions:
        Every feasible whole-reel interpretation; each solution is a tuple of
        placements ordered by strip id.
    evidence:
        Adjacent frame pairs identical in position and identity across *all*
        solutions.
    """

    feasible: bool
    candidates: Mapping[str, Tuple[Placement, ...]]
    solutions: Tuple[Tuple[Placement, ...], ...]
    evidence: Tuple[Evidence, ...]


__all__ = [
    "FORWARD",
    "REVERSE",
    "ReelSpec",
    "Strip",
    "Identity",
    "Placement",
    "Evidence",
    "AuditReport",
]
