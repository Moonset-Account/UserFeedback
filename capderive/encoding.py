"""Bounded capability derivation.

Encoding convention (self-contained, see README for the full derivation):

* A capability is a half-open address interval ``[base, end)`` together with a
  permission bit mask.
* An encoding has three unsigned fields: exponent ``E`` (``e_bits`` wide),
  base mantissa ``B`` and end mantissa ``T`` (each ``m_bits`` wide).
* Endpoint granularity is ``G = 2 ** E``; an encoded mantissa ``M`` denotes the
  truncated endpoint residue ``M * G``.
* The alignment window of cursor ``c`` has period ``P``.  By default
  ``P = 2 ** (E + m_bits)``; an explicit period may be supplied but must be a
  positive integer multiple of ``G`` of at least ``2 ** m_bits * G``.
* Endpoints are rebuilt with :func:`nearest_congruent`: the address congruent
  to the truncated endpoint modulo ``P`` that is nearest to the cursor.  When
  the cursor is exactly on the midpoint of two congruent addresses the smaller
  one is chosen ("等距取小地址").
* After base reconstruction, the end endpoint is expanded forward by whole
  periods until it lies strictly above the base.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping, Optional, Sequence

# ---------------------------------------------------------------------------
# Violation reason labels (part of the public diagnostic surface)
# ---------------------------------------------------------------------------

CHILD_NOT_COVERED = "child_not_covered"
PARENT_OVERFLOW_LOW = "parent_overflow_low"
PARENT_OVERFLOW_HIGH = "parent_overflow_high"
FORBIDDEN_OVERLAP = "forbidden_overlap"

_ALL_REASONS = (
    CHILD_NOT_COVERED,
    PARENT_OVERFLOW_LOW,
    PARENT_OVERFLOW_HIGH,
    FORBIDDEN_OVERLAP,
)


# ---------------------------------------------------------------------------
# Value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Capability:
    """A half-open capability ``[base, end)`` with permission bits."""

    base: int
    end: int
    permissions: int

    def __post_init__(self) -> None:
        if not isinstance(self.base, int) or not isinstance(self.end, int):
            raise TypeError("capability endpoints must be integers")
        if not isinstance(self.permissions, int):
            raise TypeError("permissions must be an integer bit mask")
        if self.base < 0 or self.end < 0:
            raise ValueError("capability addresses must be non-negative")
        if self.end < self.base:
            raise ValueError("capability end must not precede base")
        if self.permissions < 0:
            raise ValueError("permissions must be non-negative")


@dataclass(frozen=True)
class Encoding:
    """One concrete legal encoding of a pair of truncated endpoints."""

    exponent: int
    base_mantissa: int
    end_mantissa: int
    granularity: int
    period: int
    e_bits: int
    m_bits: int

    @property
    def encoded_value(self) -> int:
        """Packed integer used for tie-breaking (smaller wins)."""
        width = self.m_bits
        return (
            (self.exponent << (2 * width))
            | (self.base_mantissa << width)
            | self.end_mantissa
        )


@dataclass(frozen=True)
class DerivedCapability:
    """The winning derived capability with bookkeeping data."""

    capability: Capability
    encoding: Encoding
    worst_extra_bytes: int


@dataclass(frozen=True)
class FailureRun:
    """A maximal consecutive run of cursor positions that fail an encoding."""

    run_index: int
    cursor_lo: int
    cursor_hi: int
    reasons: frozenset[str]

    @property
    def length(self) -> int:
        return self.cursor_hi - self.cursor_lo + 1


@dataclass(frozen=True)
class CandidateReport:
    """Diagnostic record for one enumerated encoding."""

    encoding: Encoding
    valid: bool
    failure_runs: tuple[FailureRun, ...]
    failing_cursor_count: int
    worst_extra_bytes: int
    reason_counts: Mapping[str, int]


@dataclass(frozen=True)
class DerivationResult:
    """Outcome of :func:`derive_capability`."""

    success: bool
    derived: Optional[DerivedCapability]
    valid_candidates: tuple[DerivedCapability, ...]
    candidates: tuple[CandidateReport, ...]
    failure: Optional["DerivationFailure"]

    def unwrap(self) -> DerivedCapability:
        """Return the derived capability or raise the recorded failure."""
        if self.derived is None:
            assert self.failure is not None
            raise self.failure
        return self.derived


class DerivationFailure(Exception):
    """Raised when no encoding survives every legal cursor position."""

    def __init__(
        self,
        message: str,
        candidates: Sequence[CandidateReport],
        closest: Sequence[CandidateReport],
        reason_totals: Mapping[str, int],
    ) -> None:
        super().__init__(message)
        self.candidates = tuple(candidates)
        self.closest = tuple(closest)
        self.reason_totals = dict(reason_totals)


# ---------------------------------------------------------------------------
# Primitive encoding rules
# ---------------------------------------------------------------------------


def nearest_congruent(x: int, period: int, target: Optional[int] = None) -> int:
    """Return the address congruent to ``target`` modulo ``period`` nearest ``x``.

    ``target`` defaults to 0, i.e. the address is a period multiple.  When ``x``
    is exactly halfway between two congruent addresses the smaller one wins.
    Works for negative ``x``/``target`` as well.
    """
    if period <= 0:
        raise ValueError("period must be positive")
    if target is None:
        target = 0
    # Smallest residue r of target in [0, period); every congruent address is
    # r + k * period.
    r = target % period
    k = (x - r) // period  # floor division: k and k+1 bracket x
    low = r + k * period
    high = low + period
    # Distance comparison with the tie resolved toward the smaller address.
    if x - low <= high - x:
        return low
    return high


def _resolve_period(
    period: None | int | Mapping[int, int] | Callable[[int], int],
    exponent: int,
    e_bits: int,
    m_bits: int,
) -> int:
    natural = 1 << (exponent + m_bits)
    if period is None:
        return natural
    if isinstance(period, int):
        resolved = period
    elif isinstance(period, Mapping):
        resolved = period.get(exponent, natural)
    elif callable(period):
        resolved = period(exponent)
    else:
        raise TypeError("period must be None, an int, a mapping, or a callable")
    if not isinstance(resolved, int) or resolved <= 0:
        raise ValueError("resolved period must be a positive integer")
    granularity = 1 << exponent
    if resolved % granularity != 0:
        raise ValueError(
            f"period {resolved} must be a multiple of granularity {granularity}"
        )
    if resolved < (1 << m_bits) * granularity:
        raise ValueError(
            "period must be at least 2**m_bits * granularity so every mantissa "
            f"is a distinct residue (got {resolved}, need "
            f"{(1 << m_bits) * granularity})"
        )
    return resolved


def reconstruct(
    cursor: int,
    exponent: int,
    base_mantissa: int,
    end_mantissa: int,
    m_bits: int,
    period: Optional[int] = None,
) -> tuple[int, int]:
    """Rebuild ``(base, end)`` for an encoding at a given cursor position.

    ``period`` defaults to the natural window ``2 ** (exponent + m_bits)``.
    """
    if m_bits <= 0:
        raise ValueError("m_bits must be positive")
    if exponent < 0:
        raise ValueError("exponent must be non-negative")
    mantissa_limit = 1 << m_bits
    if not (0 <= base_mantissa < mantissa_limit):
        raise ValueError("base mantissa outside its field width")
    if not (0 <= end_mantissa < mantissa_limit):
        raise ValueError("end mantissa outside its field width")
    if cursor < 0:
        raise ValueError("cursor must be non-negative")
    granularity = 1 << exponent
    if period is None:
        window = 1 << (exponent + m_bits)
    else:
        window = period
        if window <= 0 or window % granularity != 0:
            raise ValueError("period must be a positive multiple of granularity")
        if window < mantissa_limit * granularity:
            raise ValueError("period too small for the mantissa field")

    truncated_base = base_mantissa * granularity
    truncated_end = end_mantissa * granularity

    # Rebuild each truncated endpoint against the cursor's alignment window.
    base = nearest_congruent(cursor, window, truncated_base)
    end = nearest_congruent(cursor, window, truncated_end)

    # Forward-expand the end endpoint by whole agreed periods until it is
    # strictly above the base (half-open, non-empty interval).
    while end <= base:
        end += window
    return base, end


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _check_range(name: str, lo: int, hi: int) -> None:
    if not isinstance(lo, int) or not isinstance(hi, int):
        raise TypeError(f"{name} endpoints must be integers")
    if lo < 0 or hi < 0:
        raise ValueError(f"{name} addresses must be non-negative")
    if hi < lo:
        raise ValueError(f"{name} must be a non-empty half-open interval [lo, hi)")


def _intervals_overlap(a_lo: int, a_hi: int, b_lo: int, b_hi: int) -> bool:
    return a_lo < b_hi and b_lo < a_hi


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def derive_capability(
    parent: Capability,
    child_range: tuple[int, int],
    cursor_range: tuple[int, int],
    forbidden: Sequence[tuple[int, int]],
    e_bits: int,
    m_bits: int,
    child_permissions: Optional[int] = None,
    period: None | int | Mapping[int, int] | Callable[[int], int] = None,
) -> DerivationResult:
    """Derive the tightest feasible bounded capability for a child object.

    Parameters
    ----------
    parent:
        The capability being narrowed.
    child_range:
        Required half-open child interval ``[lo, hi)``.
    cursor_range:
        Every legal cursor position, as the inclusive integer range
        ``(cursor_lo, cursor_hi)``.
    forbidden:
        Adjacent half-open segments that must never be exposed.
    e_bits, m_bits:
        Widths of the exponent field and of each mantissa field.
    child_permissions:
        Rights requested for the child.  Defaults to the parent rights; any
        requested right missing on the parent is a ``ValueError`` because
        permissions may only narrow.
    period:
        Optional override of the alignment-window period.  ``None`` selects the
        natural period ``2 ** (E + m_bits)``; an int applies to every exponent,
        a mapping or callable resolves per exponent.
    """
    if not isinstance(parent, Capability):
        raise TypeError("parent must be a Capability")
    if not isinstance(e_bits, int) or e_bits <= 0:
        raise ValueError("e_bits must be a positive integer")
    if not isinstance(m_bits, int) or m_bits <= 0:
        raise ValueError("m_bits must be a positive integer")

    child_lo, child_hi = child_range
    cursor_lo, cursor_hi = cursor_range
    _check_range("child_range", child_lo, child_hi)
    if not isinstance(cursor_lo, int) or not isinstance(cursor_hi, int):
        raise TypeError("cursor_range endpoints must be integers")
    if cursor_lo < 0 or cursor_hi < 0 or cursor_hi < cursor_lo:
        raise ValueError("cursor_range must be a non-empty inclusive integer range")

    if not (parent.base <= child_lo < child_hi <= parent.end):
        raise ValueError("child_range must lie inside the parent capability")
    # cursor_range is inclusive on both ends, so its upper bound must stay
    # below the half-open parent end.
    if not (parent.base <= cursor_lo <= cursor_hi < parent.end):
        raise ValueError("cursor_range must lie inside the parent capability")

    cleaned_forbidden: list[tuple[int, int]] = []
    for index, segment in enumerate(forbidden):
        seg_lo, seg_hi = segment
        _check_range(f"forbidden[{index}]", seg_lo, seg_hi)
        if _intervals_overlap(seg_lo, seg_hi, child_lo, child_hi):
            raise ValueError(
                f"forbidden[{index}] overlaps the required child range"
            )
        cleaned_forbidden.append((seg_lo, seg_hi))

    requested_rights = parent.permissions if child_permissions is None else child_permissions
    if not isinstance(requested_rights, int) or requested_rights < 0:
        raise ValueError("child_permissions must be a non-negative bit mask")
    if requested_rights & ~parent.permissions:
        raise ValueError(
            "child permissions may only narrow: requested rights "
            f"{requested_rights:#x} exceed parent rights {parent.permissions:#x}"
        )

    exponent_limit = 1 << e_bits
    mantissa_limit = 1 << m_bits

    reports: list[CandidateReport] = []
    valid_derivations: list[DerivedCapability] = []
    reason_totals: dict[str, int] = {reason: 0 for reason in _ALL_REASONS}
    any_encoding = False

    for exponent in range(exponent_limit):
        granularity = 1 << exponent
        window = _resolve_period(period, exponent, e_bits, m_bits)
        for base_mantissa in range(mantissa_limit):
            for end_mantissa in range(mantissa_limit):
                any_encoding = True
                encoding = Encoding(
                    exponent=exponent,
                    base_mantissa=base_mantissa,
                    end_mantissa=end_mantissa,
                    granularity=granularity,
                    period=window,
                    e_bits=e_bits,
                    m_bits=m_bits,
                )

                failure_runs: list[FailureRun] = []
                reason_counts: dict[str, int] = {reason: 0 for reason in _ALL_REASONS}
                failing_cursors = 0
                worst_extra: Optional[int] = None

                run_open = False
                run_lo = 0
                run_hi = 0
                run_reasons: set[str] = set()
                first_base: Optional[int] = None
                first_end: Optional[int] = None

                def _close_run() -> None:
                    nonlocal run_open
                    if run_open:
                        failure_runs.append(
                            FailureRun(
                                run_index=len(failure_runs),
                                cursor_lo=run_lo,
                                cursor_hi=run_hi,
                                reasons=frozenset(run_reasons),
                            )
                        )
                        run_open = False
                        run_reasons.clear()

                for cursor in range(cursor_lo, cursor_hi + 1):
                    base, end = reconstruct(
                        cursor,
                        exponent,
                        base_mantissa,
                        end_mantissa,
                        m_bits,
                        window,
                    )
                    if first_base is None:
                        first_base, first_end = base, end

                    reasons: list[str] = []
                    if base > child_lo or end < child_hi:
                        reasons.append(CHILD_NOT_COVERED)
                    if base < parent.base:
                        reasons.append(PARENT_OVERFLOW_LOW)
                    if end > parent.end:
                        reasons.append(PARENT_OVERFLOW_HIGH)
                    for seg_lo, seg_hi in cleaned_forbidden:
                        if _intervals_overlap(base, end, seg_lo, seg_hi):
                            reasons.append(FORBIDDEN_OVERLAP)
                            break

                    # Extra exposed bytes; clamped at zero because an encoding
                    # that fails to cover the child has no meaningful positive
                    # exposure score until it is rejected for that reason.
                    extra = max(0, (child_lo - base) + (end - child_hi))
                    worst_extra = extra if worst_extra is None else max(worst_extra, extra)

                    if reasons:
                        failing_cursors += 1
                        reason_set = frozenset(reasons)
                        for reason in reasons:
                            reason_counts[reason] += 1
                            reason_totals[reason] += 1
                        if not run_open:
                            run_open = True
                            run_lo = cursor
                            run_hi = cursor
                            run_reasons = set(reason_set)
                        else:
                            run_hi = cursor
                            run_reasons.update(reason_set)
                    else:
                        _close_run()

                _close_run()
                assert worst_extra is not None  # cursor range is non-empty

                report = CandidateReport(
                    encoding=encoding,
                    valid=failing_cursors == 0,
                    failure_runs=tuple(failure_runs),
                    failing_cursor_count=failing_cursors,
                    worst_extra_bytes=worst_extra,
                    reason_counts=dict(reason_counts),
                )
                reports.append(report)

                if report.valid:
                    assert first_base is not None and first_end is not None
                    derived_cap = Capability(
                        base=first_base,
                        end=first_end,
                        permissions=requested_rights,
                    )
                    valid_derivations.append(
                        DerivedCapability(
                            capability=derived_cap,
                            encoding=encoding,
                            worst_extra_bytes=worst_extra,
                        )
                    )

    valid_derivations.sort(
        key=lambda item: (
            item.worst_extra_bytes,
            item.encoding.encoded_value,
        )
    )

    if valid_derivations:
        return DerivationResult(
            success=True,
            derived=valid_derivations[0],
            valid_candidates=tuple(valid_derivations),
            candidates=tuple(reports),
            failure=None,
        )

    # No solution: point at the cursor segments that relaxed the boundaries.
    closest = sorted(
        reports,
        key=lambda report: (
            report.failing_cursor_count,
            report.encoding.encoded_value,
        ),
    )[:3]

    segments: list[str] = []
    for report in closest:
        for run in report.failure_runs:
            reason_text = ",".join(sorted(run.reasons))
            segments.append(
                f"encoding E={report.encoding.exponent} "
                f"B={report.encoding.base_mantissa} T={report.encoding.end_mantissa} "
                f"fails on cursors [{run.cursor_lo}..{run.cursor_hi}] "
                f"({run.length} position(s); {reason_text})"
            )
    headline = segments[0] if segments else "no encodings enumerated"
    message = (
        "no encoding covers the child object, stays inside the parent and "
        "avoids every forbidden segment for all legal cursors; the closest "
        f"encodings relaxed the bounds as follows: {headline}"
    )
    if len(segments) > 1:
        message += "; " + "; ".join(segments[1:])
    if not any_encoding:
        message = "no legal encodings exist for the supplied field widths"

    failure = DerivationFailure(
        message=message,
        candidates=reports,
        closest=closest,
        reason_totals=reason_totals,
    )
    return DerivationResult(
        success=False,
        derived=None,
        valid_candidates=(),
        candidates=tuple(reports),
        failure=failure,
    )


def derive_or_raise(
    parent: Capability,
    child_range: tuple[int, int],
    cursor_range: tuple[int, int],
    forbidden: Sequence[tuple[int, int]],
    e_bits: int,
    m_bits: int,
    child_permissions: Optional[int] = None,
    period: None | int | Mapping[int, int] | Callable[[int], int] = None,
) -> DerivedCapability:
    """Same as :func:`derive_capability` but raises :class:`DerivationFailure`."""
    return derive_capability(
        parent,
        child_range,
        cursor_range,
        forbidden,
        e_bits,
        m_bits,
        child_permissions,
        period,
    ).unwrap()
