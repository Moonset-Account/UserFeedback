"""Shared synthetic fixtures for the claimcheck tests.

All data here is invented for the tests; nothing is read from disk or the
network.
"""

from __future__ import annotations

import copy
from typing import Any


def base_case() -> dict[str, Any]:
    """A small museum cloakroom: one original, one replacement for the coat."""

    return {
        "items": [
            {"item_id": "coat", "count": 3, "note": "three identical coats"},
            {"item_id": "umbrella"},
            {"item_id": "camera"},
        ],
        "tickets": [
            {
                "ticket_id": "orig",
                "kind": "original",
                "holder": "cloakroom",
                "covered_items": ["coat", "umbrella", "camera"],
            },
            {
                "ticket_id": "repl",
                "kind": "replacement",
                "holder": "cloakroom",
                "covered_items": ["coat"],
                "pieces": 2,
                "issued_at": 5,
            },
        ],
        "transfers": [],
        "entitlements": [
            {
                "ticket_id": "orig",
                "subject": "alice",
                "token": "tok-a",
                "role": "owner",
                "pieces": 3,
            },
            {"ticket_id": "orig", "subject": "bob", "token": "tok-b", "role": "agent"},
            {"ticket_id": "repl", "subject": "alice", "token": "tok-a", "role": "owner"},
        ],
    }


def copy_case(data: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(data)


def claim(claim_id: str, claimant: str, token: str, ticket: str,
          items: dict[str, int], sequence: int | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "claim_id": claim_id,
        "claimant": claimant,
        "token": token,
        "ticket_id": ticket,
        "items": items,
    }
    if sequence is not None:
        payload["sequence"] = sequence
    return payload


def transfer(transfer_id: str, ticket: str, items: dict[str, int], sequence: int,
             to_party: str = "clerk", accepted: bool = True,
             from_signed: bool = True, to_signed: bool = True) -> dict[str, Any]:
    return {
        "transfer_id": transfer_id,
        "from_party": "counter",
        "to_party": to_party,
        "ticket_id": ticket,
        "items": items,
        "sequence": sequence,
        "accepted": accepted,
        "from_signed": from_signed,
        "to_signed": to_signed,
    }


def shared_count_case() -> dict[str, Any]:
    """5-piece coat on the original; holder and agent act on the same ticket."""

    return {
        "items": [{"item_id": "coat", "count": 5}, {"item_id": "umbrella"}],
        "tickets": [
            {
                "ticket_id": "orig",
                "kind": "original",
                "holder": "cloakroom",
                "covered_items": ["coat", "umbrella"],
            }
        ],
        "transfers": [],
        "entitlements": [
            {"ticket_id": "orig", "subject": "alice", "token": "owner-a", "role": "owner"},
            {"ticket_id": "orig", "subject": "carol", "token": "agent-a", "role": "agent"},
        ],
    }
