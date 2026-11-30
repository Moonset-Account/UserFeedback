"""Focus on the revocation arithmetic: what comes back and what does not."""

from __future__ import annotations

import unittest

from claimcheck import (
    STATE_AVAILABLE,
    STATUS_REVOKED,
    TICKET_REVOKED,
    check_claims,
    parse_case,
)

from tests.fixtures import claim, transfer


def case_with(declared: int, transferred: int, claimed_before: int,
              capacity: int = 6) -> tuple:
    data = {
        "items": [{"item_id": "coat", "count": capacity}],
        "tickets": [
            {"ticket_id": "orig", "kind": "original", "holder": "cloakroom",
             "covered_items": ["coat"],
             "status": "superseded", "superseded_by": "repl", "superseded_at": 1},
            {"ticket_id": "repl", "kind": "replacement", "holder": "cloakroom",
             "covered_items": ["coat"], "pieces": declared,
             "issued_at": 1, "status": "revoked", "revoked_at": 10},
        ],
        "transfers": [],
        "entitlements": [
            {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
            {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
            {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"},
        ],
    }
    if transferred:
        data["transfers"].append(transfer("t1", "repl", {"coat": transferred}, 2))
    claims = [
        claim(f"c{i}", "alice", "own-a", "repl", {"coat": 1}, sequence=3 + i)
        for i in range(claimed_before)
    ]
    return data, claims


class RevocationArithmeticTests(unittest.TestCase):
    def test_declared_2_one_issued_one_claimed_returns_nothing_new(self) -> None:
        # declared 2, 1 transferred + 1 claimed -> replacement exhausted
        data, claims = case_with(declared=2, transferred=1, claimed_before=1)
        case = parse_case(data)
        result = check_claims(case, claims)
        self.assertTrue(all(c.ok for c in result.claims))
        repl = result.tickets["repl"]
        self.assertEqual(repl.status, STATUS_REVOKED)
        self.assertEqual(repl.issued + repl.claimed, 2)
        self.assertEqual(repl.unissued_at_exit, 0)
        # 6 physical - 2 consumed = 4 left, owned by the original
        self.assertEqual(result.leftover["coat"], 4)
        self.assertEqual(result.inventory["coat"].ticket_id, "orig")
        self.assertEqual(result.inventory["coat"].state, STATE_AVAILABLE)

    def test_declared_4_one_issued_returns_three_to_original(self) -> None:
        data, claims = case_with(declared=4, transferred=1, claimed_before=0)
        case = parse_case(data)
        result = check_claims(case, claims)
        repl = result.tickets["repl"]
        self.assertEqual(repl.unissued_at_exit, 3)
        # the original can now claim what the replacement never issued
        after = check_claims(
            case,
            claims + [claim("late", "bob", "agt-b", "orig", {"coat": 5}, sequence=11)],
        )
        self.assertEqual(after.claims[-1].status, "accepted")
        self.assertEqual(after.leftover["coat"], 0)

    def test_pieces_already_collected_are_never_clawed_back(self) -> None:
        data, claims = case_with(declared=4, transferred=0, claimed_before=2)
        case = parse_case(data)
        result = check_claims(case, claims)
        self.assertEqual(result.inventory["coat"].claimed, 2)
        self.assertEqual(result.tickets["repl"].claimed, 2)
        self.assertEqual(result.inventory["coat"].claimed_by, ("alice",))

    def test_revoked_ticket_cannot_issue_after_revocation(self) -> None:
        data, claims = case_with(declared=4, transferred=0, claimed_before=0)
        case = parse_case(data)
        result = check_claims(
            case,
            [claim("c1", "alice", "own-a", "repl", {"coat": 1}, sequence=11)],
        )
        self.assertEqual(result.claims[0].reason, TICKET_REVOKED)

    def test_capacity_shortfall_limits_released_pieces(self) -> None:
        # declared 5 but the item only holds 3: capacity wins, never the paper
        data, _ = case_with(declared=5, transferred=0, claimed_before=0, capacity=3)
        case = parse_case(data)
        result = check_claims(
            case,
            [claim("c1", "bob", "agt-b", "orig", {"coat": 4}, sequence=11)],
        )
        self.assertEqual(result.claims[0].reason, "count_exhausted")
        self.assertEqual(result.leftover["coat"], 3)
        # the over-declaration is reported
        self.assertIn(
            "overdeclared_ticket", [m.code for m in result.mismatches]
        )


if __name__ == "__main__":
    unittest.main()
