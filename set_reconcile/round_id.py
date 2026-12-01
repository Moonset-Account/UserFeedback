"""Round identifiers.

A round id is a stable wire string of the form ``R<8-digit sequence>-<32 hex
nonce>``.  The sequence is monotonic within a deployment (so "old round" is
observable by ordering) while the random nonce prevents collisions between
independently started rounds and makes a response unambiguously correlate to
one checkpoint.
"""

from __future__ import annotations

import re
import time
import uuid

from .errors import RoundIdError

_ROUND_RE = re.compile(r"^R(\d{8})-([0-9a-f]{32})$")
_NONCE_RE = re.compile(r"^[0-9a-f]{32}$")


class RoundId:
    """Immutable round identifier with parseable sequence and nonce."""

    __slots__ = ("value", "sequence", "nonce", "created_at")

    def __init__(self, value: str, *, created_at: float | None = None):
        if not isinstance(value, str):
            raise RoundIdError(f"round id must be a string, got {type(value)!r}")
        match = _ROUND_RE.fullmatch(value)
        if match is None:
            raise RoundIdError(
                f"round id {value!r} does not match R<8-digit-sequence>-<32-hex-nonce>"
            )
        self.value = value
        self.sequence = int(match.group(1))
        self.nonce = match.group(2)
        self.created_at = time.time() if created_at is None else float(created_at)

    @classmethod
    def create(
        cls,
        sequence: int,
        *,
        nonce: str | None = None,
        created_at: float | None = None,
    ) -> "RoundId":
        seq = int(sequence)
        if not 0 <= seq <= 0xFFFFFFFF:
            raise RoundIdError(f"round sequence {sequence!r} out of range")
        if nonce is None:
            nonce = uuid.uuid4().hex
        nonce = nonce.lower()
        if not _NONCE_RE.fullmatch(nonce):
            raise RoundIdError("nonce must be 32 lowercase hex characters")
        return cls(f"R{seq:08d}-{nonce}", created_at=created_at)

    @staticmethod
    def is_valid(value: str) -> bool:
        return bool(_ROUND_RE.fullmatch(value)) if isinstance(value, str) else False

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"RoundId({self.value!r})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, RoundId):
            return self.value == other.value
        if isinstance(other, str):
            return self.value == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.value)

    def __lt__(self, other: "RoundId") -> bool:
        if not isinstance(other, RoundId):
            return NotImplemented
        return (self.sequence, self.nonce) < (other.sequence, other.nonce)
