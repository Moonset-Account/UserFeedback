"""Ordered delay-bucket intervals.

Bucket indices are zero-based and ordered from fastest to slowest.  A
``BucketRange(low, high)`` is an inclusive interval of bucket indices.  The
word "range" in the problem can therefore denote either one retained bucket
(``BucketRange.exact(index)``) or a coarse possible bucket-index interval.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from .errors import InvalidInputError


@dataclass(frozen=True, order=True)
class BucketRange:
    """Inclusive range of ordered bucket indices."""

    low: int
    high: int

    def __post_init__(self) -> None:
        if isinstance(self.low, bool) or isinstance(self.high, bool):
            raise InvalidInputError("Bucket endpoints must be integers, not booleans.")
        if not isinstance(self.low, int) or not isinstance(self.high, int):
            raise InvalidInputError("Bucket endpoints must be integers.")
        if self.low < 0:
            raise InvalidInputError(f"Bucket low endpoint must be >= 0, got {self.low}.")
        if self.high < self.low:
            raise InvalidInputError(
                f"Bucket range low={self.low} is greater than high={self.high}."
            )

    @classmethod
    def exact(cls, bucket: int) -> "BucketRange":
        """Create a singleton bucket constraint."""
        return cls(bucket, bucket)

    @classmethod
    def parse(cls, value: "BucketRange | Sequence[int] | int") -> "BucketRange":
        """Parse a bucket range, singleton integer, or ``[low, high]`` pair."""
        if isinstance(value, BucketRange):
            return value
        if isinstance(value, bool):
            raise InvalidInputError("A boolean is not a valid bucket range.")
        if isinstance(value, int):
            return cls.exact(value)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            if len(value) != 2:
                raise InvalidInputError(
                    "A bucket-index range must contain exactly [low, high]."
                )
            return cls(int(value[0]), int(value[1]))
        raise InvalidInputError(f"Cannot parse bucket range from {value!r}.")

    def intersect(self, other: "BucketRange | Sequence[int] | int") -> "BucketRange | None":
        """Return the intersection, or ``None`` if the ranges are disjoint."""
        right = BucketRange.parse(other)
        low = max(self.low, right.low)
        high = min(self.high, right.high)
        if low > high:
            return None
        return BucketRange(low, high)

    def contains(self, bucket: int) -> bool:
        """Return whether ``bucket`` is one of the allowed bucket indices."""
        return self.low <= bucket <= self.high

    def indices(self) -> tuple[int, ...]:
        """Return all inclusive bucket indices in this range."""
        return tuple(range(self.low, self.high + 1))

    def to_dict(self) -> dict[str, int]:
        return {"low": self.low, "high": self.high}

    def __str__(self) -> str:
        if self.low == self.high:
            return f"b{self.low}"
        return f"b{self.low}..b{self.high}"


@dataclass(frozen=True)
class DelayBucket:
    """Metadata for one ordered latency bucket."""

    index: int
    label: str
    lower_latency: float | None = None
    upper_latency: float | None = None
    upper_inclusive: bool = False


class BucketGrid:
    """Optional human-readable bucket grid built from latency edges.

    The judgement engine itself works with integer bucket indices.  This grid is
    provided for converting synthetic latency boundaries to indices and for
    reports.  By default bucket ``i`` covers ``[edges[i], edges[i + 1])``; the
    final bucket has no upper edge.
    """

    def __init__(
        self,
        edges: Sequence[float | None],
        labels: Sequence[str] | None = None,
        *,
        final_upper_inclusive: bool = False,
    ) -> None:
        if len(edges) < 2:
            raise InvalidInputError("A bucket grid needs at least two edges.")
        if any(
            left is not None and right is not None and left > right
            for left, right in zip(edges, edges[1:])
        ):
            raise InvalidInputError("Bucket edges must be non-decreasing.")
        if labels is not None and len(labels) != len(edges) - 1:
            raise InvalidInputError("One label is required for every bucket.")

        self.edges: tuple[float | None, ...] = tuple(edges)
        self.buckets: tuple[DelayBucket, ...] = tuple(
            DelayBucket(
                index=i,
                label=labels[i] if labels is not None else f"bucket-{i}",
                lower_latency=self.edges[i],
                upper_latency=self.edges[i + 1],
                upper_inclusive=final_upper_inclusive
                and i == len(self.edges) - 2,
            )
            for i in range(len(self.edges) - 1)
        )

    @property
    def bucket_count(self) -> int:
        return len(self.buckets)

    def index_for_latency(self, latency: float) -> int:
        """Map a latency value to its zero-based bucket index."""
        if not isinstance(latency, (int, float)) or isinstance(latency, bool):
            raise InvalidInputError("Latency must be numeric.")
        value = float(latency)
        if value != value or value in (float("inf"), float("-inf")):
            raise InvalidInputError("Latency must be finite.")
        for bucket in self.buckets:
            lower_ok = bucket.lower_latency is None or value >= bucket.lower_latency
            if bucket.upper_latency is None:
                upper_ok = True
            elif bucket.upper_inclusive:
                upper_ok = value <= bucket.upper_latency
            else:
                upper_ok = value < bucket.upper_latency
            if lower_ok and upper_ok:
                return bucket.index
        raise InvalidInputError(f"Latency {latency!r} is outside the bucket grid.")

    def range_for_latencies(
        self, low_latency: float, high_latency: float
    ) -> BucketRange:
        """Convert a latency interval to the inclusive span of bucket indices."""
        if low_latency > high_latency:
            raise InvalidInputError("low_latency must not exceed high_latency.")
        low_index = self.index_for_latency(low_latency)
        high_index = self.index_for_latency(high_latency)
        return BucketRange(min(low_index, high_index), max(low_index, high_index))

    def validate_index(self, bucket: int) -> None:
        if not isinstance(bucket, int) or isinstance(bucket, bool):
            raise InvalidInputError("Bucket index must be an integer.")
        if not 0 <= bucket < self.bucket_count:
            raise InvalidInputError(
                f"Bucket index {bucket} is outside [0, {self.bucket_count - 1}]."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "edges": list(self.edges),
            "buckets": [
                {
                    "index": b.index,
                    "label": b.label,
                    "lower_latency": b.lower_latency,
                    "upper_latency": b.upper_latency,
                    "upper_inclusive": b.upper_inclusive,
                }
                for b in self.buckets
            ],
        }
