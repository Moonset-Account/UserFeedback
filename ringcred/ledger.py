"""Redemption ledger: one anonymous claim per member per epoch.

State rules implemented here:

* A claim is accepted only after :func:`ringcred.core.verify` closes the ring
  loop and every element and scalar passes validation.
* An epoch image can be redeemed exactly once per ``(scope, epoch)``.  Two
  concurrent requests holding the same image therefore produce exactly one
  new claim.
* Re-submitting the byte-identical request returns the *original* receipt
  instead of creating a second one; a *different* request for an image that
  was already redeemed is rejected.
* The outward receipt is a single opaque business identifier.  It contains no
  member position and no identifier that would be reusable in another epoch.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .core import (
    CredentialError,
    RingSignature,
    VerifyResult,
    _normalize_ring,
    normalize_epoch,
    normalize_scope,
    receipt_id,
    request_digest,
    verify,
)
from .group import GroupError, PrimeOrderGroup


@dataclass(frozen=True)
class Receipt:
    """The only thing a caller receives: this claim's opaque business id."""

    receipt_id: str


@dataclass(frozen=True)
class ClaimOutcome:
    """Result of a redemption attempt.

    ``status`` is ``"issued"`` for a new claim and ``"replayed"`` when the
    identical request was resubmitted and the stored receipt was returned.
    On rejection ``status`` is ``"rejected"``, ``receipt`` is ``None`` and
    ``reason`` explains why.
    """

    accepted: bool
    status: str
    reason: str = ""
    receipt: Optional[Receipt] = None


class RedemptionLedger:
    """Epoch-scoped single-use registry of credential images.

    Not persistence-backed: this is an in-memory reference implementation whose
    atomicity comes from a single lock per ledger.  The check-and-insert of
    the image happens under that lock, which is what makes two parallel
    requests holding the same image yield exactly one new claim.
    """

    def __init__(self, group: PrimeOrderGroup, scope, epoch,
                 ring: Sequence[int]) -> None:
        self.group = group
        self.scope = normalize_scope(scope)
        self.epoch = normalize_epoch(epoch)
        self._ring: Tuple[int, ...] = _normalize_ring(group, ring)
        self._lock = threading.Lock()
        self._key: Tuple[bytes, bytes] = (self.scope.token, self.epoch.token)
        # {image: receipt_id} for this (scope, epoch)
        self._images: Dict[int, str] = {}
        # request digest -> (receipt_id, image); scoped to this epoch
        self._requests: Dict[bytes, Tuple[str, int]] = {}
        self._audit: List[Dict[str, object]] = []

    # -- read-only views (for tests and operators) -------------------------
    def is_image_used(self, image: int) -> bool:
        """True iff ``image`` was already redeemed for this ledger's epoch."""
        with self._lock:
            return image in self._images

    def used_image_count(self) -> int:
        with self._lock:
            return len(self._images)

    def audit_events(self) -> List[Dict[str, object]]:
        """Append-only event log; contains no secrets and no member positions."""
        with self._lock:
            return [dict(event) for event in self._audit]

    # -- claim -------------------------------------------------------------
    def redeem(self, message: bytes, signature: RingSignature) -> ClaimOutcome:
        """Verify, then atomically claim the signature's epoch image."""
        if not isinstance(signature, RingSignature):
            return self._reject("signature: unexpected object")
        try:
            result: VerifyResult = verify(
                self.group, self._ring, self.scope, self.epoch, message, signature
            )
        except (CredentialError, GroupError) as exc:  # defensive: verify does not raise
            return self._reject("verification: %s" % exc)
        if not result.ok:
            return self._reject("verification: %s" % result.reason)

        try:
            digest = request_digest(
                self.group, self._ring, self.scope, self.epoch, message, signature
            )
        except (CredentialError, GroupError) as exc:
            return self._reject("request: %s" % exc)

        image = signature.image
        try:
            new_receipt = Receipt(receipt_id(self.group, self.scope, self.epoch, image))
        except (CredentialError, GroupError) as exc:
            return self._reject("receipt: %s" % exc)

        with self._lock:
            # 1. Exact replay: return the original receipt; no new claim.
            seen = self._requests.get(digest)
            if seen is not None and seen[1] == image:
                stored = Receipt(seen[0])
                self._record("replayed", "identical request", stored.receipt_id)
                return ClaimOutcome(True, "replayed", "", stored)

            # 2. Same epoch image already claimed by some other request.
            if image in self._images:
                self._record("rejected", "image already redeemed in this epoch")
                return ClaimOutcome(
                    False, "rejected", "image already redeemed in this epoch"
                )

            # 3. New claim: insert image and request digest atomically.
            self._images[image] = new_receipt.receipt_id
            self._requests[digest] = (new_receipt.receipt_id, image)
            self._record("issued", "new claim", new_receipt.receipt_id)
            return ClaimOutcome(True, "issued", "", new_receipt)

    # -- internals ---------------------------------------------------------
    def _reject(self, reason: str) -> ClaimOutcome:
        self._record("rejected", reason)
        return ClaimOutcome(False, "rejected", reason)

    def _record(self, outcome: str, detail: str, receipt: Optional[str] = None) -> None:
        event: Dict[str, object] = {"outcome": outcome, "detail": detail}
        if receipt is not None:
            event["receipt_id"] = receipt
        self._audit.append(event)


class CredentialService:
    """A configured (group, scope, epoch, member table) credential issuer.

    The member table is fixed for the configured epoch.  A signature made
    against a different table, scope or epoch fails verification because the
    per-member samples and the loop challenge change.
    """

    def __init__(self, group: PrimeOrderGroup, scope, epoch,
                 ring: Sequence[int]) -> None:
        self.group = group
        self.scope = normalize_scope(scope)
        self.epoch = normalize_epoch(epoch)
        self.ring: Tuple[int, ...] = _normalize_ring(group, ring)
        self.ledger = RedemptionLedger(group, scope, epoch, self.ring)

    # -- public sampling ---------------------------------------------------
    def sample_for(self, pubkey: int) -> int:
        """This epoch's associated element ``H_i`` for one member public key."""
        from .core import hash_to_group

        return hash_to_group(self.group, pubkey, self.scope, self.epoch)

    def samples(self) -> Tuple[int, ...]:
        """``H_i`` for every member, in member-table order (the public sample)."""
        return tuple(self.sample_for(pub) for pub in self.ring)

    # -- member side -------------------------------------------------------
    def sign(self, message: bytes, member_index: int, member_secret: int,
             nonce_seed: bytes) -> RingSignature:
        from .core import sign as _sign

        return _sign(self.group, self.ring, self.scope, self.epoch, message,
                     member_index, member_secret, nonce_seed)

    # -- issuer side -------------------------------------------------------
    def redeem(self, message: bytes, signature: RingSignature) -> ClaimOutcome:
        return self.ledger.redeem(message, signature)
