"""End-to-end acceptance for the headline scenario in the brief.

An original ticket and a later custody ticket are both valid for the same
garment (the replacement did not supersede the original, it only names the
garment).  The holder and her agent take pieces in an interleaved order; one
signed handover has already moved a piece; the replacement is partially
collected and then revoked; and the final inventory ownership must be stated.
"""

from __future__ import annotations

import unittest

from claimcheck import (
    ACCEPTED,
    COUNT_EXHAUSTED,
    ITEM_NOT_LISTED,
    STATE_AVAILABLE,
    STATE_EXHAUSTED,
    TICKET_REVOKED,
    check_claims,
    parse_case,
)


def scenario() -> dict:
    """A 4-piece coat rail, one scarf and one camera.

    Timeline (sequence):
      1  signed handover: 1 coat to the cloakroom desk through the original
      2  rejected handover: 1 coat, not signed by the incoming side
      5  replacement issued: covers the coat only, declares 2 pieces
      6  alice (holder) collects 1 coat on the replacement
      7  bob (agent on the original) collects 1 coat on the original
      8  alice tries 2 more on the replacement -> it has only 1 piece left
      9  bob collects the scarf on the original
      9  alice tries the scarf on the replacement -> not listed there
      10 replacement revoked (1 of its 2 declared pieces was never issued)
      11 alice collects a coat on the original, which stayed valid throughout
      12 bob tries one more coat -> physically used up
      13 alice tries the replacement again -> it is revoked
    """

    return {
        "items": [
            {"item_id": "coat", "count": 4},
            {"item_id": "scarf"},
            {"item_id": "camera"},
        ],
        "tickets": [
            {"ticket_id": "orig", "kind": "original", "holder": "cloakroom",
             "covered_items": ["coat", "scarf", "camera"]},
            {"ticket_id": "repl", "kind": "replacement", "holder": "cloakroom",
             "covered_items": ["coat"], "pieces": 2,
             "issued_at": 5, "status": "revoked", "revoked_at": 10},
        ],
        "transfers": [
            {"transfer_id": "h1", "from_party": "counter", "to_party": "cloakroom",
             "ticket_id": "orig", "items": {"coat": 1}, "sequence": 1,
             "accepted": True, "from_signed": True, "to_signed": True},
            {"transfer_id": "h2", "from_party": "counter", "to_party": "cloakroom",
             "ticket_id": "orig", "items": {"coat": 1}, "sequence": 2,
             "accepted": True, "from_signed": True, "to_signed": False},
        ],
        "entitlements": [
            {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
            {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
            {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"},
        ],
    }


CLAIMS = [
    {"claim_id": "k1", "claimant": "alice", "token": "own-a", "ticket_id": "repl",
     "items": {"coat": 1}, "sequence": 6},
    {"claim_id": "k2", "claimant": "bob", "token": "agt-b", "ticket_id": "orig",
     "items": {"coat": 1}, "sequence": 7},
    {"claim_id": "k3", "claimant": "alice", "token": "own-a", "ticket_id": "repl",
     "items": {"coat": 2}, "sequence": 8},
    {"claim_id": "k4", "claimant": "bob", "token": "agt-b", "ticket_id": "orig",
     "items": {"scarf": 1}, "sequence": 9},
    {"claim_id": "k5", "claimant": "alice", "token": "own-a", "ticket_id": "repl",
     "items": {"scarf": 1}, "sequence": 9},
    {"claim_id": "k6", "claimant": "alice", "token": "own-a", "ticket_id": "orig",
     "items": {"coat": 1}, "sequence": 11},
    {"claim_id": "k7", "claimant": "bob", "token": "agt-b", "ticket_id": "orig",
     "items": {"coat": 1}, "sequence": 12},
    {"claim_id": "k8", "claimant": "alice", "token": "own-a", "ticket_id": "repl",
     "items": {"coat": 1}, "sequence": 13},
]


class HeadlineScenarioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.case = parse_case(scenario())
        self.result = check_claims(self.case, CLAIMS)

    def test_accepted_handovers_in_timeline_order(self) -> None:
        summary = [
            (type(entry).__name__, entry.sequence,
             getattr(entry, "transfer_id", None) or getattr(entry, "claim_id"))
            for entry in self.result.accepted
        ]
        self.assertEqual(
            summary,
            [
                ("TransferOutcome", 1, "h1"),
                ("ClaimResult", 6, "k1"),
                ("ClaimResult", 7, "k2"),
                ("ClaimResult", 9, "k4"),
                ("ClaimResult", 11, "k6"),
            ],
        )
        for entry in self.result.accepted:
            self.assertEqual(entry.status, ACCEPTED)

    def test_claim_outcomes_and_reasons(self) -> None:
        outcomes = {c.claim_id: (c.status, c.reason) for c in self.result.claims}
        self.assertEqual(outcomes["k1"], ("accepted", None))
        self.assertEqual(outcomes["k2"], ("accepted", None))
        # the replacement declares 2 pieces and alice already took 1
        self.assertEqual(outcomes["k3"], ("rejected", COUNT_EXHAUSTED))
        self.assertEqual(outcomes["k4"], ("accepted", None))
        # the replacement does not list the scarf
        self.assertEqual(outcomes["k5"], ("rejected", ITEM_NOT_LISTED))
        # the original stayed valid all along, so this succeeds
        self.assertEqual(outcomes["k6"], ("accepted", None))
        # 4 coats: 1 handed over + 3 collected = rail used up
        self.assertEqual(outcomes["k7"], ("rejected", COUNT_EXHAUSTED))
        # the replacement was revoked at 10
        self.assertEqual(outcomes["k8"], ("rejected", TICKET_REVOKED))

    def test_reason_details_are_specific(self) -> None:
        k3 = next(c for c in self.result.claims if c.claim_id == "k3")
        # only 1 coat is physically free after h1/k1/k2, so the capacity
        # message is the operative one
        self.assertIn("2 requested", k3.detail)
        k5 = next(c for c in self.result.claims if c.claim_id == "k5")
        self.assertIn("does not list", k5.detail)
        k7 = next(c for c in self.result.claims if c.claim_id == "k7")
        self.assertIn("0 free piece", k7.detail)

    def test_final_inventory_ownership(self) -> None:
        ownership = self.result.ownership

        self.assertEqual(ownership["coat"]["remaining"], 0)
        self.assertEqual(ownership["coat"]["state"], STATE_EXHAUSTED)
        self.assertEqual(ownership["coat"]["holder"], "cloakroom")
        self.assertEqual(self.result.inventory["coat"].handed_over, 1)
        self.assertEqual(self.result.inventory["coat"].claimed, 3)
        self.assertEqual(self.result.inventory["coat"].claimed_by, ("alice", "bob"))
        self.assertEqual(self.result.inventory["coat"].handed_to, ("cloakroom",))

        self.assertEqual(ownership["scarf"]["remaining"], 0)
        self.assertEqual(ownership["scarf"]["state"], STATE_EXHAUSTED)

        # the camera was never touched and is still owned by the original
        self.assertEqual(ownership["camera"]["remaining"], 1)
        self.assertEqual(ownership["camera"]["state"], STATE_AVAILABLE)
        self.assertEqual(ownership["camera"]["ticket_id"], "orig")
        self.assertEqual(ownership["camera"]["ticket_kind"], "original")

    def test_revocation_released_only_the_unissued_piece(self) -> None:
        repl = self.result.tickets["repl"]
        self.assertEqual(repl.declared, 2)
        self.assertEqual(repl.claimed, 1)  # k1 only
        self.assertEqual(repl.issued, 0)   # the handover went through the original
        self.assertEqual(repl.remaining, 1)
        self.assertEqual(repl.status, "revoked")

    def test_rejected_transfer_is_recorded_without_moving_anything(self) -> None:
        h2 = next(t for t in self.result.transfers if t.transfer_id == "h2")
        self.assertFalse(h2.ok)
        self.assertEqual(h2.reason, "missing_signature")
        # only h1 moved a coat
        self.assertEqual(self.result.inventory["coat"].handed_over, 1)

    def test_overlap_is_signalled(self) -> None:
        overlaps = [m for m in self.result.mismatches
                    if m.code == "overlapping_validity" and m.item_id == "coat"]
        self.assertEqual(len(overlaps), 1)
    def test_explicit_sequences_make_outcome_order_independent(self) -> None:
        reordered = check_claims(self.case, list(reversed(CLAIMS)))
        as_decision = lambda payload: {
            c["claim_id"]: (c["status"], c["reason"]) for c in payload["claims"]
        }
        base = self.result.to_dict()
        other = reordered.to_dict()
        self.assertEqual(as_decision(base), as_decision(other))
        self.assertEqual(base["ownership"], other["ownership"])
        self.assertEqual(base["transfers"], other["transfers"])
        self.assertEqual(
            sorted((r["id"], r["code"]) for r in base["reasons"]),
            sorted((r["id"], r["code"]) for r in other["reasons"]),
        )

    def test_result_is_deterministic_and_case_is_reusable(self) -> None:
        again = check_claims(self.case, CLAIMS)
        self.assertEqual(again.to_dict(), self.result.to_dict())

    def test_json_export_contains_the_three_required_sections(self) -> None:
        payload = self.result.to_dict()
        self.assertTrue(payload["transfers"])
        self.assertTrue(payload["claims"])
        self.assertTrue(payload["reasons"])
        self.assertIn("coat", payload["ownership"])
        self.assertEqual(payload["ownership"]["camera"]["remaining"], 1)


if __name__ == "__main__":
    unittest.main()
