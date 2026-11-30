"""A complete, illustrative case for the CLI and the README.

Synthetic data only.  Timeline: signed handover, replacement issued, holder and
agent interleave claims, replacement partially collected then revoked, the
original resumes for the remainder.
"""

from __future__ import annotations

CASE = {
    "items": [
        {"item_id": "coat", "count": 4, "note": "four identical exhibition coats"},
        {"item_id": "scarf", "count": 1},
        {"item_id": "camera"},
    ],
    "tickets": [
        {
            "ticket_id": "orig",
            "kind": "original",
            "holder": "cloakroom",
            "covered_items": ["coat", "scarf", "camera"],
        },
        {
            "ticket_id": "repl",
            "kind": "replacement",
            "holder": "cloakroom",
            "covered_items": ["coat"],
            "pieces": 3,
            "issued_at": 5,
            "status": "revoked",
            "revoked_at": 10,
        },
    ],
    "transfers": [
        {
            "transfer_id": "h1",
            "from_party": "counter",
            "to_party": "cloakroom",
            "ticket_id": "orig",
            "items": {"coat": 1},
            "sequence": 1,
            "accepted": True,
            "from_signed": True,
            "to_signed": True,
        },
        {
            "transfer_id": "h2",
            "from_party": "counter",
            "to_party": "cloakroom",
            "ticket_id": "orig",
            "items": {"scarf": 1},
            "sequence": 2,
            "accepted": True,
            "from_signed": True,
            "to_signed": False,
        },
    ],
    "entitlements": [
        {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
        {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
        {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"},
    ],
    "claims": [
        {"claim_id": "k1", "claimant": "alice", "token": "own-a",
         "ticket_id": "repl", "items": {"coat": 1}, "sequence": 6},
        {"claim_id": "k2", "claimant": "bob", "token": "agt-b",
         "ticket_id": "orig", "items": {"coat": 1}, "sequence": 7},
        {"claim_id": "k3", "claimant": "alice", "token": "own-a",
         "ticket_id": "repl", "items": {"coat": 2}, "sequence": 8},
        {"claim_id": "k4", "claimant": "bob", "token": "agt-b",
         "ticket_id": "orig", "items": {"scarf": 1}, "sequence": 9},
        {"claim_id": "k5", "claimant": "alice", "token": "own-a",
         "ticket_id": "repl", "items": {"scarf": 1}, "sequence": 9},
        {"claim_id": "k6", "claimant": "alice", "token": "own-a",
         "ticket_id": "repl", "items": {"coat": 1}, "sequence": 11},
        {"claim_id": "k7", "claimant": "bob", "token": "agt-b",
         "ticket_id": "orig", "items": {"coat": 1}, "sequence": 12},
    ],
}
