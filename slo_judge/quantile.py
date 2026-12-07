"""Discrete quantile bounds and witness bucket assignments."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Iterable

from .errors import (
    EmptyPopulationError,
    InfeasibleAssignmentError,
    InvalidInputError,
)
from .model import FeasibleAssignment, QuantileBounds
from .domains import RequestDomain


def normalize_quantile(quantile: float | str) -> float:
    """Validate and normalize a quantile in ``[0, 1]``.

    Strings such as ``"0.95"`` are accepted so decimal SLO targets can be
    supplied without binary-float ambiguity in callers.
    """
    if isinstance(quantile, bool):
        raise InvalidInputError("Quantile must be a number or numeric string.")
    if isinstance(quantile, str):
        text = quantile.strip()
        try:
            value = float(text)
        except ValueError as exc:
            raise InvalidInputError(f"Invalid quantile string {quantile!r}.") from exc
    elif isinstance(quantile, (int, float)):
        value = float(quantile)
    else:
        raise InvalidInputError("Quantile must be a number or numeric string.")

    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise InvalidInputError("Quantile must be in the inclusive range [0, 1].")
    return value


def quantile_rank(
    request_count: int,
    quantile: float | str = 0.95,
    rank: int | None = None,
) -> int:
    """Return the one-based nearest-rank order statistic.

    For ``q > 0`` the rank is ``ceil(q * n)``; ``q=0`` is the minimum (rank 1)
    and ``q=1`` is the maximum (rank ``n``).  An explicit ``rank`` bypasses
    quantile conversion and must be in ``[1, n]``.
    """
    if isinstance(request_count, bool) or not isinstance(request_count, int):
        raise InvalidInputError("request_count must be an integer.")
    if request_count <= 0:
        raise EmptyPopulationError("Quantile requires at least one request.")

    if rank is not None:
        if isinstance(rank, bool) or not isinstance(rank, int):
            raise InvalidInputError("Explicit rank must be an integer.")
        if not 1 <= rank <= request_count:
            raise InvalidInputError(
                f"Rank {rank} is outside [1, {request_count}]."
            )
        return rank

    q = normalize_quantile(quantile)
    if q == 0.0:
        return 1
    if q == 1.0:
        return request_count
    return min(request_count, max(1, math.ceil(q * request_count)))


def order_statistic(values: Iterable[int], rank: int) -> int:
    """Return the one-based ``rank``-th smallest value."""
    ordered = sorted(values)
    if rank < 1 or rank > len(ordered):
        raise InvalidInputError(f"Rank {rank} is outside [1, {len(ordered)}].")
    return ordered[rank - 1]


def _validate_unique_domains(domains: Sequence[RequestDomain]) -> None:
    ids = [domain.request_id for domain in domains]
    if len(set(ids)) != len(ids):
        duplicates = sorted({rid for rid in ids if ids.count(rid) > 1})
        raise InvalidInputError(
            "Request domains must be deduplicated before quantile calculation; "
            f"duplicate IDs: {duplicates}."
        )


def construct_endpoint_assignment(
    domains: Sequence[RequestDomain],
    *,
    kind: str,
    rank: int,
    quantile: float,
) -> FeasibleAssignment:
    """Construct the all-lower or all-upper feasible assignment.

    The all-lower assignment realizes the earliest possible rank statistic;
    the all-upper assignment realizes the latest possible rank statistic.
    """
    if kind == "earliest":
        selected = tuple((d.request_id, d.low_bucket) for d in domains)
    elif kind == "latest":
        selected = tuple((d.request_id, d.high_bucket) for d in domains)
    else:
        raise InvalidInputError(f"Unknown assignment kind {kind!r}.")

    bucket_map = dict(selected)
    for domain in domains:
        bucket = bucket_map[domain.request_id]
        if not domain.allows(bucket):
            raise InfeasibleAssignmentError(
                f"Constructed {kind} assignment violates domain {domain.request_id}."
            )

    quantile_bucket = order_statistic(bucket_map.values(), rank)
    return FeasibleAssignment(
        kind=kind,
        rank=rank,
        quantile=quantile,
        quantile_bucket=quantile_bucket,
        entries=selected,
    )


def compute_quantile_bounds(
    domains: Sequence[RequestDomain],
    quantile: float | str = 0.95,
    *,
    rank: int | None = None,
) -> QuantileBounds:
    """Compute earliest/latest possible quantile buckets and witnesses.

    For rank ``k``:

    * earliest possible k-th smallest bucket is the k-th smallest
      ``low_bucket``; assigning every request its lower bound realizes it;
    * latest possible k-th smallest bucket is the k-th smallest
      ``high_bucket``; assigning every request its upper bound realizes it.

    This endpoint argument is valid because every merged domain is a
    contiguous inclusive bucket interval.
    """
    domains = tuple(domains)
    if not domains:
        raise EmptyPopulationError(
            "Cannot compute a quantile for zero deduplicated requests."
        )
    _validate_unique_domains(domains)

    q = normalize_quantile(quantile)
    k = quantile_rank(len(domains), q, rank=rank)

    lower_endpoints = sorted(domain.low_bucket for domain in domains)
    upper_endpoints = sorted(domain.high_bucket for domain in domains)
    earliest = lower_endpoints[k - 1]
    latest = upper_endpoints[k - 1]

    earliest_assignment = construct_endpoint_assignment(
        domains, kind="earliest", rank=k, quantile=q
    )
    latest_assignment = construct_endpoint_assignment(
        domains, kind="latest", rank=k, quantile=q
    )

    if earliest_assignment.quantile_bucket != earliest:
        raise InfeasibleAssignmentError(
            "Earliest witness did not reproduce the computed lower bound."
        )
    if latest_assignment.quantile_bucket != latest:
        raise InfeasibleAssignmentError(
            "Latest witness did not reproduce the computed upper bound."
        )
    if earliest > latest:
        raise InfeasibleAssignmentError(
            f"Computed bucket bounds are reversed: earliest={earliest}, "
            f"latest={latest}."
        )

    return QuantileBounds(
        request_count=len(domains),
        quantile=q,
        rank=k,
        earliest_bucket=earliest,
        latest_bucket=latest,
        earliest_assignment=earliest_assignment,
        latest_assignment=latest_assignment,
    )


def quantile_bucket_bounds(
    domains: Sequence[RequestDomain],
    quantile: float | str = 0.95,
    *,
    rank: int | None = None,
) -> tuple[int, int]:
    """Return just ``(earliest_bucket, latest_bucket)``."""
    result = compute_quantile_bounds(domains, quantile, rank=rank)
    return result.earliest_bucket, result.latest_bucket
