"""Convenience facade combining the receipt ledger and one member wallet."""

from __future__ import annotations

from dataclasses import dataclass, field

from .errors import RegistryError
from .ledger import IngestResult, ReceiptLedger
from .mathcore import DEFAULT_MODULUS, check_member_witness
from .receipt import DEFAULT_RA_KEY, Receipt
from .registry import PrimeRegistry
from .wallet import MemberWallet, WalletTransition


@dataclass(slots=True)
class GateDelivery:
    """Result of feeding one receipt to an :class:`OfflineGate`."""

    result: IngestResult
    transitions: list[WalletTransition] = field(default_factory=list)

    @property
    def status(self):
        return self.result.status


class OfflineGate:
    """A gate holding one member's id and legacy witness.

    The gate owns a :class:`ReceiptLedger` anchored at the known directory
    accumulator of its legacy version and a :class:`MemberWallet` for the
    member.  The member's own prime representative is either passed directly or
    resolved from the published :class:`PrimeRegistry` (the RA assignment
    directory).  The gate never needs the full roster.
    """

    def __init__(
        self,
        *,
        member_id: str,
        witness: int,
        start_accumulator: int,
        representative: int | None = None,
        registry: PrimeRegistry | None = None,
        start_version: int = 0,
        modulus: int = DEFAULT_MODULUS,
        verify_key: bytes = DEFAULT_RA_KEY,
        ledger: ReceiptLedger | None = None,
    ) -> None:
        self.member_id = str(member_id)
        self.modulus = int(modulus)

        if representative is None:
            if registry is None:
                raise RegistryError(
                    "provide representative= or registry= so the gate can "
                    "resolve its own prime representative"
                )
            representative = registry.representative(self.member_id)
        self.representative = int(representative)

        self.ledger = ledger or ReceiptLedger(
            modulus=self.modulus,
            initial_version=int(start_version),
            initial_accumulator=int(start_accumulator),
            verify_key=verify_key,
        )
        self.wallet = MemberWallet.legacy(
            self.member_id,
            self.representative,
            int(witness),
            version=int(start_version),
            modulus=self.modulus,
        )

    @property
    def credential(self):
        return self.wallet.credential

    @property
    def head_accumulator(self) -> int:
        return self.ledger.head_accumulator

    def receive(self, receipt: Receipt) -> GateDelivery:
        """Ingest a receipt and advance the wallet over every committed link.

        If the ledger rejects the receipt (bad signature/equations or a fork)
        the exception propagates and the wallet is left untouched.
        """
        result = self.ledger.ingest(receipt)
        transitions = [self.wallet.apply_receipt(item) for item in result.applied]
        return GateDelivery(result=result, transitions=transitions)

    def receive_many(self, receipts) -> list[GateDelivery]:
        """Feed receipts in the given delivery order (any ordering allowed)."""
        return [self.receive(receipt) for receipt in receipts]

    def verify_current_credential(self) -> bool:
        """Verify the wallet's current witness against the ledger head value."""
        return self.wallet.verify_against(self.ledger.head_accumulator)

    def reregister(
        self,
        new_representative: int,
        new_witness: int,
        *,
        version: int | None = None,
        registry: PrimeRegistry | None = None,
    ):
        """Load an RA-issued fresh credential after revocation.

        The fresh witness is verified against the ledger head (or explicit
        ``version`` accumulator) before the wallet switches to it.
        """
        target_version = self.ledger.head_version if version is None else int(version)
        target_acc = self.ledger.acc_at_version[target_version]
        if not check_member_witness(
            int(new_witness), int(new_representative), target_acc, self.modulus
        ):
            raise RegistryError(
                "new registration witness does not verify against the "
                f"accumulator at v{target_version}"
            )
        if registry is not None:
            # Bind the loaded credential to the published current assignment.
            if registry.representative(self.member_id) != int(new_representative):
                raise RegistryError(
                    "new representative does not match the registry's current "
                    f"assignment for {self.member_id!r}"
                )
        return self.wallet.reregister(
            new_representative,
            new_witness,
            target_version,
        )
