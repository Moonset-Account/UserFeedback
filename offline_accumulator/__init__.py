"""Offline verification library for a synthetic prime-representative accumulator.

The gate keeps only its member id and a legacy member witness.  Change receipts
carry the signed version transition, the deleted/added prime representatives,
the post-deletion intermediate accumulator and the final accumulator.  This
package implements:

* accumulator / witness arithmetic over a small synthetic integer modulus;
* the two mandated receipt equation checks (deletion product -> old value,
  addition product -> final value);
* witness renewal for a surviving member using only the old witness and the
  receipt (a Bezout combination with the post-deletion intermediate);
* an offline receipt log that tolerates reordering and duplicates and refuses
  to splice two distinct receipts sharing one predecessor version;
* a member wallet that stays revoked once its representative is deleted and
  only returns to active state through explicit re-registration with a fresh
  representative.

The signature mechanism is a deterministic HMAC-SHA256 synthetic tag standing
in for the registration authority's signature.  It is an integrity /
authenticity placeholder for the offline synthetic setting, not a production
signature scheme.  The library uses only the Python standard library.
"""

from .errors import (
    AccumulatorError,
    CredentialRevokedError,
    ReceiptConflictError,
    ReceiptEquationError,
    ReceiptFormatError,
    RegistryError,
    SignatureError,
    StaleCredentialError,
)
from .mathcore import (
    accumulator_value,
    check_member_witness,
    is_prime,
    mod_inverse,
    product,
    renew_member_witness,
    verify_receipt_equations,
    witness_value,
)
from .receipt import (
    DEFAULT_RA_KEY,
    Receipt,
    build_receipt,
    canonical_bytes,
    receipt_identifier,
)
from .registry import PrimeRegistry, prime_generator
from .ledger import IngestStatus, ReceiptLedger
from .wallet import CredentialStatus, MemberCredential, MemberWallet, WalletTransition
from .gate import OfflineGate, GateDelivery
from .authority import DirectoryAuthority

__all__ = [
    # errors
    "AccumulatorError",
    "CredentialRevokedError",
    "ReceiptConflictError",
    "ReceiptEquationError",
    "ReceiptFormatError",
    "RegistryError",
    "SignatureError",
    "StaleCredentialError",
    # math
    "accumulator_value",
    "check_member_witness",
    "is_prime",
    "mod_inverse",
    "product",
    "renew_member_witness",
    "verify_receipt_equations",
    "witness_value",
    # receipt
    "DEFAULT_RA_KEY",
    "Receipt",
    "build_receipt",
    "canonical_bytes",
    "receipt_identifier",
    # registry / ledger / wallet / gate / authority
    "PrimeRegistry",
    "prime_generator",
    "IngestStatus",
    "ReceiptLedger",
    "CredentialStatus",
    "MemberCredential",
    "MemberWallet",
    "WalletTransition",
    "OfflineGate",
    "GateDelivery",
    "DirectoryAuthority",
]

__version__ = "1.0.0"
