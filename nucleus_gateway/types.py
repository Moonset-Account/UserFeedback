"""Exact rational data types shared by the shard simulator and coordinator.

Every weight is a :class:`fractions.Fraction`, so no binary floating point
rounding can move the nucleus boundary or change the random-number mapping.
Floats are rejected at the boundary on purpose.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any


class NucleusError(Exception):
    """Base class for errors raised by this package."""


class InvalidRequestError(NucleusError, ValueError):
    """The caller supplied an invalid probability, random value, or weight."""


class ProtocolError(NucleusError):
    """Shard responses are inconsistent, mixed-version, or insufficient."""


class CannotSampleError(NucleusError):
    """The whole vocabulary has zero total weight; no token can be sampled."""

    def __init__(self, version: int) -> None:
        self.version = version
        super().__init__(f"total weight is zero in vocabulary version {version}")


class TransientShardError(NucleusError):
    """A retryable transport failure (timeout, connection reset, ...)."""

    def __init__(self, shard_id: str, message: str = "") -> None:
        self.shard_id = shard_id
        self.message = message
        detail = f"{shard_id}: {message}" if message else shard_id
        super().__init__(f"transient failure from {detail}")


def as_fraction(value: Any, *, field: str = "value") -> Fraction:
    """Convert an exact rational input to ``Fraction``.

    Floats are rejected on purpose: they are binary approximations and would
    break the promise of exact agreement with a centralized implementation.
    Strings such as ``"3/10"`` or ``"7"`` are accepted for JSON friendliness.
    """

    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise TypeError(f"{field} must be an int, str or Fraction, not bool")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError) as exc:
            raise InvalidRequestError(f"{field}={value!r} is not a rational") from exc
    if isinstance(value, float):
        raise TypeError(
            f"{field} must be exact: pass an int, a 'n/d' string or a Fraction, not a float"
        )
    raise TypeError(f"{field} must be an int, str or Fraction, got {type(value).__name__}")


def fraction_to_json(value: Fraction) -> str:
    """Serialise a rational in the canonical ``"numerator/denominator"`` form."""

    return f"{value.numerator}/{value.denominator}"


@dataclass(frozen=True)
class PageEntry:
    """One vocabulary entry as published by a shard page."""

    token_id: int
    weight: Fraction

    def __post_init__(self) -> None:
        if not isinstance(self.token_id, int) or isinstance(self.token_id, bool):
            raise TypeError("token_id must be an int")
        if self.token_id < 0:
            raise InvalidRequestError("token_id must be non-negative")
        if not isinstance(self.weight, Fraction):
            raise TypeError("weight must be a Fraction")
        if self.weight < 0:
            raise InvalidRequestError("weight must be non-negative")

    @property
    def sort_key(self) -> tuple[Fraction, int]:
        """Ascending key implementing the global order (weight DESC, token ASC).

        Negating the weight lets a plain ascending sort reproduce the nucleus
        order, so the smallest key is always the next token to consume.
        """

        return (-self.weight, self.token_id)

    def to_json(self) -> dict[str, Any]:
        return {"token_id": self.token_id, "weight": fraction_to_json(self.weight)}


@dataclass(frozen=True)
class Page:
    """A contiguous slice of a shard's local descending page listing."""

    shard_id: str
    version: int
    offset: int
    entries: tuple[PageEntry, ...]
    total_entries: int
    shard_weight: Fraction
    returned_weight: Fraction
    bound_weight: Fraction
    bound_token: int | None
    has_more: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "shard_id": self.shard_id,
            "version": self.version,
            "offset": self.offset,
            "total_entries": self.total_entries,
            "shard_weight": fraction_to_json(self.shard_weight),
            "returned_weight": fraction_to_json(self.returned_weight),
            "bound_weight": fraction_to_json(self.bound_weight),
            "bound_token": self.bound_token,
            "has_more": self.has_more,
            "entries": [entry.to_json() for entry in self.entries],
        }

    @property
    def next_offset(self) -> int:
        return self.offset + len(self.entries)

    @property
    def bound_key(self) -> tuple[Fraction, int] | None:
        """Order key of this shard's next unreturned entry.

        Any unreturned entry from the shard sorts at or after this key.  When
        ``None`` the shard has nothing left to return.
        """

        if self.bound_token is None:
            return None
        return (-self.bound_weight, self.bound_token)


@dataclass(frozen=True)
class PullStep:
    """One observable action in the pull trace."""

    step: int
    shard_id: str
    offset: int
    kind: str  # "page" | "retry" | "reset" | "stop"
    page_entries: int | None = None
    next_offset: int | None = None
    version: int | None = None
    error: str | None = None
    stop_proven_after: bool | None = None
    detail: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "shard_id": self.shard_id,
            "offset": self.offset,
            "kind": self.kind,
            "page_entries": self.page_entries,
            "next_offset": self.next_offset,
            "version": self.version,
            "error": self.error,
            "stop_proven_after": self.stop_proven_after,
            "detail": self.detail,
        }

    def render(self) -> str:
        bits = [f"#{self.step}", self.kind, self.shard_id, f"offset={self.offset}"]
        if self.page_entries is not None:
            bits.append(f"entries={self.page_entries}")
        if self.next_offset is not None:
            bits.append(f"next={self.next_offset}")
        if self.version is not None:
            bits.append(f"v{self.version}")
        if self.error:
            bits.append(f"error={self.error}")
        if self.detail:
            bits.append(self.detail)
        if self.stop_proven_after:
            bits.append("prefix-proven")
        return " ".join(bits)
