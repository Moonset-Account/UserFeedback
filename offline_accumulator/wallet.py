"""Member-side credential state: legacy witness renewal and revocation sticky.

A :class:`MemberWallet` is the gate's local view of one member credential.
Its durable identity is the member id plus the current representative and
witness; the full directory roster is never needed.

State rules:

* ``ACTIVE`` + a valid witness: a committed receipt that does not delete the
  member's representative renews the witness via the Bezout transform; a
  receipt that deletes the representative moves the wallet to ``REVOKED`` and
  drops the witness.
* ``REVOKED`` is sticky: any later or late-arriving receipt is ignored for
  credential purposes and can never reactivate the wallet.
* A receipt whose version is not greater than the wallet version is a stale
  old receipt and is ignored (this is the replay protection for late receipts).
* The only way back to ``ACTIVE`` is :meth:`reregister` with a brand-new
  prime representative and a fresh witness issued by the authority at the
  current version.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .errors import RegistryError, ReceiptFormatError
from .mathcore import (
    DEFAULT_MODULUS,
    check_member_witness,
    is_prime,
    renew_member_witness,
)
from .receipt import Receipt


class CredentialStatus(str, Enum):
    ACTIVE = "active"
    REVOKED = "revoked"


# Transition kinds reported by :meth:`MemberWallet.apply_receipt`.
KIND_RENEWED = "renewed"
KIND_REVOKED = "revoked"
KIND_STALE = "stale"
KIND_INACTIVE = "inactive"


@dataclass(slots=True)
class MemberCredential:
    member_id: str
    representative: int
    witness: int | None
    version: int
    status: CredentialStatus = CredentialStatus.ACTIVE
    #: Bumped on every explicit re-registration (new representative).
    epoch: int = 0


@dataclass(frozen=True, slots=True)
class WalletTransition:
    kind: str
    member_id: str
    receipt_id: str
    from_version: int
    to_version: int
    status: CredentialStatus

    @property
    def renewed(self) -> bool:
        return self.kind == KIND_RENEWED

    @property
    def revoked(self) -> bool:
        return self.kind == KIND_REVOKED


class MemberWallet:
    """State machine for one member's witness credential."""

    def __init__(self, credential: MemberCredential, modulus: int = DEFAULT_MODULUS) -> None:
        self.credential = credential
        self.modulus = int(modulus)

    @classmethod
    def legacy(
        cls,
        member_id: str,
        representative: int,
        witness: int,
        *,
        version: int = 0,
        modulus: int = DEFAULT_MODULUS,
    ) -> "MemberWallet":
        """Create a wallet from the gate's legacy member id + old witness."""
        if not is_prime(representative):
            raise RegistryError(
                f"legacy representative {representative} is not a prime"
            )
        return cls(
            MemberCredential(
                member_id=str(member_id),
                representative=int(representative),
                witness=int(witness),
                version=int(version),
                status=CredentialStatus.ACTIVE,
            ),
            modulus,
        )

    @property
    def is_active(self) -> bool:
        return (
            self.credential.status == CredentialStatus.ACTIVE
            and self.credential.witness is not None
        )

    def verify_against(self, accumulator: int) -> bool:
        """Check the current witness against a directory accumulator."""
        cred = self.credential
        if cred.status != CredentialStatus.ACTIVE or cred.witness is None:
            return False
        return check_member_witness(
            cred.witness, cred.representative, accumulator, self.modulus
        )

    def apply_receipt(self, receipt: Receipt) -> WalletTransition:
        """Apply one ledger-committed receipt to this credential.

        This method never raises for the replay / revocation situations the
        spec cares about: stale and post-revocation receipts produce explicit
        ``stale`` / ``inactive`` transitions without mutating the credential.
        Malformed chain position (a gap) raises :class:`ReceiptFormatError`.
        """
        cred = self.credential
        from_version = cred.version

        if cred.status == CredentialStatus.REVOKED:
            return WalletTransition(
                KIND_INACTIVE,
                cred.member_id,
                receipt.id,
                from_version,
                receipt.version,
                CredentialStatus.REVOKED,
            )

        if receipt.version <= cred.version:
            # Late old receipt (duplicate or older branch): must not change
            # the credential and in particular must not revive anything.
            return WalletTransition(
                KIND_STALE,
                cred.member_id,
                receipt.id,
                from_version,
                receipt.version,
                cred.status,
            )

        if receipt.prev_version != cred.version:
            raise ReceiptFormatError(
                f"chain gap for member {cred.member_id!r}: credential is at "
                f"v{cred.version} but receipt {receipt.id[:12]}... starts at "
                f"v{receipt.prev_version}"
            )

        if cred.representative in receipt.deleted:
            cred.status = CredentialStatus.REVOKED
            cred.witness = None  # deactivate: the old witness is discarded
            cred.version = receipt.version
            return WalletTransition(
                KIND_REVOKED,
                cred.member_id,
                receipt.id,
                from_version,
                receipt.version,
                CredentialStatus.REVOKED,
            )

        new_witness = renew_member_witness(
            old_witness=cred.witness,  # type: ignore[arg-type]
            self_representative=cred.representative,
            deleted=receipt.deleted,
            added=receipt.added,
            intermediate=receipt.intermediate,
            final_accumulator=receipt.final,
            modulus=self.modulus,
        )
        cred.witness = new_witness
        cred.version = receipt.version
        return WalletTransition(
            KIND_RENEWED,
            cred.member_id,
            receipt.id,
            from_version,
            receipt.version,
            CredentialStatus.ACTIVE,
        )

    def reregister(
        self,
        new_representative: int,
        new_witness: int,
        version: int,
    ) -> MemberCredential:
        """Activate a fresh credential after revocation.

        The new representative must be a prime different from the revoked one.
        Global uniqueness / never-reuse is enforced by
        :class:`PrimeRegistry.allocate` on the issuing side; the
        :class:`OfflineGate` wrapper additionally binds the new representative
        to the registry's current assignment for this member and verifies the
        new witness against the ledger head.  The caller supplies the
        authority-issued witness for the new representative at ``version``.
        """
        cred = self.credential
        if cred.status != CredentialStatus.REVOKED:
            raise RegistryError(
                "reregistration is only valid for a revoked credential; "
                "active credentials are renewed through receipts"
            )
        new_representative = int(new_representative)
        if not is_prime(new_representative):
            raise RegistryError(
                f"new representative {new_representative} is not a prime"
            )
        if new_representative == cred.representative:
            raise RegistryError(
                "re-registration must use a new representative, "
                f"but {new_representative} equals the revoked one"
            )

        self.credential = MemberCredential(
            member_id=cred.member_id,
            representative=new_representative,
            witness=int(new_witness),
            version=int(version),
            status=CredentialStatus.ACTIVE,
            epoch=cred.epoch + 1,
        )
        return self.credential
