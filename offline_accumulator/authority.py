"""Registration-authority / directory simulator for synthetic local validation.

This is the *issuing* side: it keeps the per-version complete rosters, assigns
fresh prime representatives, computes the exact accumulator values and signs
change receipts.  It is test/demo infrastructure -- the gate-side library in
the other modules never trusts this object; it verifies receipts from their
signed contents and the equations.

The per-version rosters are also the "逐版完整名单" oracle used by the tests
to cross-check every renewed / issued witness.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import gcd

from .errors import RegistryError
from .mathcore import DEFAULT_BASE, DEFAULT_MODULUS, accumulator_value, witness_value
from .receipt import DEFAULT_RA_KEY, Receipt, build_receipt
from .registry import PrimeRegistry


class DirectoryAuthority:
    """Holds the authoritative versioned rosters and issues receipts/witnesses."""

    def __init__(
        self,
        *,
        modulus: int = DEFAULT_MODULUS,
        base: int = DEFAULT_BASE,
        signing_key: bytes = DEFAULT_RA_KEY,
        registry: PrimeRegistry | None = None,
    ) -> None:
        self.modulus = int(modulus)
        self.base = int(base)
        self.signing_key = signing_key
        if gcd(self.base, self.modulus) != 1:
            raise RegistryError(
                f"base {self.base} is not invertible modulo {self.modulus}"
            )
        self.registry = registry or PrimeRegistry()
        #: version -> {member_id: representative}
        self.rosters: dict[int, dict[str, int]] = {}
        #: version -> accumulator value
        self.accumulators: dict[int, int] = {}

    # ------------------------------------------------------------- genesis

    def genesis(self, members: Mapping[str, int | None]) -> int:
        """Create version 0 roster.

        Each value is an explicit prime representative or ``None`` to let the
        registry allocate the next unused prime.  Returns the v0 accumulator.
        """
        roster: dict[str, int] = {}
        for member_id, prime in members.items():
            roster[str(member_id)] = self.registry.assign(str(member_id), prime)
        self.rosters[0] = roster
        self.accumulators[0] = accumulator_value(
            self.base, roster.values(), self.modulus
        )
        return self.accumulators[0]

    # ------------------------------------------------------------- queries

    def roster_at(self, version: int) -> Mapping[str, int]:
        return dict(self.rosters[int(version)])

    def accumulator_at(self, version: int) -> int:
        return self.accumulators[int(version)]

    def representative_of(self, member_id: str, version: int) -> int:
        return self.rosters[int(version)][str(member_id)]

    def witness_for(self, member_id: str, version: int) -> int:
        """Authority-issued witness for a member at a given roster version."""
        roster = self.rosters[int(version)]
        member_id = str(member_id)
        if member_id not in roster:
            raise RegistryError(
                f"member {member_id!r} is not in the v{version} roster"
            )
        return witness_value(
            self.base, roster.values(), roster[member_id], self.modulus
        )

    # ------------------------------------------------------------- changes

    def change(
        self,
        prev_version: int,
        *,
        delete: Sequence[str] = (),
        add: Mapping[str, int | None] | None = None,
    ) -> Receipt:
        """Produce and sign the receipt for ``prev_version -> prev_version+1``.

        ``delete`` is a sequence of member ids currently in the roster.
        ``add`` maps new member ids to an explicit prime or ``None`` for a
        fresh registry allocation.  A returning member id (re-registration)
        must be absent from the previous roster and receives a brand-new
        prime.
        """
        prev_version = int(prev_version)
        if prev_version not in self.rosters:
            raise RegistryError(f"unknown predecessor version v{prev_version}")
        old_roster = dict(self.rosters[prev_version])

        delete_ids = tuple(str(mid) for mid in delete)
        for member_id in delete_ids:
            if member_id not in old_roster:
                raise RegistryError(
                    f"cannot delete {member_id!r}: absent from v{prev_version} roster"
                )
        delete_set = set(delete_ids)
        deleted_reps = tuple(sorted(old_roster[mid] for mid in delete_ids))

        add = dict(add or {})
        new_reps: dict[str, int] = {}
        for member_id, prime in add.items():
            member_id = str(member_id)
            if member_id in old_roster:
                raise RegistryError(
                    f"cannot add {member_id!r} while still active at v{prev_version}; "
                    "a returning member must be re-registered after revocation"
                )
            new_reps[member_id] = self.registry.assign(member_id, prime)
        added_reps = tuple(sorted(new_reps.values()))

        post_delete = {
            member_id: rep
            for member_id, rep in old_roster.items()
            if member_id not in delete_set
        }
        intermediate = accumulator_value(
            self.base, post_delete.values(), self.modulus
        )

        new_roster = dict(post_delete)
        new_roster.update(new_reps)
        version = prev_version + 1
        final = accumulator_value(self.base, new_roster.values(), self.modulus)

        receipt = build_receipt(
            prev_version,
            version,
            deleted_reps,
            added_reps,
            intermediate,
            final,
            self.signing_key,
        )

        # Publish the new authoritative version only after the receipt is built.
        self.rosters[version] = new_roster
        self.accumulators[version] = final
        return receipt
