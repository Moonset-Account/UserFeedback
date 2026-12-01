"""Distributed nucleus-sampling gateway: incremental shard pull protocol.

Public API
----------
``Shard`` / ``ShardTable``
    Local shard simulator.  A shard owns a disjoint token set and publishes its
    exact total weight, a weight-descending / token-ascending page listing, and
    the bound (max weight, min token id) of everything not returned yet.

``NucleusCoordinator.sample(version, p, r, page_limit=...)``
    Pulls pages until the shortest nucleus prefix is *proven* complete from the
    summaries already received, then maps the rational random number into the
    prefix's half-open cumulative interval.  Returns a :class:`NucleusResult`
    carrying the pull trace and the frontmost unread bound at stop time.

``sample_centralized(weights, p, r)``
    Exact centralized reference used to verify the distributed result.

Errors
------
``CannotSampleError``
    Whole-vocabulary weight is zero.
``ProtocolError`` / ``StaleVersionError`` / ``OutOfRangeError``
    Shard responses are inconsistent or unusable.
``TransientShardError``
    A retryable transport failure; the coordinator retries the same offset.

All arithmetic is exact :class:`fractions.Fraction`; floats are rejected.
"""

from .coordinator import (
    NucleusCoordinator,
    NucleusResult,
    PrefixEntry,
    UnreadBound,
    sample_centralized,
)
from .shard import OutOfRangeError, Shard, ShardTable, StaleVersionError
from .types import (
    CannotSampleError,
    InvalidRequestError,
    NucleusError,
    Page,
    PageEntry,
    ProtocolError,
    PullStep,
    TransientShardError,
    as_fraction,
    fraction_to_json,
)

__all__ = [
    "CannotSampleError",
    "InvalidRequestError",
    "NucleusCoordinator",
    "NucleusError",
    "NucleusResult",
    "OutOfRangeError",
    "Page",
    "PageEntry",
    "PrefixEntry",
    "ProtocolError",
    "PullStep",
    "Shard",
    "ShardTable",
    "StaleVersionError",
    "TransientShardError",
    "UnreadBound",
    "as_fraction",
    "fraction_to_json",
    "sample_centralized",
]
