"""Generated synthetic cases: invariants that must hold for any timeline.

The generator is seeded, so failures are reproducible.  These tests do not
assert exact outcomes; they assert conservation and consistency properties the
engine must never violate.
"""

from __future__ import annotations

import random
import unittest

from claimcheck import (
    ACCEPTED,
    COUNT_EXHAUSTED,
    ITEM_NOT_LISTED,
    TOKEN_LIMIT_EXCEEDED,
    check_claims,
    parse_case,
)

SEED = 20261130


def build_case(rng: random.Random) -> dict:
    items = [
        {"item_id": "coat", "count": rng.randint(1, 4)},
        {"item_id": "umbrella", "count": rng.randint(1, 2)},
        {"item_id": "camera"},
    ]
    replacement_status = rng.choice(["active", "active", "revoked"])
    repl: dict = {
        "ticket_id": "repl",
        "kind": "replacement",
        "holder": "cloakroom",
        "covered_items": sorted(rng.sample(["coat", "umbrella"], k=rng.randint(1, 2))),
        "pieces": rng.randint(0, 4),
        "issued_at": 5,
    }
    if replacement_status == "revoked":
        repl["status"] = "revoked"
        repl["revoked_at"] = rng.randint(9, 13)
    tickets = [
        {"ticket_id": "orig", "kind": "original", "holder": "cloakroom",
         "covered_items": ["coat", "umbrella", "camera"]},
        repl,
    ]
    entitlements = [
        {"ticket_id": "orig", "subject": "alice", "token": "own-a",
         "role": "owner", "pieces": rng.choice([None, 1, 2, 3])},
        {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
        {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"},
    ]
    transfers = []
    for index in range(rng.randint(0, 2)):
        ticket = rng.choice(["orig", "repl"])
        item_id = rng.choice(["coat", "umbrella", "camera"])
        transfers.append({
            "transfer_id": f"t{index}",
            "from_party": "counter",
            "to_party": "cloakroom",
            "ticket_id": ticket,
            "items": {item_id: rng.randint(1, 2)},
            "sequence": rng.randint(1, 4),
            "from_signed": rng.random() > 0.15,
            "to_signed": rng.random() > 0.15,
        })
    return {
        "items": items,
        "tickets": tickets,
        "transfers": transfers,
        "entitlements": entitlements,
    }


def build_claims(rng: random.Random) -> list[dict]:
    """Mostly authorisation-valid claims so accepted paths are exercised too."""

    claims = []
    item_pool = ["coat", "umbrella", "camera"]
    legit = [("alice", "own-a", "orig"), ("alice", "own-a", "repl"),
             ("bob", "agt-b", "orig")]
    for index in range(rng.randint(4, 10)):
        if rng.random() < 0.8:
            claimant, token, ticket = rng.choice(legit)
        else:
            claimant, token, ticket = rng.choice(
                [("alice", "own-a", "repl"), ("bob", "agt-b", "repl"),
                 ("mallory", "tok-x", "orig"), ("alice", "agt-b", "orig")]
            )
        items = {}
        for item_id in rng.sample(item_pool, k=rng.randint(1, 2)):
            items[item_id] = rng.randint(1, 3)
        claims.append({
            "claim_id": f"c{index}",
            "claimant": claimant,
            "token": token,
            "ticket_id": ticket,
            "items": items,
            "sequence": rng.randint(6, 16),
        })
    return claims


class GeneratedInvariantTests(unittest.TestCase):
    def test_capacity_is_never_oversold(self) -> None:
        for seed in range(SEED, SEED + 40):
            rng = random.Random(seed)
            case = parse_case(build_case(rng))
            claims = build_claims(rng)
            result = check_claims(case, claims)

            for item_id, line in result.inventory.items():
                self.assertGreaterEqual(line.remaining, 0, f"seed {seed}")
                self.assertEqual(
                    line.handed_over + line.claimed + line.remaining,
                    line.capacity,
                    f"seed {seed} item {item_id} does not add up",
                )

    def test_tickets_never_issue_more_than_they_declare(self) -> None:
        for seed in range(SEED, SEED + 40):
            rng = random.Random(seed)
            case = parse_case(build_case(rng))
            result = check_claims(case, build_claims(rng))
            for position in result.tickets.values():
                self.assertLessEqual(
                    position.issued + position.claimed,
                    position.declared,
                    f"seed {seed} ticket {position.ticket_id} over-issued",
                )
                self.assertGreaterEqual(position.remaining, 0, f"seed {seed}")

    def test_accepted_claims_match_inventory_claims(self) -> None:
        for seed in range(SEED, SEED + 40):
            rng = random.Random(seed)
            case = parse_case(build_case(rng))
            result = check_claims(case, build_claims(rng))

            accepted_total: dict[str, int] = {}
            for claim in result.claims:
                if claim.status != ACCEPTED:
                    continue
                for allocation in claim.allocated:
                    accepted_total[allocation.item_id] = (
                        accepted_total.get(allocation.item_id, 0) + allocation.quantity
                    )
            for item_id, line in result.inventory.items():
                self.assertEqual(
                    accepted_total.get(item_id, 0), line.claimed,
                    f"seed {seed} item {item_id}: allocations do not match ledger",
                )

    def test_every_rejection_has_a_registered_reason(self) -> None:
        known = {
            "unknown_claimant",
            "not_authorized_for_ticket",
            "token_mismatch",
            "unknown_ticket",
            "ticket_revoked",
            "ticket_superseded",
            "ticket_not_issued",
            "material_blocked",
            "missing_signature",
            "transfer_not_accepted",
            "empty_transfer",
            "empty_claim",
            "item_not_in_scope",
            ITEM_NOT_LISTED,
            COUNT_EXHAUSTED,
            TOKEN_LIMIT_EXCEEDED,
            "bad_quantity",
        }
        for seed in range(SEED, SEED + 40):
            rng = random.Random(seed)
            case = parse_case(build_case(rng))
            claims = build_claims(rng)
            for claim in claims:
                claim["sequence"] = 20  # after the replacement is issued
            result = check_claims(case, claims)
            for claim in result.rejected_claims:
                self.assertIn(claim.reason, known, f"seed {seed}")
                self.assertTrue(claim.detail, f"seed {seed}")

    def test_running_twice_gives_identical_results(self) -> None:
        for seed in range(SEED, SEED + 10):
            rng = random.Random(seed)
            case = parse_case(build_case(rng))
            claims = build_claims(rng)
            first = check_claims(case, claims).to_dict()
            second = check_claims(case, claims).to_dict()
            self.assertEqual(first, second, f"seed {seed}")


if __name__ == "__main__":
    unittest.main()
