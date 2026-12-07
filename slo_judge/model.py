"""Input records and result objects for SLO bucket judgements."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Sequence

from .buckets import BucketRange
from .errors import InvalidInputError


class SLOVerdict(str, Enum):
    """Three mutually exclusive sampling-aware SLO conclusions."""

    GUARANTEED_MEET = "guaranteed_meet"
    GUARANTEED_BREACH = "guaranteed_breach"
    INSUFFICIENT_SAMPLING = "insufficient_sampling"

    @property
    def chinese_label(self) -> str:
        return {
            SLOVerdict.GUARANTEED_MEET: "一定达标",
            SLOVerdict.GUARANTEED_BREACH: "一定超标",
            SLOVerdict.INSUFFICIENT_SAMPLING: "采样不足",
        }[self]


@dataclass(frozen=True)
class Observation:
    """One retained delay-bucket observation for a request in a window.

    Exactly one of ``bucket`` (an exact retained bucket index) or
    ``bucket_range`` (a coarse possible bucket-index interval) must be set.
    """

    request_id: str
    bucket: int | None = None
    bucket_range: BucketRange | Sequence[int] | int | None = None
    period: str | None = None
    source: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not self.request_id:
            raise InvalidInputError("Observation request_id must be a non-empty string.")
        has_exact = self.bucket is not None
        has_range = self.bucket_range is not None
        if has_exact == has_range:
            raise InvalidInputError(
                "Observation must have exactly one of bucket or bucket_range."
            )
        if has_exact:
            if isinstance(self.bucket, bool) or not isinstance(self.bucket, int):
                raise InvalidInputError("Observation bucket must be an integer index.")
            if self.bucket < 0:
                raise InvalidInputError("Observation bucket must be >= 0.")
        if has_range:
            object.__setattr__(self, "bucket_range", BucketRange.parse(self.bucket_range))

    def constraint(self) -> BucketRange:
        """Return this observation's constraint as an inclusive bucket range."""
        if self.bucket is not None:
            return BucketRange.exact(self.bucket)
        assert self.bucket_range is not None
        return self.bucket_range  # type: ignore[return-value]


@dataclass(frozen=True)
class OmittedRequest:
    """A request not retained by sampling, with its known possible range."""

    bucket_range: BucketRange | Sequence[int] | int
    request_id: str | None = None
    period: str | None = None
    source: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "bucket_range", BucketRange.parse(self.bucket_range))
        if self.request_id is not None and (
            not isinstance(self.request_id, str) or not self.request_id
        ):
            raise InvalidInputError("OmittedRequest request_id must be non-empty or None.")

    def constraint(self) -> BucketRange:
        assert isinstance(self.bucket_range, BucketRange)
        return self.bucket_range


@dataclass
class TimeWindow:
    """One sampling time period and its true request total."""

    period: str
    total_requests: int
    sampled: list[Observation] = field(default_factory=list)
    omitted: list[OmittedRequest] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.period, str) or not self.period:
            raise InvalidInputError("TimeWindow period must be a non-empty string.")
        if isinstance(self.total_requests, bool) or not isinstance(
            self.total_requests, int
        ):
            raise InvalidInputError("total_requests must be an integer.")
        if self.total_requests < 0:
            raise InvalidInputError("total_requests must be >= 0.")
        self.sampled = list(self.sampled)
        self.omitted = list(self.omitted)
        for record in self.sampled:
            if not isinstance(record, Observation):
                raise InvalidInputError("TimeWindow.sampled must contain Observation.")
        for record in self.omitted:
            if not isinstance(record, OmittedRequest):
                raise InvalidInputError("TimeWindow.omitted must contain OmittedRequest.")

    @property
    def accounted_count(self) -> int:
        """Number of per-request records supplied for this window."""
        return len(self.sampled) + len(self.omitted)

    def to_dict(self) -> dict[str, Any]:
        return {
            "period": self.period,
            "total_requests": self.total_requests,
            "sampled": [
                {
                    "request_id": o.request_id,
                    "bucket": o.bucket,
                    "bucket_range": (
                        o.bucket_range.to_dict()
                        if isinstance(o.bucket_range, BucketRange)
                        else None
                    ),
                    "period": o.period,
                    "source": o.source,
                }
                for o in self.sampled
            ],
            "omitted": [
                {
                    "request_id": m.request_id,
                    "bucket_range": m.bucket_range.to_dict()
                    if isinstance(m.bucket_range, BucketRange)
                    else None,
                    "period": m.period,
                    "source": m.source,
                }
                for m in self.omitted
            ],
        }


@dataclass(frozen=True)
class FeasibleAssignment:
    """One complete bucket assignment that satisfies every request domain."""

    kind: str
    rank: int
    quantile: float
    quantile_bucket: int
    entries: tuple[tuple[str, int], ...]

    @property
    def buckets(self) -> dict[str, int]:
        return dict(self.entries)

    def selected_bucket(self, request_id: str) -> int:
        return self.buckets[request_id]

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "rank": self.rank,
            "quantile": self.quantile,
            "quantile_bucket": self.quantile_bucket,
            "buckets": dict(self.entries),
        }


@dataclass(frozen=True)
class QuantileBounds:
    """Earliest/latest possible quantile buckets and witness assignments."""

    request_count: int
    quantile: float
    rank: int
    earliest_bucket: int
    latest_bucket: int
    earliest_assignment: FeasibleAssignment
    latest_assignment: FeasibleAssignment

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_count": self.request_count,
            "quantile": self.quantile,
            "rank": self.rank,
            "earliest_bucket": self.earliest_bucket,
            "latest_bucket": self.latest_bucket,
            "earliest_assignment": self.earliest_assignment.to_dict(),
            "latest_assignment": self.latest_assignment.to_dict(),
        }


@dataclass(frozen=True)
class SLOAssessment:
    """Final SLO verdict with the two bound witnesses."""

    verdict: SLOVerdict
    max_allowed_bucket: int
    bounds: QuantileBounds
    reasons: tuple[str, ...]

    @property
    def earliest_meets_slo(self) -> bool:
        return self.bounds.earliest_bucket <= self.max_allowed_bucket

    @property
    def latest_meets_slo(self) -> bool:
        return self.bounds.latest_bucket <= self.max_allowed_bucket

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "verdict_label": self.verdict.chinese_label,
            "max_allowed_bucket": self.max_allowed_bucket,
            "earliest_meets_slo": self.earliest_meets_slo,
            "latest_meets_slo": self.latest_meets_slo,
            "reasons": list(self.reasons),
            "quantile_bounds": self.bounds.to_dict(),
        }
