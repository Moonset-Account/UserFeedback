"""Claim-list level structure and lifecycle refusals."""

from __future__ import annotations

import unittest

from claimcheck import StructureError, TICKET_NOT_ISSUED, check_claims, parse_case

from tests.fixtures import base_case, claim, copy_case


class ClaimListStructureTests(unittest.TestCase):
    def test_unknown_item_in_claim_raises(self) -> None:
        case = parse_case(base_case())
        with self.assertRaises(StructureError) as ctx:
            check_claims(case, [claim("c1", "alice", "tok-a", "orig", {"ghost": 1})])
        self.assertEqual(ctx.exception.code, "unknown_item")

    def test_duplicate_claim_id_raises(self) -> None:
        case = parse_case(base_case())
        with self.assertRaises(StructureError) as ctx:
            check_claims(
                case,
                [
                    claim("c1", "alice", "tok-a", "orig", {"umbrella": 1}),
                    claim("c1", "bob", "tok-b", "orig", {"camera": 1}),
                ],
            )
        self.assertEqual(ctx.exception.code, "duplicate_id")

    def test_claim_missing_fields_raises(self) -> None:
        case = parse_case(base_case())
        with self.assertRaises(StructureError) as ctx:
            check_claims(case, [{"claim_id": "c1", "claimant": "alice"}])
        self.assertEqual(ctx.exception.code, "missing_field")


class LifecycleRefusalTests(unittest.TestCase):
    def test_claim_before_replacement_is_issued(self) -> None:
        case = parse_case(base_case())
        result = check_claims(
            case,
            [claim("c1", "alice", "tok-a", "repl", {"coat": 1}, sequence=4)],
        )
        self.assertFalse(result.claims[0].ok)
        self.assertEqual(result.claims[0].reason, TICKET_NOT_ISSUED)

    def test_claim_through_superseded_original(self) -> None:
        data = copy_case(base_case())
        data["tickets"][0].update(
            {"status": "superseded", "superseded_by": "repl", "superseded_at": 5}
        )
        case = parse_case(data)
        result = check_claims(
            case,
            [
                claim("c1", "alice", "tok-a", "orig", {"coat": 1}, sequence=6),
                claim("c2", "bob", "tok-b", "orig", {"umbrella": 1}, sequence=6),
            ],
        )
        # supersession covers only the coat; the umbrella still belongs to orig
        self.assertEqual(result.claims[0].reason, "ticket_superseded")
        self.assertTrue(result.claims[1].ok)

    def test_unknown_ticket_on_claim(self) -> None:
        case = parse_case(base_case())
        result = check_claims(
            case,
            [claim("c1", "alice", "tok-a", "ghost", {"coat": 1}, sequence=6)],
        )
        self.assertEqual(result.claims[0].reason, "unknown_ticket")


if __name__ == "__main__":
    unittest.main()
