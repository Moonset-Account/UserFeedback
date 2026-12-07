"""Deduplication and intersection of retransmission constraints."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Sequence

from .buckets import BucketRange
from .errors import (
    CountMismatchError,
    InconsistentConstraintsError,
    InvalidInputError,
)
from .model import Observation, OmittedRequest, TimeWindow


@dataclass(frozen=True)
class RequestDomain:
    """The feasible inclusive bucket interval for one deduplicated request."""

    request_id: str
    low_bucket: int
    high_bucket: int
    constraints: tuple[BucketRange, ...] = field(default_factory=tuple)
    sources: tuple[str | None, ...] = field(default_factory=tuple)

    @classmethod
    def merge(
        cls,
        request_id: str,
        constraints: Sequence[BucketRange | Sequence[int] | int],
        sources: Sequence[str | None] | None = None,
    ) -> "RequestDomain":
        """Intersect all observations belonging to one request ID."""
        if not constraints:
            raise InvalidInputError(f"Request {request_id!r} has no constraints.")

        parsed = [BucketRange.parse(constraint) for constraint in constraints]
        if sources is None:
            source_tuple: tuple[str | None, ...] = (None,) * len(parsed)
        else:
            source_tuple = tuple(sources)
            if len(source_tuple) != len(parsed):
                raise InvalidInputError(
                    "The number of constraint sources must match constraints."
                )

        merged = parsed[0]
        for constraint in parsed[1:]:
            intersection = merged.intersect(constraint)
            if intersection is None:
                raise InconsistentConstraintsError(request_id, tuple(parsed))
            merged = intersection

        return cls(
            request_id=request_id,
            low_bucket=merged.low,
            high_bucket=merged.high,
            constraints=tuple(parsed),
            sources=source_tuple,
        )

    def allows(self, bucket: int) -> bool:
        return self.low_bucket <= bucket <= self.high_bucket

    def to_dict(self) -> dict[str, object]:
        return {
            "request_id": self.request_id,
            "low_bucket": self.low_bucket,
            "high_bucket": self.high_bucket,
            "constraints": [c.to_dict() for c in self.constraints],
            "sources": list(self.sources),
        }


def _validate_bucket_count(bucket_count: int | None) -> None:
    if bucket_count is None:
        return
    if isinstance(bucket_count, bool) or not isinstance(bucket_count, int):
        raise InvalidInputError("bucket_count must be a positive integer or None.")
    if bucket_count <= 0:
        raise InvalidInputError("bucket_count must be positive.")


def _check_range_within_grid(
    bucket_range: BucketRange, bucket_count: int | None
) -> None:
    if bucket_count is not None and bucket_range.high >= bucket_count:
        raise InvalidInputError(
            f"Constraint {bucket_range} uses bucket outside 0.."
            f"{bucket_count - 1}."
        )


def build_request_domains(
    windows: Iterable[TimeWindow],
    *,
    bucket_count: int | None = None,
    count_policy: str = "error",
) -> list[RequestDomain]:
    """Build one domain per deduplicated request ID from all windows.

    Parameters
    ----------
    windows:
        Time windows containing retained observations and omitted-request
        ranges.
    bucket_count:
        Optional total number of ordered buckets.  When supplied, every
        constraint and automatically generated universal filler is validated.
    count_policy:
        - ``"error"`` (default): ``len(sampled) + len(omitted)`` must equal
          ``window.total_requests``.
        - ``"ignore"``: use only the supplied per-request records and do not
          check totals.
        - ``"fill_universal"``: if records are fewer than the true total, add
          anonymous requests with the full ``[0, bucket_count - 1]`` domain.
          This requires ``bucket_count``.  More records than the total is
          always an error.

    Records carrying the same non-empty ``request_id`` are merged across
    windows and their bucket constraints are intersected.  Omitted records
    without an ID become distinct anonymous requests.
    """
    _validate_bucket_count(bucket_count)
    if count_policy not in {"error", "ignore", "fill_universal"}:
        raise InvalidInputError(
            f"Unknown count_policy {count_policy!r}; expected error, ignore, "
            "or fill_universal."
        )
    if count_policy == "fill_universal" and bucket_count is None:
        raise InvalidInputError(
            "count_policy='fill_universal' requires bucket_count so that "
            "unaccounted requests can receive the universal bucket range."
        )

    constraints_by_id: dict[str, list[BucketRange]] = {}
    sources_by_id: dict[str, list[str | None]] = {}

    def add_constraint(
        request_id: str, constraint: BucketRange, source: str | None
    ) -> None:
        _check_range_within_grid(constraint, bucket_count)
        constraints_by_id.setdefault(request_id, []).append(constraint)
        sources_by_id.setdefault(request_id, []).append(source)

    for window_index, window in enumerate(windows):
        if not isinstance(window, TimeWindow):
            raise InvalidInputError("build_request_domains expects TimeWindow objects.")

        accounted = window.accounted_count
        total = window.total_requests
        if accounted > total:
            raise CountMismatchError(window.period, accounted, total)
        if count_policy == "error" and accounted != total:
            raise CountMismatchError(window.period, accounted, total)

        for observation in window.sampled:
            constraint = observation.constraint()
            source = observation.source or observation.period or window.period
            add_constraint(observation.request_id, constraint, source)

        for omitted_index, omitted in enumerate(window.omitted):
            constraint = omitted.constraint()
            source = omitted.source or omitted.period or window.period
            if omitted.request_id is not None:
                request_id = omitted.request_id
            else:
                request_id = (
                    f"__anonymous__:window#{window_index}:{window.period}:"
                    f"omitted#{omitted_index}"
                )
            add_constraint(request_id, constraint, source)

        if count_policy == "fill_universal" and accounted < total:
            assert bucket_count is not None
            universal = BucketRange(0, bucket_count - 1)
            for filler_index in range(total - accounted):
                request_id = (
                    f"__unaccounted__:window#{window_index}:{window.period}:"
                    f"filler#{filler_index}"
                )
                add_constraint(request_id, universal, f"{window.period}:total-count")

    return [
        RequestDomain.merge(
            request_id,
            constraints_by_id[request_id],
            sources_by_id[request_id],
        )
        for request_id in sorted(constraints_by_id)
    ]


def merge_domains_by_id(domains: Iterable[RequestDomain]) -> list[RequestDomain]:
    """Merge domains that share a request ID by intersecting their intervals."""
    grouped: dict[str, list[RequestDomain]] = {}
    for domain in domains:
        grouped.setdefault(domain.request_id, []).append(domain)

    merged_domains: list[RequestDomain] = []
    for request_id, same_id in grouped.items():
        if len(same_id) == 1:
            merged_domains.append(same_id[0])
            continue
        constraints: list[BucketRange] = []
        sources: list[str | None] = []
        for domain in same_id:
            constraints.extend(domain.constraints or [
                BucketRange(domain.low_bucket, domain.high_bucket)
            ])
            sources.extend(domain.sources or [None] * len(domain.constraints or [1]))
        merged_domains.append(RequestDomain.merge(request_id, constraints, sources))
    return sorted(merged_domains, key=lambda d: d.request_id)
