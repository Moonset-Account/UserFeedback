"""Superimposition / registration-offset / public-threshold verification.

Geometry
--------
The printed card is a raster of ``height`` micro-rows and
``width * microcells`` micro-columns (each secret pixel is a horizontal strip
of ``m`` microcells).  An :class:`~card_reviewer.model.RegistrationOffset`
shifts card B's raster by ``(sx, sy)`` microcells relative to card A: the
stacked coordinate ``(c, r)`` reads card A at ``(c, r)`` and card B at
``(c - sx, r - sy)``; coordinates outside a card's raster are treated as
transparent (bit ``0``).

The transparency combination is ``or`` for physical transparent films
(opaque black ink on either card makes the stacked cell black).  ``and`` is
also provided as a declared alternative combination rule for auditing.

The public threshold ``t`` decodes secret pixel ``i`` as black (``1``) iff the
number of black stacked microcells inside A's nominal ``m``-cell window for
that pixel is ``>= t``.

The verifier is exhaustive over every distinct printed card pair in the exact
joint distribution of the rule, for every input offset and every target
pattern, and returns concrete failure witnesses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Sequence

from .distribution import build_joint_card_distribution
from .model import GenerationRule, Observation, RegistrationOffset

ZERO = Fraction(0, 1)

TRANSPARENCY_RULES = ("or", "and")
_COMBINERS = {
    "or": lambda a, b: a | b,
    "and": lambda a, b: a & b,
}


@dataclass
class DecodeFailure:
    """One decoded-pixel mismatch for one printed card pair / offset."""

    pattern: Observation
    offset: RegistrationOffset
    card_a: Observation
    card_b: Observation
    probability: Fraction
    pixel_index: int
    expected: int
    decoded: int
    black_count: int
    threshold: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "pattern": list(self.pattern),
            "offset": self.offset.to_dict(),
            "card_a": list(self.card_a),
            "card_b": list(self.card_b),
            "probability": {
                "numerator": self.probability.numerator,
                "denominator": self.probability.denominator,
            },
            "pixel_index": self.pixel_index,
            "expected": self.expected,
            "decoded": self.decoded,
            "black_count": self.black_count,
            "threshold": self.threshold,
        }


@dataclass
class ReconstructionCheck:
    """Result of checking one target pattern under one registration offset."""

    pattern: Observation
    offset: RegistrationOffset
    threshold: int
    transparency: str
    ok: bool
    outcomes_checked: int
    failed_outcome_count: int
    failures: list[DecodeFailure] = field(default_factory=list)
    # Observed stacked black counts per pixel, grouped by expected colour.
    black_pixel_counts: list[int] = field(default_factory=list)
    white_pixel_counts: list[int] = field(default_factory=list)

    @property
    def max_white_count(self) -> int | None:
        return max(self.white_pixel_counts) if self.white_pixel_counts else None

    @property
    def min_black_count(self) -> int | None:
        return min(self.black_pixel_counts) if self.black_pixel_counts else None

    @property
    def feasible_threshold_interval(self) -> tuple[int, int] | None:
        """Integer thresholds ``t`` with ``max_white < t <= min_black``.

        Returns ``(lower_inclusive, upper_inclusive)`` or ``None`` when no
        threshold can separate the two colours for this pattern/offset over
        all print outcomes.
        """
        mw = self.max_white_count
        mb = self.min_black_count
        if mw is None or mb is None:
            return None
        lo = mw + 1
        hi = mb
        return (lo, hi) if lo <= hi else None

    def to_dict(self, *, max_failures: int | None = 50) -> dict[str, Any]:
        failures = self.failures
        truncated = False
        if max_failures is not None and len(failures) > max_failures:
            failures = failures[:max_failures]
            truncated = True
        return {
            "pattern": list(self.pattern),
            "offset": self.offset.to_dict(),
            "threshold": self.threshold,
            "transparency": self.transparency,
            "ok": self.ok,
            "outcomes_checked": self.outcomes_checked,
            "failed_outcome_count": self.failed_outcome_count,
            "failure_pixel_count": len(self.failures),
            "failures_truncated": truncated,
            "failures": [f.to_dict() for f in failures],
            "max_white_black_count": self.max_white_count,
            "min_black_black_count": self.min_black_count,
            "feasible_threshold_interval": (
                list(self.feasible_threshold_interval)
                if self.feasible_threshold_interval is not None
                else None
            ),
        }


@dataclass
class ReconstructionReport:
    """All pattern x offset reconstruction checks."""

    threshold: int
    transparency: str
    checks: list[ReconstructionCheck]

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    def checks_for_offset(self, offset: RegistrationOffset) -> list[ReconstructionCheck]:
        return [c for c in self.checks if c.offset == offset]

    def to_dict(self, *, max_failures: int | None = 50) -> dict[str, Any]:
        return {
            "threshold": self.threshold,
            "transparency": self.transparency,
            "ok": self.ok,
            "check_count": len(self.checks),
            "all_offsets_read_back": self.ok,
            "checks": [c.to_dict(max_failures=max_failures) for c in self.checks],
        }


def _raster_bit(card: Observation, width_micro: int, height: int, col: int, row: int) -> int:
    """Read one microcell from a pixel-major card tuple as a 2D raster."""
    if col < 0 or row < 0 or col >= width_micro or row >= height:
        return 0
    index = row * width_micro + col
    if index >= len(card):
        return 0
    return card[index]


def overlay_decode(
    card_a: Observation | Sequence[int],
    card_b: Observation | Sequence[int],
    *,
    width: int,
    microcells: int,
    offset: RegistrationOffset,
    threshold: int,
    transparency: str = "or",
) -> tuple[Observation, list[int]]:
    """Decode one superimposed card pair under an offset and threshold.

    Returns ``(decoded_pattern, black_counts_per_pixel)``.  This is the
    pure geometric/transparency core used by :func:`verify_reconstruction`
    and is also handy for hand-built unit checks.
    """
    if transparency not in _COMBINERS:
        raise ValueError(
            f"unsupported transparency rule {transparency!r}; "
            f"supported: {TRANSPARENCY_RULES}"
        )
    a = tuple(int(b) for b in card_a)
    b = tuple(int(b) for b in card_b)
    if len(a) != len(b):
        raise ValueError(f"card lengths differ: {len(a)} != {len(b)}")
    if microcells <= 0 or width <= 0:
        raise ValueError("width and microcells must be positive")
    n = len(a) // microcells
    if len(a) % microcells != 0:
        raise ValueError("card length is not a multiple of microcells")
    if n % width != 0:
        raise ValueError(f"pixel count {n} is not divisible by width {width}")
    height = n // width
    width_micro = width * microcells
    sx, sy = offset.effective_shift(microcells)
    combine = _COMBINERS[transparency]

    decoded: list[int] = []
    counts: list[int] = []
    for pixel_index in range(n):
        col0 = (pixel_index % width) * microcells
        row = pixel_index // width
        black = 0
        for j in range(microcells):
            col = col0 + j
            bit_a = _raster_bit(a, width_micro, height, col, row)
            bit_b = _raster_bit(b, width_micro, height, col - sx, row - sy)
            black += combine(bit_a, bit_b)
        counts.append(black)
        decoded.append(1 if black >= threshold else 0)
    return tuple(decoded), counts


def verify_reconstruction(
    rule: GenerationRule,
    patterns: Sequence[Observation | Sequence[int]],
    offsets: Sequence[RegistrationOffset],
    threshold: int,
    transparency: str = "or",
) -> ReconstructionReport:
    """Exhaustively verify threshold read-back for every pattern/offset.

    For each target pattern the exact joint print distribution is enumerated;
    every distinct printed card pair is decoded under every allowed offset.
    Any mismatch produces a :class:`DecodeFailure` witness.
    """
    if transparency not in _COMBINERS:
        raise ValueError(
            f"unsupported transparency rule {transparency!r}; supported: {TRANSPARENCY_RULES}"
        )
    if not offsets:
        raise ValueError("at least one registration offset is required for reconstruction check")
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 0:
        raise ValueError("threshold must be a non-negative integer")

    norm_patterns: list[Observation] = []
    for p in patterns:
        p = tuple(int(b) for b in p)
        if len(p) != rule.n_pixels or any(b not in (0, 1) for b in p):
            raise ValueError(
                f"reconstruction pattern {p!r} is not a valid length-{rule.n_pixels} binary pattern"
            )
        norm_patterns.append(p)

    checks: list[ReconstructionCheck] = []
    for pattern in norm_patterns:
        joint = build_joint_card_distribution(rule, pattern)
        for offset in offsets:
            failures: list[DecodeFailure] = []
            black_counts: list[int] = []
            white_counts: list[int] = []
            failed_outcomes = 0
            for (card_a, card_b), probability in sorted(joint.items()):
                decoded, counts = overlay_decode(
                    card_a,
                    card_b,
                    width=rule.width,
                    microcells=rule.microcells,
                    offset=offset,
                    threshold=threshold,
                    transparency=transparency,
                )
                outcome_failed = False
                for pixel_index, (expected, got, count) in enumerate(
                    zip(pattern, decoded, counts)
                ):
                    if expected == 1:
                        black_counts.append(count)
                    else:
                        white_counts.append(count)
                    if got != expected:
                        outcome_failed = True
                        failures.append(
                            DecodeFailure(
                                pattern=pattern,
                                offset=offset,
                                card_a=card_a,
                                card_b=card_b,
                                probability=probability,
                                pixel_index=pixel_index,
                                expected=expected,
                                decoded=got,
                                black_count=count,
                                threshold=threshold,
                            )
                        )
                if outcome_failed:
                    failed_outcomes += 1
            checks.append(
                ReconstructionCheck(
                    pattern=pattern,
                    offset=offset,
                    threshold=threshold,
                    transparency=transparency,
                    ok=not failures,
                    outcomes_checked=len(joint),
                    failed_outcome_count=failed_outcomes,
                    failures=failures,
                    black_pixel_counts=black_counts,
                    white_pixel_counts=white_counts,
                )
            )
    return ReconstructionReport(
        threshold=threshold, transparency=transparency, checks=checks
    )
