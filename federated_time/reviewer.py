"""Validity review for federated authentication observations.

The relying party (接入方) only records whole-second time buckets while the
issuer (发证方) issues credentials with decisecond (0.1 s) precision and
tolerates a known clock skew of the relying party.

Time model
----------
* Issuer instants are integer deciseconds; the real time line is continuous.
* A relying party bucket ``n`` means its clock reading ``R`` satisfied
  ``n <= R < n + 1`` seconds.
* With known absolute clock skew ``skew`` seconds, the real instant ``T`` and
  the reading ``R`` satisfy ``|R - T| <= skew``. Combining both sources of
  uncertainty, the real instants consistent with bucket ``n`` are

      A = [10*n - skew_ds, 10*(n + 1) + skew_ds)

  (inclusive lower endpoint, exclusive upper endpoint).

Review verdicts
---------------
* ``CERTAIN_VALID``    – every real instant consistent with the observation is
                         inside the credential window of its declared segment.
* ``CERTAIN_INVALID``  – no real instant consistent with the observation is
                         inside that window.
* ``BOUNDARY_PENDING`` – some, but not all, consistent instants are valid;
                         the boundary cannot be settled from the data.

Renewal coverage is bound to declared session segments. The old credential's
window can never be extended into another segment; every observation is
evaluated solely against the window of the segment it belongs to.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .interval import Interval

DS_PER_SECOND = 10


class Verdict(str, Enum):
    """Outcome of reviewing one observation, or the whole authentication."""

    CERTAIN_VALID = "certain_valid"
    CERTAIN_INVALID = "certain_invalid"
    BOUNDARY_PENDING = "boundary_pending"


class BoundaryKind(str, Enum):
    """Which credential boundary the uncertainty touches."""

    NOT_BEFORE = "not_before"
    NOT_AFTER = "not_after"


class InvalidReason(str, Enum):
    """Why an observation is certainly outside the credential window."""

    BEFORE_NOT_BEFORE = "before_not_before"
    AFTER_NOT_AFTER = "after_not_after"
    EMPTY_WINDOW = "empty_window"


@dataclass(frozen=True)
class Segment:
    """One declared session segment covered by a credential or a renewal.

    Attributes:
        segment_id: Stable identifier of the session segment.
        not_before_ds: Issuer-level effective instant, deciseconds, inclusive.
        not_after_ds: Issuer-level expiry instant, deciseconds.
        not_after_inclusive: Whether the expiry instant itself is valid, per
            the agreement between the two parties on upper-bound inclusion.
    """

    segment_id: str
    not_before_ds: int
    not_after_ds: int
    not_after_inclusive: bool

    def window(self) -> Interval:
        """Return the issuer validity window of this segment."""
        return Interval(
            self.not_before_ds,
            self.not_after_ds,
            lo_inclusive=True,
            hi_inclusive=self.not_after_inclusive,
        )


@dataclass(frozen=True)
class Observation:
    """One relying-party observation inside a declared session segment.

    Attributes:
        segment_id: The segment this observation is bound to.
        bucket_second: Whole-second bucket recorded by the relying party.
        label: Optional human-readable name for test/debug output.
    """

    segment_id: str
    bucket_second: int
    label: str = ""


@dataclass(frozen=True)
class BoundarySource:
    """The origin of an unsettled (pending) boundary.

    Attributes:
        observation_label: Which observation the uncertainty belongs to.
        segment_id: Segment whose credential boundary is in question.
        kind: Whether the not-before or not-after boundary is involved.
        boundary_ds: The credential boundary instant in deciseconds.
        boundary_inclusive: Whether that boundary instant belongs to the window.
        allowed_lo_ds / allowed_hi_ds: Real-time interval consistent with the
            observation; inclusivity is fixed to ``[lo, hi)``.
        bucket_second: The recorded integer-second bucket.
        skew_ds: Quantised clock skew used when deriving the allowed interval.
    """

    observation_label: str
    segment_id: str
    kind: BoundaryKind
    boundary_ds: int
    boundary_inclusive: bool
    allowed_lo_ds: int
    allowed_hi_ds: int
    bucket_second: int
    skew_ds: int


@dataclass(frozen=True)
class ObservationReview:
    """Per-observation review detail."""

    observation: Observation
    verdict: Verdict
    allowed_interval: Interval
    credible_interval: Interval | None
    boundary_sources: tuple[BoundarySource, ...] = ()
    invalid_reason: InvalidReason | None = None


@dataclass(frozen=True)
class ReviewResult:
    """Aggregated result for one authentication review."""

    verdict: Verdict
    observation_reviews: tuple[ObservationReview, ...]
    credible_intervals: dict[str, tuple[Interval, ...]]
    boundary_sources: tuple[BoundarySource, ...]


def skew_to_deciseconds(skew_seconds: float) -> int:
    """Quantise a known clock skew in seconds to a whole number of ds.

    Sub-decisecond remainders are rounded half-up, so the tolerated error is
    never silently shrunk below the declared value.
    """
    if skew_seconds < 0:
        raise ValueError("clock skew must be non-negative")
    # Half-up rounding so the tolerated error is never shrunk below declared.
    scaled = skew_seconds * DS_PER_SECOND
    return int(scaled + 0.5)


def bucket_allowed_interval(bucket_second: int, skew_ds: int) -> Interval:
    """Return the real-time interval consistent with a second bucket.

    Bucket ``n`` means the relying party clock read ``R in [n, n+1)`` s and
    ``|R - T| <= skew``; therefore

        T in [10*n - skew_ds, 10*(n+1) + skew_ds)
    """
    if skew_ds < 0:
        raise ValueError("clock skew must be non-negative")
    lo = bucket_second * DS_PER_SECOND - skew_ds
    hi = (bucket_second + 1) * DS_PER_SECOND + skew_ds
    return Interval(lo, hi, lo_inclusive=True, hi_inclusive=False)


def _boundary_sources_for(
    observation: Observation,
    allowed: Interval,
    window: Interval,
    skew_ds: int,
) -> tuple[BoundarySource, ...]:
    """Identify credential boundaries cutting through the allowed interval.

    A boundary b is unsettled iff the allowed interval holds consistent real
    instants on both sides of b. At a pure touch point the boundary must be
    admissible on both sides, otherwise the intersection is empty and the
    observation is certainly invalid instead of pending.
    """
    label = observation.label or f"bucket:{observation.bucket_second}"
    sources: list[BoundarySource] = []

    # A boundary b is unsettled iff the allowed interval contains consistent
    # real instants on both sides of it. At a pure touch point the boundary
    # must be admissible on both sides, otherwise the intersection is empty
    # and the observation is certainly invalid instead.
    lower_cross = (allowed.lo < window.lo < allowed.hi) or (
        window.lo == allowed.lo
        and window.lo_inclusive
        and allowed.lo_inclusive
    ) or (
        window.lo == allowed.hi
        and window.lo_inclusive
        and allowed.hi_inclusive
    )
    if lower_cross:
        sources.append(
            BoundarySource(
                observation_label=label,
                segment_id=observation.segment_id,
                kind=BoundaryKind.NOT_BEFORE,
                boundary_ds=window.lo,
                boundary_inclusive=window.lo_inclusive,
                allowed_lo_ds=allowed.lo,
                allowed_hi_ds=allowed.hi,
                bucket_second=observation.bucket_second,
                skew_ds=skew_ds,
            )
        )

    upper_cross = (allowed.lo < window.hi < allowed.hi) or (
        window.hi == allowed.lo
        and window.hi_inclusive
        and allowed.lo_inclusive
    ) or (
        window.hi == allowed.hi
        and window.hi_inclusive
        and allowed.hi_inclusive
    )
    if upper_cross:
        sources.append(
            BoundarySource(
                observation_label=label,
                segment_id=observation.segment_id,
                kind=BoundaryKind.NOT_AFTER,
                boundary_ds=window.hi,
                boundary_inclusive=window.hi_inclusive,
                allowed_lo_ds=allowed.lo,
                allowed_hi_ds=allowed.hi,
                bucket_second=observation.bucket_second,
                skew_ds=skew_ds,
            )
        )

    return tuple(sources)


def review_authentication(
    segments: list[Segment],
    observations: list[Observation],
    skew_seconds: float,
) -> ReviewResult:
    """Review whether an authentication is certainly valid.

    Args:
        segments: Declared session segments (original credential window plus
            every renewal coverage range). Segment ids must be unique.
        observations: Relying-party integer-second bucket observations, each
            bound to exactly one declared segment.
        skew_seconds: Known absolute clock skew between the two parties.

    Returns:
        A :class:`ReviewResult` with the aggregate verdict, per-observation
        detail, the credible (admissible) intervals grouped by segment, and
        the sources of every unsettled boundary.

    Raises:
        ValueError: On unknown segment references, duplicate segment ids,
            empty observation lists, or negative skew.
    """
    if not segments:
        raise ValueError("at least one declared segment is required")
    if not observations:
        raise ValueError("at least one observation is required")

    ids = [seg.segment_id for seg in segments]
    if len(set(ids)) != len(ids):
        raise ValueError("segment ids must be unique")
    windows = {seg.segment_id: seg.window() for seg in segments}

    skew_ds = skew_to_deciseconds(skew_seconds)

    reviews: list[ObservationReview] = []
    credible_by_segment: dict[str, list[Interval]] = {}
    all_sources: list[BoundarySource] = []

    for obs in observations:
        if obs.segment_id not in windows:
            raise ValueError(
                f"observation references undeclared segment {obs.segment_id!r}"
            )

        allowed = bucket_allowed_interval(obs.bucket_second, skew_ds)
        window = windows[obs.segment_id]

        if window.is_empty:
            review = ObservationReview(
                observation=obs,
                verdict=Verdict.CERTAIN_INVALID,
                allowed_interval=allowed,
                credible_interval=None,
                invalid_reason=InvalidReason.EMPTY_WINDOW,
            )
            reviews.append(review)
            continue

        credible = allowed.intersect(window)
        sources = _boundary_sources_for(obs, allowed, window, skew_ds)

        if sources:
            # The allowed interval straddles at least one credential boundary
            # (possibly admitting nothing more than a single boundary point).
            all_sources.extend(sources)
            reviews.append(
                ObservationReview(
                    observation=obs,
                    verdict=Verdict.BOUNDARY_PENDING,
                    allowed_interval=allowed,
                    credible_interval=None if credible.is_empty else credible,
                    boundary_sources=sources,
                )
            )
            if not credible.is_empty:
                credible_by_segment.setdefault(obs.segment_id, []).append(credible)
            continue

        if credible.is_empty:
            if allowed.hi < window.lo or allowed.hi == window.lo:
                reason = InvalidReason.BEFORE_NOT_BEFORE
            else:
                reason = InvalidReason.AFTER_NOT_AFTER
            reviews.append(
                ObservationReview(
                    observation=obs,
                    verdict=Verdict.CERTAIN_INVALID,
                    allowed_interval=allowed,
                    credible_interval=None,
                    invalid_reason=reason,
                )
            )
            continue

        # No boundary is crossed and the intersection is non-empty, so the
        # whole allowed interval must lie inside the window.
        reviews.append(
            ObservationReview(
                observation=obs,
                verdict=Verdict.CERTAIN_VALID,
                allowed_interval=allowed,
                credible_interval=credible,
            )
        )
        credible_by_segment.setdefault(obs.segment_id, []).append(credible)

    verdicts = {rev.verdict for rev in reviews}
    if verdicts == {Verdict.CERTAIN_VALID}:
        overall = Verdict.CERTAIN_VALID
    elif verdicts == {Verdict.CERTAIN_INVALID}:
        overall = Verdict.CERTAIN_INVALID
    else:
        overall = Verdict.BOUNDARY_PENDING

    grouped = {
        seg_id: tuple(intervals) for seg_id, intervals in credible_by_segment.items()
    }
    return ReviewResult(
        verdict=overall,
        observation_reviews=tuple(reviews),
        credible_intervals=grouped,
        boundary_sources=tuple(all_sources),
    )
