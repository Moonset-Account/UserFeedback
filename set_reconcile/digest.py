"""Bucket list digest.

For each bucket the round defines a finite, ordered candidate list (the
message ids that may be acknowledged in this delivery round and that fall in
this bucket).  The list digest is the membership bit-vector over that list:
bit ``i`` is set iff the ``i``-th candidate is present in the broker's
confirmed bucket list.  This encoding is *injective* on the finite candidate
set -- every subset has a distinct digest -- which is exactly the uniqueness
guarantee the bucket-level review relies on.

A domain-separated SHA-256 tag of the canonical bit-vector bytes is also
provided for compact logging / fingerprinting; equality review uses the exact
mask, never the truncated tag.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

from .errors import ReconcileError

_DIGEST_DOMAIN = b"set-reconcile/list-digest/v1\n"


@dataclass(frozen=True)
class ListDigest:
    round_id: str
    bucket: int
    candidate_count: int
    mask: int

    def __post_init__(self) -> None:
        if not isinstance(self.round_id, str) or not self.round_id:
            raise ReconcileError("ListDigest.round_id must be a non-empty string")
        if isinstance(self.bucket, bool) or not isinstance(self.bucket, int) or self.bucket < 0:
            raise ReconcileError("ListDigest.bucket must be a non-negative int")
        if isinstance(self.candidate_count, bool) or not isinstance(self.candidate_count, int) or self.candidate_count < 0:
            raise ReconcileError("candidate_count must be a non-negative int")
        if isinstance(self.mask, bool) or not isinstance(self.mask, int) or self.mask < 0:
            raise ReconcileError("mask must be a non-negative int")
        if self.candidate_count == 0 and self.mask != 0:
            raise ReconcileError("empty candidate set cannot have a non-zero mask")
        if self.candidate_count > 0 and self.mask >= (1 << self.candidate_count):
            raise ReconcileError("mask has bits outside the candidate set")

    @property
    def byte_length(self) -> int:
        return (self.candidate_count + 7) // 8

    def bitset_bytes(self) -> bytes:
        """Canonical fixed-width little-endian membership bit-vector."""
        return self.mask.to_bytes(self.byte_length, byteorder="little")

    @classmethod
    def from_bitset(
        cls,
        round_id: str,
        bucket: int,
        candidate_count: int,
        data: bytes,
    ) -> "ListDigest":
        expected = (candidate_count + 7) // 8
        if len(data) != expected:
            raise ReconcileError(
                f"bitset length {len(data)} != expected {expected} for "
                f"{candidate_count} candidates"
            )
        return cls(round_id, bucket, candidate_count, int.from_bytes(data, "little"))

    def tag(self) -> bytes:
        """32-byte domain-separated SHA-256 tag over the canonical encoding."""
        h = hashlib.sha256()
        h.update(_DIGEST_DOMAIN)
        h.update(self.round_id.encode("utf-8"))
        h.update(struct.pack("<II", self.bucket, self.candidate_count))
        h.update(self.bitset_bytes())
        return h.digest()

    def hexdigest(self) -> str:
        return self.tag().hex()

    def matches(self, other: "ListDigest") -> bool:
        """Exact uniqueness comparison on the shared finite candidate set."""
        return (
            self.round_id == other.round_id
            and self.bucket == other.bucket
            and self.candidate_count == other.candidate_count
            and self.mask == other.mask
        )

    @classmethod
    def of_ids(
        cls,
        round_id: str,
        bucket: int,
        candidates: list[int] | tuple[int, ...],
        confirmed: set[int] | list[int] | tuple[int, ...],
    ) -> "ListDigest":
        """Build the digest of ``confirmed`` against the ordered ``candidates``."""
        ordered = list(candidates)
        index = {int(x): i for i, x in enumerate(ordered)}
        mask = 0
        for raw in confirmed:
            x = int(raw)
            if x not in index:
                raise ReconcileError(
                    f"id {x} is not in the round {round_id} bucket {bucket} "
                    f"finite candidate set"
                )
            mask |= 1 << index[x]
        return cls(round_id, bucket, len(ordered), mask)

    def to_dict(self) -> dict:
        return {
            "round_id": self.round_id,
            "bucket": self.bucket,
            "candidate_count": self.candidate_count,
            "mask": self.mask,
            "tag_hex": self.hexdigest(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ListDigest":
        return cls(
            round_id=data["round_id"],
            bucket=int(data["bucket"]),
            candidate_count=int(data["candidate_count"]),
            mask=int(data["mask"]),
        )
