"""End-to-end tests against per-version complete roster oracles.

Covers the exact scenario in the task statement:

* one receipt simultaneously deletes several representatives and adds several;
* old surviving members renew with only legacy witness + receipt and match the
  direct full-roster oracle;
* newly added members get RA witnesses that verify against the new accumulator;
* departing members are revoked and their old witnesses stop authenticating;
* duplicates / reversed delivery / a late old receipt after revocation never
  reactivate the credential;
* re-registration uses a fresh prime and the renewed credential keeps tracking
  the oracle across later receipts;
* a deterministic randomized multi-version chain delivered in shuffled order
  converges for every surviving / revoked / new member.
"""

import os
import random
import sys
import unittest
from itertools import islice

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from offline_accumulator import (
    CredentialStatus,
    DirectoryAuthority,
    OfflineGate,
    ReceiptConflictError,
    check_member_witness,
    product,
    witness_value,
)
from offline_accumulator.errors import RegistryError
from offline_accumulator.registry import prime_generator
from offline_accumulator.wallet import KIND_RENEWED, KIND_REVOKED, KIND_STALE


HEADLINE_MEMBERS = {"alice": 2, "bob": 3, "carol": 5, "dave": 7, "erin": 11}
HEADLINE_DELETE = ["carol", "dave", "erin"]
HEADLINE_ADD = {"frank": 13, "grace": 17, "heidi": 19}


def build_headline():
    auth = DirectoryAuthority()
    acc0 = auth.genesis(dict(HEADLINE_MEMBERS))
    legacy = {member: auth.witness_for(member, 0) for member in HEADLINE_MEMBERS}
    receipt = auth.change(0, delete=HEADLINE_DELETE, add=dict(HEADLINE_ADD))
    return auth, acc0, legacy, receipt


class TestSimultaneousDeleteAddAgainstRosterOracle(unittest.TestCase):
    def setUp(self) -> None:
        self.auth, self.acc0, self.legacy, self.r1 = build_headline()
        self.modulus = self.auth.modulus
        self.base = self.auth.base
        self.acc1 = self.auth.accumulator_at(1)
        self.roster1 = self.auth.roster_at(1)

    def test_receipt_contains_all_required_fields_and_equations_hold(self) -> None:
        self.assertEqual((self.r1.prev_version, self.r1.version), (0, 1))
        self.assertEqual(self.r1.deleted, (5, 7, 11))
        self.assertEqual(self.r1.added, (13, 17, 19))
        self.assertTrue(self.r1.verify_signature(self.auth.signing_key))
        # Explicit mandated checks, independently recomputed.
        deleted_product = 5 * 7 * 11
        added_product = 13 * 17 * 19
        self.assertEqual(
            pow(self.r1.intermediate, deleted_product, self.modulus), self.acc0
        )
        self.assertEqual(
            pow(self.r1.intermediate, added_product, self.modulus), self.acc1
        )
        # The intermediate really is the post-deletion accumulator.
        post_delete = {
            m: r for m, r in self.auth.roster_at(0).items()
            if m not in HEADLINE_DELETE
        }
        self.assertEqual(
            self.r1.intermediate,
            pow(self.base, product(post_delete.values()), self.modulus),
        )

    def test_old_members_renew_with_legacy_witness_and_match_oracle(self) -> None:
        for member in ("alice", "bob"):
            with self.subTest(member=member):
                gate = OfflineGate(
                    member_id=member,
                    witness=self.legacy[member],
                    start_accumulator=self.acc0,
                    registry=self.auth.registry,
                )
                delivery = gate.receive(self.r1)
                self.assertEqual(len(delivery.transitions), 1)
                transition = delivery.transitions[0]
                self.assertEqual(transition.kind, KIND_RENEWED)
                self.assertEqual(transition.to_version, 1)
                self.assertTrue(gate.verify_current_credential())
                # Exact equality with the per-version complete roster oracle.
                oracle_witness = self.auth.witness_for(member, 1)
                self.assertEqual(gate.credential.witness, oracle_witness)
                rep = self.auth.representative_of(member, 1)
                self.assertEqual(gate.credential.representative, rep)
                self.assertTrue(
                    check_member_witness(
                        gate.credential.witness, rep, self.acc1, self.modulus
                    )
                )

    def test_new_members_receive_valid_ra_witnesses(self) -> None:
        for member, rep in HEADLINE_ADD.items():
            with self.subTest(new_member=member):
                self.assertEqual(self.roster1[member], rep)
                witness = self.auth.witness_for(member, 1)
                self.assertTrue(
                    check_member_witness(witness, rep, self.acc1, self.modulus)
                )
                # Direct oracle computation from the complete v1 roster.
                oracle = witness_value(
                    self.base, self.roster1.values(), rep, self.modulus
                )
                self.assertEqual(witness, oracle)

    def test_departing_members_are_revoked_and_old_witness_dies(self) -> None:
        carol_gate = OfflineGate(
            member_id="carol",
            witness=self.legacy["carol"],
            start_accumulator=self.acc0,
            registry=self.auth.registry,
        )
        delivery = carol_gate.receive(self.r1)
        self.assertEqual(delivery.transitions[0].kind, KIND_REVOKED)
        self.assertEqual(
            carol_gate.credential.status, CredentialStatus.REVOKED
        )
        self.assertIsNone(carol_gate.credential.witness)
        self.assertFalse(carol_gate.wallet.is_active)
        self.assertFalse(carol_gate.verify_current_credential())

        for member in HEADLINE_DELETE:
            rep = self.auth.representative_of(member, 0)
            old_witness = self.legacy[member]
            # Legacy witness still authenticates the OLD version...
            self.assertTrue(
                check_member_witness(old_witness, rep, self.acc0, self.modulus)
            )
            # ...but not the new accumulator after the representative is gone.
            self.assertFalse(
                check_member_witness(old_witness, rep, self.acc1, self.modulus)
            )


class TestLateReceiptReplayAndReregistration(unittest.TestCase):
    def setUp(self) -> None:
        self.auth = DirectoryAuthority()
        self.acc0 = self.auth.genesis(
            {"alice": 2, "bob": 3, "carol": 5, "dave": 7}
        )
        self.legacy_carol = self.auth.witness_for("carol", 0)
        # Linear chain with a revocation at v2 and a later re-registration.
        self.r1 = self.auth.change(0, add={"erin": 11, "frank": 13})
        self.r2 = self.auth.change(1, delete=["carol"], add={"grace": 17})
        self.r3 = self.auth.change(2, delete=["dave"], add={"heidi": 19})
        self.r4 = self.auth.change(3, add={"carol": 23})  # re-registration new prime
        self.r5 = self.auth.change(4, add={"ivan": 29})
        # The gate's LEGACY credential is carol's rep-5 witness at v0; pin the
        # representative explicitly (the shared authority registry has since
        # advanced carol's active assignment to the re-registration prime).
        self.carol = OfflineGate(
            member_id="carol",
            witness=self.legacy_carol,
            start_accumulator=self.acc0,
            representative=5,
            modulus=self.auth.modulus,
        )

    def test_revocation_then_late_old_receipt_cannot_reactivate(self) -> None:
        # Ordered arrival through the revocation version.
        d1 = self.carol.receive(self.r1)
        self.assertEqual(d1.transitions[0].kind, KIND_RENEWED)
        d2 = self.carol.receive(self.r2)
        self.assertEqual(d2.transitions[0].kind, KIND_REVOKED)
        self.assertEqual(
            self.carol.credential.status, CredentialStatus.REVOKED
        )

        # 1) Duplicate of the revocation-era receipt: ledger dedups, wallet untouched.
        dup = self.carol.receive(self.r2)
        self.assertEqual(dup.status.value, "duplicate")
        self.assertEqual(dup.transitions, [])
        self.assertEqual(
            self.carol.credential.status, CredentialStatus.REVOKED
        )

        # 2) The older v0->v1 receipt offered directly to the revoked wallet.
        late = self.carol.wallet.apply_receipt(self.r1)
        self.assertEqual(late.status, CredentialStatus.REVOKED)
        self.assertIn(late.kind, ("inactive", "stale"))
        self.assertEqual(
            self.carol.credential.status, CredentialStatus.REVOKED
        )
        self.assertIsNone(self.carol.credential.witness)

        # 3) A conflicting signed receipt for the same predecessor v0 is refused.
        fork_auth = DirectoryAuthority()
        fork_auth.genesis(
            {"alice": 2, "bob": 3, "carol": 5, "dave": 7}
        )  # same v0 anchor value
        r1_fork = fork_auth.change(0, delete=["dave"], add={"zoe": 41})
        with self.assertRaises(ReceiptConflictError):
            self.carol.receive(r1_fork)
        self.assertEqual(
            self.carol.credential.status, CredentialStatus.REVOKED
        )
        self.assertEqual(self.carol.ledger.head_version, 2)

    def test_active_wallet_ignores_stale_older_receipt(self) -> None:
        bob = OfflineGate(
            member_id="bob",
            witness=self.auth.witness_for("bob", 0),
            start_accumulator=self.acc0,
            representative=3,
        )
        bob.receive(self.r1)
        self.assertEqual(bob.credential.version, 1)
        witness_before = bob.credential.witness
        # Re-offering the already-applied receipt at wallet level is stale.
        transition = bob.wallet.apply_receipt(self.r1)
        self.assertEqual(transition.kind, KIND_STALE)
        self.assertEqual(bob.credential.witness, witness_before)
        self.assertTrue(bob.wallet.is_active)

    def test_reregistration_new_prime_then_renewal_tracks_oracle(self) -> None:
        self.carol.receive(self.r1)
        self.carol.receive(self.r2)  # carol revoked at v2
        # Later chain receipts arrive while the credential is still revoked:
        # they must not silently revive it.
        for receipt in (self.r3, self.r4):
            delivery = self.carol.receive(receipt)
            self.assertTrue(
                all(t.kind == "inactive" for t in delivery.transitions)
            )
        self.assertEqual(
            self.carol.credential.status, CredentialStatus.REVOKED
        )
        self.assertEqual(self.carol.ledger.head_version, 4)

        # Registry history: carol's old prime 5 is consumed forever; new is 23.
        self.assertEqual(self.auth.registry.history["carol"], [5, 23])

        # Load the RA-issued fresh credential at v4; the gate binds the new
        # representative to the registry's current assignment for carol (23).
        new_witness = self.auth.witness_for("carol", 4)
        cred = self.carol.reregister(23, new_witness, registry=self.auth.registry)
        self.assertEqual(cred.epoch, 1)
        self.assertEqual(cred.representative, 23)
        self.assertTrue(self.carol.verify_current_credential())
        self.assertEqual(
            self.carol.credential.witness, self.auth.witness_for("carol", 4)
        )

        # The registry never reuses a consumed prime; a further re-registration
        # would allocate yet another fresh prime.
        with self.assertRaises(RegistryError):
            self.auth.registry.assign("carol", 5)  # reuse rejected
        fresh = self.auth.registry.reregister("carol")
        self.assertNotIn(fresh, (5, 23))
        self.assertEqual(
            self.auth.registry.history["carol"], [5, 23, fresh]
        )

        # A further receipt renews the NEW credential exactly like an old one.
        delivery = self.carol.receive(self.r5)
        self.assertEqual(delivery.transitions[0].kind, KIND_RENEWED)
        self.assertEqual(self.carol.credential.version, 5)
        self.assertEqual(
            self.carol.credential.witness, self.auth.witness_for("carol", 5)
        )
        self.assertTrue(self.carol.verify_current_credential())

        # A late receipt from the old prime era cannot touch the new credential.
        stale = self.carol.wallet.apply_receipt(self.r2)  # deletes old rep 5
        self.assertEqual(stale.kind, KIND_STALE)
        self.assertEqual(self.carol.credential.representative, 23)
        self.assertTrue(self.carol.wallet.is_active)
        self.assertTrue(self.carol.verify_current_credential())

        # The revoked-era legacy witness (rep 5) remains dead at the head.
        self.assertFalse(
            check_member_witness(
                self.legacy_carol, 5, self.auth.accumulator_at(5),
                self.auth.modulus,
            )
        )


class TestShuffledMultiVersionChainOracle(unittest.TestCase):
    def test_shuffled_delivery_converges_for_all_member_classes(self) -> None:
        rng = random.Random(987654321)
        auth = DirectoryAuthority()
        pool = list(islice(prime_generator(), 48))
        initial_ids = ["m0", "m1", "m2", "m3"]
        auth.genesis({mid: pool[i] for i, mid in enumerate(initial_ids)})
        acc0 = auth.accumulator_at(0)

        gates = {
            mid: OfflineGate(
                member_id=mid,
                witness=auth.witness_for(mid, 0),
                start_accumulator=acc0,
                representative=pool[i],
            )
            for i, mid in enumerate(initial_ids)
        }
        legacy_witnesses = {
            mid: auth.witness_for(mid, 0) for mid in initial_ids
        }

        receipts = []
        next_prime = len(initial_ids)
        current_roster = dict(auth.roster_at(0))
        for step in range(6):
            ids = list(current_roster)
            rng.shuffle(ids)
            delete_count = rng.randint(0, min(2, len(ids) - 1))
            delete = ids[:delete_count]
            add: dict[str, int] = {}
            for j in range(rng.randint(1, 3)):
                mid = f"v{step}_new{j}"
                add[mid] = pool[next_prime]
                next_prime += 1
            receipt = auth.change(step, delete=delete, add=add)
            receipts.append(receipt)
            current_roster = dict(auth.roster_at(step + 1))

        delivery_order = receipts[:]
        rng.shuffle(delivery_order)
        # Every gate independently receives the same scrambled delivery stream.
        for gate in gates.values():
            for receipt in delivery_order:
                gate.receive(receipt)

        final_version = 6
        final_roster = auth.roster_at(final_version)
        final_acc = auth.accumulator_at(final_version)
        modulus = auth.modulus

        for mid, gate in gates.items():
            self.assertEqual(gate.ledger.head_version, final_version)
            self.assertEqual(
                [r.version for r in gate.ledger.canonical_chain()],
                list(range(1, final_version + 1)),
            )
            if mid in final_roster:
                self.assertTrue(gate.wallet.is_active, msg=f"{mid} should survive")
                self.assertEqual(gate.credential.version, final_version)
                self.assertEqual(
                    gate.credential.witness,
                    auth.witness_for(mid, final_version),
                    msg=f"surviving {mid} witness diverged from oracle",
                )
                self.assertTrue(gate.verify_current_credential())
            else:
                self.assertFalse(gate.wallet.is_active, msg=f"{mid} should be revoked")
                self.assertEqual(
                    gate.credential.status, CredentialStatus.REVOKED
                )
                old_rep = gate.credential.representative
                self.assertFalse(
                    check_member_witness(
                        legacy_witnesses[mid], old_rep, final_acc, modulus
                    )
                )

        # Every member present in the final complete roster has a valid witness.
        for mid, rep in final_roster.items():
            witness = auth.witness_for(mid, final_version)
            self.assertTrue(
                check_member_witness(witness, rep, final_acc, modulus),
                msg=f"final roster member {mid} witness invalid",
            )

        # No gate ledger recorded a fork on the single authoritative chain.
        for gate in gates.values():
            self.assertEqual(gate.ledger.conflicts, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
