"""Signed change receipts: canonical encoding, synthetic signature, shape rules.

The signature is HMAC-SHA256 over a canonical JSON encoding of the six
receipt fields.  It is a deterministic synthetic stand-in for the registration
authority's signature, sufficient for the offline verification exercise and for
tamper / replay tests.  Nothing here touches the network or any real key
material.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .errors import ReceiptFormatError, SignatureError
from .mathcore import DEFAULT_MODULUS, is_prime

#: Synthetic RA verification / signing key (test-only material, not a credential).
DEFAULT_RA_KEY = b"offline-accumulator/synthetic-registration-authority-key/v1"

CANONICAL_FIELDS: tuple[str, ...] = (
    "prev_version",
    "version",
    "deleted",
    "added",
    "intermediate",
    "final",
)


def canonical_bytes(receipt: "Receipt | Mapping[str, Any]") -> bytes:
    """Return the deterministic canonical byte string covered by the signature."""
    if isinstance(receipt, Receipt):
        payload = {name: getattr(receipt, name) for name in CANONICAL_FIELDS}
    else:
        payload = {name: receipt[name] for name in CANONICAL_FIELDS}
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def receipt_identifier(receipt: "Receipt | Mapping[str, Any]") -> str:
    """Stable content id: SHA-256 of the canonical unsigned receipt payload."""
    return hashlib.sha256(canonical_bytes(receipt)).hexdigest()


def sign_canonical(payload: bytes, signing_key: bytes) -> str:
    """Produce the synthetic HMAC-SHA256 signature as a hex string."""
    return hmac.new(signing_key, payload, hashlib.sha256).hexdigest()


def verify_signature_bytes(payload: bytes, signature: str, verify_key: bytes) -> bool:
    expected = sign_canonical(payload, verify_key)
    return hmac.compare_digest(expected, signature or "")


@dataclass(frozen=True, slots=True)
class Receipt:
    """One signed directory transition ``prev_version -> version``.

    ``deleted`` / ``added`` are tuples of distinct prime representatives.
    ``intermediate`` is the accumulator right after applying the deletions;
    ``final`` is the accumulator after also applying the additions.
    """

    prev_version: int
    version: int
    deleted: tuple[int, ...]
    added: tuple[int, ...]
    intermediate: int
    final: int
    signature: str = ""

    @property
    def id(self) -> str:
        return receipt_identifier(self)

    def canonical(self) -> bytes:
        return canonical_bytes(self)

    def verify_signature(self, verify_key: bytes = DEFAULT_RA_KEY) -> bool:
        return verify_signature_bytes(self.canonical(), self.signature, verify_key)

    def require_valid_signature(self, verify_key: bytes = DEFAULT_RA_KEY) -> None:
        if not self.verify_signature(verify_key):
            raise SignatureError(
                f"receipt {self.id[:12]}... has an invalid synthetic RA signature"
            )


def _as_int_tuple(values: Sequence[int] | None, field_name: str) -> tuple[int, ...]:
    if values is None:
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ReceiptFormatError(f"{field_name} must be a sequence of ints")
    result: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ReceiptFormatError(
                f"{field_name} contains non-integer representative {value!r}"
            )
        result.append(value)
    return tuple(result)


def validate_receipt_shape(receipt: Receipt, modulus: int = DEFAULT_MODULUS) -> None:
    """Validate version convention, representative primality/uniqueness and ranges.

    The synthetic directory uses consecutive integer versions starting at 0:
    every receipt satisfies ``version == prev_version + 1``.
    """
    if not isinstance(receipt, Receipt):
        raise ReceiptFormatError("expected a Receipt instance")

    for field_name in ("prev_version", "version"):
        value = getattr(receipt, field_name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ReceiptFormatError(f"{field_name} must be an int, got {value!r}")
    if receipt.prev_version < 0:
        raise ReceiptFormatError("prev_version must be non-negative")
    if receipt.version != receipt.prev_version + 1:
        raise ReceiptFormatError(
            "receipt versions must be consecutive: "
            f"prev_version={receipt.prev_version}, version={receipt.version}"
        )

    deleted = _as_int_tuple(receipt.deleted, "deleted")
    added = _as_int_tuple(receipt.added, "added")

    for label, reps in (("deleted", deleted), ("added", added)):
        seen: set[int] = set()
        for rep in reps:
            if not is_prime(rep):
                raise ReceiptFormatError(
                    f"{label} representative {rep} is not a prime"
                )
            if rep in seen:
                raise ReceiptFormatError(
                    f"{label} contains duplicate representative {rep}"
                )
            seen.add(rep)

    overlap = set(deleted) & set(added)
    if overlap:
        raise ReceiptFormatError(
            f"representatives {sorted(overlap)} appear in both deleted and added"
        )

    for field_name, value in (
        ("intermediate", receipt.intermediate),
        ("final", receipt.final),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ReceiptFormatError(f"{field_name} must be an int residue")
        if not 0 <= value < modulus:
            raise ReceiptFormatError(
                f"{field_name}={value} is not a canonical residue in [0, {modulus})"
            )

    if not isinstance(receipt.signature, str) or not receipt.signature:
        raise ReceiptFormatError("receipt is missing its signature")


def build_receipt(
    prev_version: int,
    version: int,
    deleted: Sequence[int],
    added: Sequence[int],
    intermediate: int,
    final: int,
    signing_key: bytes = DEFAULT_RA_KEY,
    *,
    sort_representatives: bool = True,
) -> Receipt:
    """Construct and sign a receipt from already-computed accumulator values."""
    deleted_tuple = _as_int_tuple(deleted, "deleted")
    added_tuple = _as_int_tuple(added, "added")
    if sort_representatives:
        deleted_tuple = tuple(sorted(deleted_tuple))
        added_tuple = tuple(sorted(added_tuple))
    receipt = Receipt(
        prev_version=int(prev_version),
        version=int(version),
        deleted=deleted_tuple,
        added=added_tuple,
        intermediate=int(intermediate),
        final=int(final),
    )
    signature = sign_canonical(receipt.canonical(), signing_key)
    return Receipt(
        prev_version=receipt.prev_version,
        version=receipt.version,
        deleted=receipt.deleted,
        added=receipt.added,
        intermediate=receipt.intermediate,
        final=receipt.final,
        signature=signature,
    )
