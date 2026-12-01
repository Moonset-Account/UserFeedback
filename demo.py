#!/usr/bin/env python3
"""Runnable walkthrough of the offline accumulator verification library.

Runs the synthetic scenario from the task statement:

* a small composite modulus, an invertible base and RA-assigned prime reps;
* one receipt that simultaneously deletes several members and adds several;
* old members renew from their legacy witness + receipt;
* newly added members get RA witnesses; departing members are revoked;
* receipts delivered out of order / duplicated;
* a late old receipt after revocation cannot reactivate the credential;
* re-registration uses a fresh prime and the credential renews afterwards;
* every result is cross-checked against the per-version complete roster oracle.

Run:  python3 demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from offline_accumulator import (  # noqa: E402
    DEFAULT_RA_KEY,
    CredentialStatus,
    DirectoryAuthority,
    OfflineGate,
    ReceiptConflictError,
    check_member_witness,
    witness_value,
)
from offline_accumulator.wallet import KIND_INACTIVE  # noqa: E402


def hr(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def oracle_witness(auth: DirectoryAuthority, member: str, version: int) -> int:
    return auth.witness_for(member, version)


def main() -> int:
    hr("1. Setup: synthetic modulus, invertible base, prime representatives")
    auth = DirectoryAuthority()  # defaults: n=1_000_001 (=101*9901), g=7
    print(f"modulus n = {auth.modulus}, base g = {auth.base}, gcd(g,n)=1")

    a0 = auth.genesis(
        {"alice": 2, "bob": 3, "carol": 5, "dave": 7, "erin": 11}
    )
    print(f"v0 roster = {auth.roster_at(0)}")
    print(f"A0 = g^(product reps) mod n = {a0}")

    legacy = {m: auth.witness_for(m, 0) for m in auth.roster_at(0)}
    for m, w in legacy.items():
        rep = auth.representative_of(m, 0)
        assert check_member_witness(w, rep, a0, auth.modulus)
    print("all five legacy witnesses verify against A0")

    hr("2. One receipt simultaneously deletes 3 and adds 3 representatives")
    r1 = auth.change(
        0,
        delete=["carol", "dave", "erin"],
        add={"frank": 13, "grace": 17, "heidi": 19},
    )
    print(f"receipt {r1.id[:16]}...  v{r1.prev_version} -> v{r1.version}")
    print(f"  deleted reps = {r1.deleted}")
    print(f"  added   reps = {r1.added}")
    print(f"  intermediate M = {r1.intermediate}")
    print(f"  final      N = {r1.final}")
    print(f"  synthetic signature valid = {r1.verify_signature(auth.signing_key)}")

    gate_alice = OfflineGate(
        member_id="alice", witness=legacy["alice"],
        start_accumulator=a0, registry=auth.registry,
    )
    gate_bob = OfflineGate(
        member_id="bob", witness=legacy["bob"],
        start_accumulator=a0, registry=auth.registry,
    )
    gate_carol = OfflineGate(
        member_id="carol", witness=legacy["carol"],
        start_accumulator=a0, registry=auth.registry,
    )

    d_alice = gate_alice.receive(r1)
    d_bob = gate_bob.receive(r1)
    d_carol = gate_carol.receive(r1)
    print(f"alice transition: {d_alice.transitions[0].kind}")
    print(f"bob   transition: {d_bob.transitions[0].kind}")
    print(f"carol transition: {d_carol.transitions[0].kind}")

    a1 = auth.accumulator_at(1)
    roster1 = auth.roster_at(1)
    print(f"v1 roster = {dict(roster1)}")
    print(f"A1 = {a1}")

    # Old members: renewed witness must equal the full-roster oracle witness.
    for gate, member in ((gate_alice, "alice"), (gate_bob, "bob")):
        expected = oracle_witness(auth, member, 1)
        got = gate.credential.witness
        assert got == expected, (member, got, expected)
        assert gate.verify_current_credential()
        print(
            f"old member {member:<6} rep={gate.credential.representative:>2}: "
            f"renewed witness == oracle ({got}) and verifies against A1"
        )

    # New members: RA-issued witnesses verify against the new accumulator.
    for member in ("frank", "grace", "heidi"):
        rep = auth.representative_of(member, 1)
        w_new = auth.witness_for(member, 1)
        assert check_member_witness(w_new, rep, a1, auth.modulus)
        assert w_new == witness_value(
            auth.base, roster1.values(), rep, auth.modulus
        )
        print(f"new member {member:<6} rep={rep:>2}: RA witness {w_new} verifies A1")

    # Departing members: old witnesses no longer authenticate against A1.
    for member in ("carol", "dave", "erin"):
        rep = auth.representative_of(member, 0)
        old_w = legacy[member]
        still_old = check_member_witness(old_w, rep, a0, auth.modulus)
        gone_new = check_member_witness(old_w, rep, a1, auth.modulus)
        assert still_old and not gone_new
        print(
            f"exit member {member:<6} rep={rep:>2}: old witness still matches A0 "
            f"({still_old}) but fails A1 ({gone_new})"
        )
    assert gate_carol.wallet.credential.status == CredentialStatus.REVOKED
    assert gate_carol.credential.witness is None
    print("carol's gate credential is REVOKED and its witness was dropped")

    hr("3. Duplicate delivery and a late old receipt cannot reactivate carol")
    dup = gate_carol.receive(r1)
    print(f"re-deliver R1 -> ledger status {dup.status.value}, "
          f"wallet transitions: {[t.kind for t in dup.transitions]}")
    assert dup.status.value == "duplicate"
    assert gate_carol.wallet.credential.status == CredentialStatus.REVOKED

    # Directly offer the old v0->v1 receipt to the revoked wallet.
    late = gate_carol.wallet.apply_receipt(r1)
    print(f"revoked wallet.apply(old R1) -> kind={late.kind} (expect {KIND_INACTIVE})")
    assert late.kind == KIND_INACTIVE
    assert gate_carol.wallet.credential.status == CredentialStatus.REVOKED

    # A competing receipt for the same predecessor v0 (a fork) must be refused.
    r1_fork = auth_builder_fork()
    try:
        gate_carol.receive(r1_fork)
    except ReceiptConflictError as exc:
        print(f"fork receipt same prev v0 -> ReceiptConflictError: {exc}")
    else:  # pragma: no cover - defensive
        raise AssertionError("fork receipt was unexpectedly accepted")
    assert gate_carol.wallet.credential.status == CredentialStatus.REVOKED
    print("carol remains REVOKED after duplicate / stale / fork deliveries")

    hr("4. Re-registration uses a fresh prime, then receipts renew it")
    # Carol was revoked by R1 (her prime 5 was deleted).  Her re-registration
    # is a new addition receipt carrying a brand-new prime 23.
    r2 = auth.change(1, add={"carol": 23})
    print(f"R2 v{r2.prev_version}->v{r2.version}: deleted={r2.deleted} added={r2.added}")
    delivery = gate_carol.receive(r2)
    print(f"carol gate receives R2 while revoked -> transition {delivery.transitions[0].kind}")
    assert delivery.transitions[0].kind == KIND_INACTIVE
    assert auth.registry.representative("carol") == 23
    assert 5 in auth.registry.used_primes() and 23 in auth.registry.used_primes()

    w_carol_new = auth.witness_for("carol", 2)
    cred = gate_carol.reregister(23, w_carol_new, registry=auth.registry)
    print(f"carol re-registered with NEW rep {cred.representative}, epoch={cred.epoch}")
    assert gate_carol.verify_current_credential()

    r3 = auth.change(2, add={"ivan": 29})  # addition-only step (empty deletion)
    print(f"R3 v{r3.prev_version}->v{r3.version}: deleted={r3.deleted} added={r3.added}")
    d3 = gate_carol.receive(r3)
    t3 = d3.transitions[0]
    print(f"carol new credential renewal -> {t3.kind} to v{t3.to_version}")
    assert t3.renewed
    expected_c = oracle_witness(auth, "carol", 3)
    assert gate_carol.credential.witness == expected_c
    assert gate_carol.verify_current_credential()
    print("carol's new (rep=23) witness matches the v3 full-roster oracle")

    hr("5. Reversed delivery of a longer chain is ordered by the ledger")
    auth2 = DirectoryAuthority()
    auth2.genesis({"a": 2, "b": 3, "c": 5, "d": 7})
    chain = []
    chain.append(auth2.change(0, add={"e": 11}))
    chain.append(auth2.change(1, delete=["c"], add={"f": 13}))
    chain.append(auth2.change(2, delete=["a"], add={"g": 17, "h": 19}))
    chain.append(auth2.change(3, delete=["b", "d"], add={"i": 23}))
    gate = OfflineGate(
        member_id="e",
        witness=auth2.witness_for("e", 1),
        start_accumulator=auth2.accumulator_at(1),
        start_version=1,
        representative=11,
    )
    for receipt in reversed(chain):
        delivery = gate.receive(receipt)
        print(
            f"delivered R v{receipt.prev_version}->v{receipt.version}: "
            f"ledger={delivery.status.value}, wallet="
            f"{[t.kind for t in delivery.transitions]}"
        )
    assert gate.ledger.head_version == 4
    assert gate.verify_current_credential()
    assert gate.credential.witness == auth2.witness_for("e", 4)
    print("reversed delivery of R1..R4 converged: gate at v4, witness == oracle")

    hr("ALL DEMO CHECKS PASSED")
    return 0


def auth_builder_fork() -> Receipt:
    """Build a second, differently-computed receipt claiming predecessor v0.

    Uses a separate authority with the SAME synthetic key so the signature is
    valid; this simulates two conflicting signed receipts at one predecessor.
    """
    fork_auth = DirectoryAuthority(signing_key=DEFAULT_RA_KEY)
    fork_auth.genesis({"carol": 5, "dave": 7})
    # A valid-looking branch from the same v0 anchor but different deltas.
    return fork_auth.change(0, delete=["dave"], add={"zoe": 41})


if __name__ == "__main__":
    raise SystemExit(main())
