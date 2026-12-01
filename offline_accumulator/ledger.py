"""Offline receipt log: ordered chain application, reordering, duplicates, forks.

The ledger is the verification side of a gate.  It anchors the chain at one
known accumulator version and accepts receipts whose ``prev_version`` is an
already anchored version; receipts arriving early are buffered and flushed
once their predecessor anchor exists.

Invariants enforced here:

* every ingested receipt passes shape validation, signature verification and
  the two accumulator equations before it is committed;
* the same content id delivered again is reported as ``DUPLICATE`` and never
  re-applied;
* each predecessor version has at most one committed successor receipt; two
  *different* receipts with the same predecessor raise
  :class:`ReceiptConflictError` and are recorded in ``conflicts`` -- the
  ledger never commits one branch's fields together with another's;
* committed receipts are stored in chain order in ``applied`` and the
  accumulator at every committed version is available in ``acc_at_version``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .errors import ReceiptConflictError, ReceiptEquationError, SignatureError
from .mathcore import DEFAULT_MODULUS, verify_receipt_equations
from .receipt import DEFAULT_RA_KEY, Receipt, validate_receipt_shape


class IngestStatus(str, Enum):
    APPLIED = "applied"
    DUPLICATE = "duplicate"
    PENDING = "pending"


@dataclass(frozen=True, slots=True)
class ConflictRecord:
    """A detected fork: two distinct receipts share one predecessor version."""

    predecessor_version: int
    incoming_id: str
    existing_id: str | None
    incoming_receipt: Receipt
    existing_receipt: Receipt | None
    reason: str


@dataclass(slots=True)
class IngestResult:
    status: IngestStatus
    receipt: Receipt
    #: All receipts newly committed by this ``ingest`` call, in chain order
    #: (this includes buffered receipts flushed as a consequence).
    applied: list[Receipt] = field(default_factory=list)
    detail: str = ""


class ReceiptLedger:
    """Chain-of-receipts verifier and local state."""

    def __init__(
        self,
        *,
        modulus: int = DEFAULT_MODULUS,
        initial_version: int = 0,
        initial_accumulator: int,
        verify_key: bytes = DEFAULT_RA_KEY,
        verify_signatures: bool = True,
    ) -> None:
        self.modulus = int(modulus)
        self.verify_key = verify_key
        self.verify_signatures = verify_signatures

        #: Accumulator value known at each anchored version.
        self.acc_at_version: dict[int, int] = {
            int(initial_version): int(initial_accumulator)
        }
        self.initial_version = int(initial_version)
        self.head_version = int(initial_version)
        self.head_accumulator = int(initial_accumulator)

        #: Committed receipts in chain (commit) order.
        self.applied: list[Receipt] = []
        #: Content ids of every receipt seen after signature validation.
        self.seen_ids: set[str] = set()
        #: Content ids of committed receipts.
        self.applied_ids: set[str] = set()
        #: predecessor_version -> committed receipt id (at most one successor).
        self.committed_successor: dict[int, str] = {}
        #: Receipts waiting for their predecessor anchor, keyed by prev version.
        self.pending: dict[int, list[Receipt]] = {}
        self.conflicts: list[ConflictRecord] = []
        self.rejected: list[Receipt] = []

    # ------------------------------------------------------------------ ingest

    def ingest(self, receipt: Receipt) -> IngestResult:
        """Validate and (possibly) commit one receipt.

        Returns an :class:`IngestResult`.  Raises
        :class:`SignatureError`, :class:`ReceiptFormatError`,
        :class:`ReceiptEquationError` or :class:`ReceiptConflictError` when a
        receipt cannot be accepted.
        """
        validate_receipt_shape(receipt, self.modulus)

        if self.verify_signatures and not receipt.verify_signature(self.verify_key):
            raise SignatureError(
                f"receipt {receipt.id[:12]}... failed synthetic signature verification"
            )

        rid = receipt.id
        if rid in self.seen_ids:
            return IngestResult(
                IngestStatus.DUPLICATE,
                receipt,
                [],
                "receipt content already seen; ignored as duplicate",
            )
        self.seen_ids.add(rid)

        # Fork guard for an already anchored predecessor with a successor.
        existing_id = self.committed_successor.get(receipt.prev_version)
        if (
            receipt.prev_version in self.acc_at_version
            and existing_id is not None
            and existing_id != rid
        ):
            conflict = ConflictRecord(
                predecessor_version=receipt.prev_version,
                incoming_id=rid,
                existing_id=existing_id,
                incoming_receipt=receipt,
                existing_receipt=self._receipt_by_id(existing_id),
                reason=(
                    f"two distinct receipts claim predecessor version "
                    f"{receipt.prev_version}; refusing to splice branches"
                ),
            )
            self.conflicts.append(conflict)
            self.rejected.append(receipt)
            raise ReceiptConflictError(conflict.reason, conflict=conflict)

        if receipt.prev_version not in self.acc_at_version:
            self.pending.setdefault(receipt.prev_version, []).append(receipt)
            return IngestResult(
                IngestStatus.PENDING,
                receipt,
                [],
                f"predecessor v{receipt.prev_version} not anchored yet; buffered",
            )

        committed: list[Receipt] = [self._commit(receipt)]
        committed.extend(self._flush_pending())
        return IngestResult(IngestStatus.APPLIED, receipt, committed, "receipt committed")

    # ------------------------------------------------------------- internals

    def _commit(self, receipt: Receipt) -> Receipt:
        old_acc = self.acc_at_version[receipt.prev_version]
        verify_receipt_equations(
            old_acc,
            receipt.intermediate,
            receipt.final,
            receipt.deleted,
            receipt.added,
            self.modulus,
        )
        rid = receipt.id
        self.applied.append(receipt)
        self.applied_ids.add(rid)
        self.committed_successor[receipt.prev_version] = rid
        self.acc_at_version[receipt.version] = receipt.final
        self.head_version = receipt.version
        self.head_accumulator = receipt.final
        return receipt

    def _flush_pending(self) -> list[Receipt]:
        """Commit buffered receipts whose anchors have since appeared.

        Runs to a fixed point so one newly committed receipt can unlock the
        next link in a reversed delivery.  A pending group containing two
        distinct receipts for one predecessor is recorded as a conflict and
        neither branch is committed automatically.
        """
        committed: list[Receipt] = []
        progressing = True
        while progressing:
            progressing = False
            for prev_version in list(self.pending.keys()):
                if prev_version not in self.acc_at_version:
                    continue
                group = self.pending.pop(prev_version)
                unique_by_id: dict[str, Receipt] = {}
                for candidate in group:
                    unique_by_id.setdefault(candidate.id, candidate)

                if len(unique_by_id) > 1:
                    members = list(unique_by_id.values())
                    record = ConflictRecord(
                        predecessor_version=prev_version,
                        incoming_id=members[0].id,
                        existing_id=None,
                        incoming_receipt=members[0],
                        existing_receipt=None,
                        reason=(
                            f"pending group for v{prev_version} contains "
                            f"{len(members)} distinct receipts; not auto-spliced"
                        ),
                    )
                    self.conflicts.append(record)
                    for candidate in members:
                        self.rejected.append(candidate)
                    progressing = True
                    continue

                candidate = next(iter(unique_by_id.values()))
                existing_id = self.committed_successor.get(prev_version)
                if existing_id is not None and existing_id != candidate.id:
                    record = ConflictRecord(
                        predecessor_version=prev_version,
                        incoming_id=candidate.id,
                        existing_id=existing_id,
                        incoming_receipt=candidate,
                        existing_receipt=self._receipt_by_id(existing_id),
                        reason="buffered receipt conflicts with committed successor",
                    )
                    self.conflicts.append(record)
                    self.rejected.append(candidate)
                    progressing = True
                    continue

                try:
                    committed.append(self._commit(candidate))
                except ReceiptEquationError as exc:
                    self.rejected.append(candidate)
                    raise ReceiptEquationError(
                        f"buffered receipt {candidate.id[:12]} failed verification: {exc}"
                    ) from exc
                progressing = True
                break  # restart scan: the new version may unlock another group
        return committed

    def _receipt_by_id(self, rid: str) -> Receipt | None:
        for receipt in self.applied:
            if receipt.id == rid:
                return receipt
        return None

    # ------------------------------------------------------------- queries

    def is_applied(self, receipt_id: str) -> bool:
        return receipt_id in self.applied_ids

    def accumulator_at(self, version: int) -> int:
        return self.acc_at_version[int(version)]

    def canonical_chain(self) -> tuple[Receipt, ...]:
        """Committed receipts in chain order."""
        return tuple(self.applied)

    def reverify_chain(self) -> None:
        """Re-run every committed receipt's equations against its anchor."""
        for receipt in self.applied:
            verify_receipt_equations(
                self.acc_at_version[receipt.prev_version],
                receipt.intermediate,
                receipt.final,
                receipt.deleted,
                receipt.added,
                self.modulus,
            )
