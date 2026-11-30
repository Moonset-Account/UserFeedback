"""The interleaving cases the brief calls out explicitly.

* two tickets validly overlapping on one item;
* two claimants taking pieces in an interleaved order;
* a holder and an agent drawing on one shared remaining count;
* a partial claim followed by revocation, which only releases the pieces that
  were never issued.
"""

from __future__ import annotations

import unittest

from claimcheck import (
    COUNT_EXHAUSTED,
    STATE_AVAILABLE,
    STATE_EXHAUSTED,
    STATE_SEALED,
    STATUS_ACTIVE,
    STATUS_REVOKED,
    check_claims,
    effective_status,
    parse_case,
)

from tests.fixtures import claim, transfer


def overlapping_case() -> dict:
    """coat x4; original and replacement both validly list it; replacement
    declares only 2 pieces.  Alice holds the original, Bob its agent; the
    replacement belongs to Alice alone."""

    return {
        "items": [{"item_id": "coat", "count": 4}, {"item_id": "scarf"}],
        "tickets": [
            {"ticket_id": "orig", "kind": "original", "holder": "cloakroom",
             "covered_items": ["coat", "scarf"]},
            {"ticket_id": "repl", "kind": "replacement", "holder": "cloakroom",
             "covered_items": ["coat"], "pieces": 2, "issued_at": 1},
        ],
        "transfers": [],
        "entitlements": [
            {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
            {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
            {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"},
        ],
    }


class OverlappingValidityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.case = parse_case(overlapping_case())

    def test_overlap_is_reported_not_refused(self) -> None:
        result = check_claims(self.case, [])
        overlaps = [m for m in result.mismatches if m.code == "overlapping_validity"]
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0].item_id, "coat")
        self.assertEqual(overlaps[0].severity, "info")

    def test_both_papers_can_issue_until_capacity_runs_out(self) -> None:
        result = check_claims(
            self.case,
            [
                claim("c1", "alice", "own-a", "repl", {"coat": 1}, sequence=2),
                claim("c2", "bob", "agt-b", "orig", {"coat": 1}, sequence=3),
                claim("c3", "alice", "own-a", "orig", {"coat": 1}, sequence=4),
                claim("c4", "bob", "agt-b", "orig", {"coat": 1}, sequence=5),
                claim("c5", "alice", "own-a", "orig", {"coat": 1}, sequence=6),
            ],
        )
        self.assertEqual([c.status for c in result.claims],
                         ["accepted"] * 4 + ["rejected"])
        self.assertEqual(result.claims[-1].reason, COUNT_EXHAUSTED)
        self.assertEqual(result.leftover["coat"], 0)
        self.assertEqual(result.inventory["coat"].state, STATE_EXHAUSTED)
        self.assertEqual(result.inventory["coat"].claimed_by, ("alice", "bob"))

    def test_replacement_declared_pieces_stop_it_independently(self) -> None:
        # replacement declares 2, so a third claim through it is refused even
        # though the item still has capacity
        result = check_claims(
            self.case,
            [
                claim("c1", "alice", "own-a", "repl", {"coat": 2}, sequence=2),
                claim("c2", "alice", "own-a", "repl", {"coat": 1}, sequence=3),
            ],
        )
        self.assertTrue(result.claims[0].ok)
        self.assertFalse(result.claims[1].ok)
        self.assertEqual(result.claims[1].reason, COUNT_EXHAUSTED)
        self.assertIn("declared 2", result.claims[1].detail)
        self.assertEqual(result.leftover["coat"], 2)

    def test_original_remains_valid_for_unlisted_item(self) -> None:
        result = check_claims(
            self.case,
            [claim("c1", "bob", "agt-b", "orig", {"scarf": 1}, sequence=2)],
        )
        self.assertTrue(result.claims[0].ok)


class InterleavedClaimantsTests(unittest.TestCase):
    def test_interleaved_owner_and_agent_share_one_pool(self) -> None:
        # one 3-piece coat, one ticket, one shared remaining count
        case = parse_case({
            "items": [{"item_id": "coat", "count": 3}],
            "tickets": [{"ticket_id": "orig", "kind": "original",
                         "holder": "cloakroom", "covered_items": ["coat"]}],
            "transfers": [],
            "entitlements": [
                {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
                {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
            ],
        })
        result = check_claims(
            case,
            [
                claim("c1", "alice", "own-a", "orig", {"coat": 1}, sequence=1),
                claim("c2", "bob", "agt-b", "orig", {"coat": 2}, sequence=2),
                claim("c3", "alice", "own-a", "orig", {"coat": 1}, sequence=3),
            ],
        )
        self.assertEqual([c.status for c in result.claims],
                         ["accepted", "accepted", "rejected"])
        self.assertEqual(result.claims[2].reason, COUNT_EXHAUSTED)
        self.assertEqual(result.claims[1].remaining, (("coat", 0),))
        self.assertEqual(result.leftover["coat"], 0)

    def test_interleaved_exact_boundary_succeeds(self) -> None:
        case = parse_case({
            "items": [{"item_id": "coat", "count": 3}],
            "tickets": [{"ticket_id": "orig", "kind": "original",
                         "holder": "cloakroom", "covered_items": ["coat"]}],
            "transfers": [],
            "entitlements": [
                {"ticket_id": "orig", "subject": "alice", "token": "own-a",
                 "role": "owner", "pieces": 2},
                {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
            ],
        })
        result = check_claims(
            case,
            [
                claim("c1", "alice", "own-a", "orig", {"coat": 2}, sequence=1),
                claim("c2", "bob", "agt-b", "orig", {"coat": 1}, sequence=2),
            ],
        )
        self.assertTrue(all(c.ok for c in result.claims))
        self.assertEqual(result.leftover["coat"], 0)


def partial_then_revoked_case() -> dict:
    """Partial collection, then the replacement is revoked.

    coat x5.  The original holds all items but is superseded for the coat by a
    replacement issued at 1 and revoked at 10.  The replacement declares 4
    pieces.  Before revocation:
      * transfer t1 (seq 2) hands 1 coat out through the replacement
      * alice collects 1 coat through the replacement (seq 3)
    So 2 of the replacement's 4 declared pieces were issued; 2 were never
    issued and return to the original's pool when it is revoked.  The 2 pieces
    already out (1 transferred, 1 collected) are never clawed back.
    """

    return {
        "items": [{"item_id": "coat", "count": 5}, {"item_id": "camera"}],
        "tickets": [
            {"ticket_id": "orig", "kind": "original", "holder": "cloakroom",
             "covered_items": ["coat", "camera"],
             "status": "superseded", "superseded_by": "repl", "superseded_at": 1},
            {"ticket_id": "repl", "kind": "replacement", "holder": "cloakroom",
             "covered_items": ["coat"], "pieces": 4,
             "issued_at": 1, "status": "revoked", "revoked_at": 10},
        ],
        "transfers": [
            transfer("t1", "repl", {"coat": 1}, 2),
        ],
        "entitlements": [
            {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
            {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
            {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"},
        ],
    }


class PartialRevocationTests(unittest.TestCase):
    def test_replacement_blocks_original_while_active(self) -> None:
        case = parse_case(partial_then_revoked_case())
        result = check_claims(
            case,
            [claim("c0", "alice", "own-a", "orig", {"coat": 1}, sequence=5)],
        )
        self.assertFalse(result.claims[0].ok)
        self.assertEqual(result.claims[0].reason, "ticket_superseded")

    def test_original_keeps_its_other_items_while_superseded(self) -> None:
        # supersession is scoped to the replacement's items; the camera is not
        # listed on the replacement, so the original still owns it
        case = parse_case(partial_then_revoked_case())
        self.assertEqual(effective_status(case, "orig", "camera", 5), STATUS_ACTIVE)
        self.assertEqual(effective_status(case, "orig", "coat", 5), "superseded")
        result = check_claims(
            case,
            [claim("c1", "alice", "own-a", "orig", {"camera": 1}, sequence=5)],
        )
        self.assertTrue(result.claims[0].ok)

    def test_partial_claims_then_revocation_releases_only_unissued(self) -> None:
        case = parse_case(partial_then_revoked_case())
        result = check_claims(
            case,
            [
                claim("c1", "alice", "own-a", "repl", {"coat": 1}, sequence=3),
                claim("c2", "alice", "own-a", "repl", {"coat": 1}, sequence=4),
                # revoked at 10, so this is refused
                claim("c3", "alice", "own-a", "repl", {"coat": 1}, sequence=11),
                # the original is back in force and has capacity left
                claim("c4", "bob", "agt-b", "orig", {"coat": 1}, sequence=12),
                claim("c5", "bob", "agt-b", "orig", {"coat": 3}, sequence=13),
            ],
        )
        statuses = [c.status for c in result.claims]
        self.assertEqual(statuses, ["accepted", "accepted", "rejected", "accepted", "rejected"])
        self.assertEqual(result.claims[2].reason, "ticket_revoked")

        # physical arithmetic: 5 coats, 1 transferred, 2 claimed before
        # revocation, 1 claimed after -> 1 left; a further claim of 3 fails
        self.assertEqual(result.leftover["coat"], 1)
        self.assertEqual(result.claims[4].reason, COUNT_EXHAUSTED)

        # the revoked replacement issued 2 of its 4 declared pieces
        repl = result.tickets["repl"]
        self.assertEqual(repl.status, STATUS_REVOKED)
        self.assertEqual(repl.issued, 1)
        self.assertEqual(repl.claimed, 2)
        self.assertEqual(repl.remaining, 1)

    def test_revocation_restores_original_ticket_status(self) -> None:
        case = parse_case(partial_then_revoked_case())
        before = effective_status(case, "orig", "coat", 9)
        after = effective_status(case, "orig", "coat", 11)
        self.assertEqual(before, "superseded")
        self.assertEqual(after, STATUS_ACTIVE)

    def test_revoked_ticket_cannot_issue_but_collected_stays_collected(self) -> None:
        case = parse_case(partial_then_revoked_case())
        result = check_claims(
            case,
            [claim("c1", "alice", "own-a", "repl", {"coat": 2}, sequence=3)],
        )
        self.assertTrue(result.claims[0].ok)
        self.assertEqual(result.inventory["coat"].claimed, 2)
        # revocation does not claw back collected pieces
        self.assertEqual(result.inventory["coat"].remaining, 2)

    def test_final_ownership_after_revocation_is_original(self) -> None:
        case = parse_case(partial_then_revoked_case())
        result = check_claims(case, [])
        coat = result.inventory["coat"]
        self.assertEqual(coat.ticket_id, "orig")
        self.assertEqual(coat.ticket_kind, "original")
        self.assertEqual(coat.state, STATE_AVAILABLE)
        self.assertEqual(coat.remaining, 4)  # 5 minus the 1 transferred

    def test_sealed_when_original_also_revoked(self) -> None:
        data = partial_then_revoked_case()
        data["tickets"][0]["status"] = "revoked"
        data["tickets"][0].pop("superseded_by")
        data["tickets"][0].pop("superseded_at")
        case = parse_case(data)
        result = check_claims(case, [])
        self.assertEqual(result.inventory["coat"].state, STATE_SEALED)
        self.assertEqual(result.inventory["coat"].ticket_id, None)
        self.assertTrue(any(m.code == "sealed_remainder" for m in result.mismatches))


class AgentSharedPoolWithReplacementTests(unittest.TestCase):
    def test_agent_shares_pool_across_superseding_paper(self) -> None:
        """Replacement supersedes the original on the coat; the agent's token
        is on the original, so it can only claim the unlisted scarf until the
        replacement is revoked - at which point it shares the original's
        remainder with the holder."""

        data = {
            "items": [{"item_id": "coat", "count": 4}, {"item_id": "scarf"}],
            "tickets": [
                {"ticket_id": "orig", "kind": "original", "holder": "cloakroom",
                 "covered_items": ["coat", "scarf"],
                 "status": "superseded", "superseded_by": "repl", "superseded_at": 5},
                {"ticket_id": "repl", "kind": "replacement", "holder": "cloakroom",
                 "covered_items": ["coat"], "pieces": 2,
                 "issued_at": 5, "status": "revoked", "revoked_at": 20},
            ],
            "transfers": [],
            "entitlements": [
                {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
                {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
                {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"},
            ],
        }
        case = parse_case(data)
        result = check_claims(
            case,
            [
                claim("c1", "bob", "agt-b", "orig", {"coat": 1}, sequence=6),
                claim("c2", "alice", "own-a", "repl", {"coat": 2}, sequence=7),
                claim("c3", "alice", "own-a", "repl", {"coat": 1}, sequence=8),
                claim("c4", "bob", "agt-b", "orig", {"coat": 1}, sequence=21),
                claim("c5", "bob", "agt-b", "orig", {"coat": 2}, sequence=22),
            ],
        )
        self.assertEqual(result.claims[0].reason, "ticket_superseded")
        self.assertTrue(result.claims[1].ok)
        self.assertEqual(result.claims[2].reason, COUNT_EXHAUSTED)
        self.assertTrue(result.claims[3].ok)
        self.assertEqual(result.claims[4].reason, COUNT_EXHAUSTED)
        self.assertEqual(result.leftover["coat"], 1)
        self.assertEqual(result.inventory["coat"].claimed_by, ("alice", "bob"))
        self.assertEqual(result.inventory["coat"].ticket_id, "orig")


if __name__ == "__main__":
    unittest.main()
