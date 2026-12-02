"""ringcred — reproducible linkable ring-credential core and redemption ledger.

Public API (see README):

* :mod:`ringcred.group`  — prime-order group arithmetic and fixtures.
* :mod:`ringcred.core`   — keygen, signing, verification, digest helpers.
* :mod:`ringcred.ledger` — single-use epoch ledger and credential service.
"""

from .core import (
    CredentialError,
    RingSignature,
    VerifyResult,
    hash_to_group,
    keygen,
    message_digest,
    receipt_id,
    request_digest,
    ring_samples,
    sign,
    verify,
)
from .group import (
    GroupError,
    PrimeOrderGroup,
    build_alternate_group,
    build_alternate_group_2,
    build_small_group,
    build_valid_group_set,
)
from .ledger import ClaimOutcome, CredentialService, Receipt, RedemptionLedger

__all__ = [
    "ClaimOutcome",
    "CredentialError",
    "CredentialService",
    "GroupError",
    "PrimeOrderGroup",
    "Receipt",
    "RedemptionLedger",
    "RingSignature",
    "VerifyResult",
    "build_alternate_group",
    "build_alternate_group_2",
    "build_small_group",
    "build_valid_group_set",
    "hash_to_group",
    "keygen",
    "message_digest",
    "receipt_id",
    "request_digest",
    "ring_samples",
    "sign",
    "verify",
]
