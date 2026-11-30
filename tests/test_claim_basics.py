"""Basic claim eligibility: authorization, coverage, counts, transfers."""

from __future__ import annotations

import unittest

from claimcheck import (
    COUNT_EXHAUSTED,
    ITEM_NOT_LISTED,
    MISSING_SIGNATURE,
    TOKEN_MISMATCH,
    TRANSFER_NOT_ACCEPTED,
    UNKNOWN_CLAIMANT,
    Claim,
    check_claim,
    check_claims,
    claimable,
    parse_case,
)

from tests.fixtures import base_case, claim, copy_case, shared_count_case, transfer


class AuthorizationTests(unittest.TestCase):
    def test_owner_claim_accepted(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "alice", "tok-a", "orig", {"umbrella": 1})
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.allocated[0].item_id, "umbrella")
        self.assertEqual(result.allocated[0].ticket_id, "orig")

    def test_agent_claim_accepted_on_same_ticket(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "bob", "tok-b", "orig", {"camera": 1})
        )
        self.assertTrue(result.ok)

    def test_unknown_claimant(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "mallory", "tok-x", "orig", {"umbrella": 1})
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, UNKNOWN_CLAIMANT)

    def test_wrong_token(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "alice", "tok-b", "orig", {"umbrella": 1})
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, TOKEN_MISMATCH)

    def test_agent_cannot_claim_a_ticket_it_is_not_listed_on(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "bob", "tok-b", "repl", {"coat": 1})
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "not_authorized_for_ticket")


class CoverageTests(unittest.TestCase):
    def test_replacement_cannot_claim_unlisted_item(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "alice", "tok-a", "repl", {"camera": 1})
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, ITEM_NOT_LISTED)

    def test_original_still_serves_unlisted_items_after_replacement(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "alice", "tok-a", "orig", {"camera": 1})
        )
        self.assertTrue(result.ok)

    def test_replacement_takes_over_listed_item(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "alice", "tok-a", "repl", {"coat": 1})
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.allocated[0].ticket_id, "repl")

    def test_claim_beyond_item_capacity(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "alice", "tok-a", "orig", {"coat": 4})
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, COUNT_EXHAUSTED)

    def test_two_claims_cannot_exceed_capacity(self) -> None:
        case = parse_case(base_case())
        result = check_claims(
            case,
            [
                claim("c1", "alice", "tok-a", "repl", {"coat": 2}, sequence=6),
                claim("c2", "alice", "tok-a", "orig", {"coat": 2}, sequence=7),
            ],
        )
        # replacement declares 2 pieces for coat, original declares 3;
        # coat physically has 3
        self.assertTrue(result.claims[0].ok)
        self.assertFalse(result.claims[1].ok)
        self.assertEqual(result.claims[1].reason, COUNT_EXHAUSTED)
        self.assertEqual(result.leftover["coat"], 1)

    def test_ticket_declared_pieces_cap_a_claim(self) -> None:
        case = parse_case(base_case())
        result = check_claim(
            case, claim("c1", "alice", "tok-a", "repl", {"coat": 3})
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, COUNT_EXHAUSTED)
        self.assertIn("declared 2", result.detail)


class TransferTests(unittest.TestCase):
    def test_unsigned_transfer_moves_nothing(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [
            transfer("t1", "orig", {"umbrella": 1}, 1, to_signed=False)
        ]
        case = parse_case(data)
        result = check_claims(case, [])
        self.assertEqual(len(result.transfers), 1)
        self.assertFalse(result.transfers[0].ok)
        self.assertEqual(result.transfers[0].reason, MISSING_SIGNATURE)
        self.assertEqual(result.leftover["umbrella"], 1)

    def test_rejected_transfer_moves_nothing(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [transfer("t1", "orig", {"umbrella": 1}, 1, accepted=False)]
        case = parse_case(data)
        result = check_claims(case, [])
        self.assertEqual(result.transfers[0].reason, TRANSFER_NOT_ACCEPTED)
        self.assertEqual(result.leftover["umbrella"], 1)

    def test_signed_transfer_consumes_capacity(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [transfer("t1", "orig", {"coat": 1}, 1)]
        case = parse_case(data)
        result = check_claims(case, [])
        self.assertTrue(result.transfers[0].ok)
        self.assertEqual(result.leftover["coat"], 2)

    def test_transfer_then_two_claims_share_remainder(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [transfer("t1", "orig", {"umbrella": 1}, 1)]
        case = parse_case(data)
        result = check_claims(
            case,
            [
                claim("c1", "alice", "tok-a", "orig", {"umbrella": 1}, sequence=2),
                claim("c2", "bob", "tok-b", "orig", {"umbrella": 1}, sequence=3),
            ],
        )
        self.assertFalse(result.claims[0].ok)
        self.assertFalse(result.claims[1].ok)
        self.assertEqual(result.claims[0].reason, COUNT_EXHAUSTED)
        self.assertEqual(result.leftover["umbrella"], 0)


class ClaimableTests(unittest.TestCase):
    def test_claimable_lists_free_items(self) -> None:
        case = parse_case(base_case())
        items = dict(claimable(case, "alice", "tok-a"))
        self.assertEqual(items["umbrella"], 1)
        self.assertEqual(items["camera"], 1)
        # coat is valid on both papers; the physical count (3) arbitrates, so
        # the listing is 3 even though the replacement alone declares 2
        self.assertEqual(items["coat"], 3)

    def test_claimable_empty_for_unknown_token(self) -> None:
        case = parse_case(base_case())
        self.assertEqual(claimable(case, "alice", "nope"), [])


class EmptyClaimTests(unittest.TestCase):
    def test_empty_claim_rejected(self) -> None:
        case = parse_case(base_case())
        result = check_claim(case, Claim("c1", "alice", "tok-a", "orig", ()))
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "empty_claim")


class DefaultSequenceTests(unittest.TestCase):
    def test_unsequenced_claims_run_after_transfers(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [transfer("t1", "orig", {"umbrella": 1}, 100)]
        case = parse_case(data)
        result = check_claims(
            case, [claim("c1", "alice", "tok-a", "orig", {"umbrella": 1})]
        )
        self.assertFalse(result.claims[0].ok)

    def test_unsequenced_claims_keep_input_order(self) -> None:
        case = parse_case(shared_count_case())
        result = check_claims(
            case,
            [
                claim("c1", "alice", "owner-a", "orig", {"coat": 3}),
                claim("c2", "carol", "agent-a", "orig", {"coat": 3}),
            ],
        )
        self.assertTrue(result.claims[0].ok)
        self.assertFalse(result.claims[1].ok)


if __name__ == "__main__":
    unittest.main()
