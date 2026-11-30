"""Structural validation: malformed metadata must be refused, not guessed."""

from __future__ import annotations

import unittest

from claimcheck import StructureError, Ticket, parse_case, status_at

from tests.fixtures import base_case, copy_case


class ParseValidCaseTests(unittest.TestCase):
    def test_minimal_case_builds(self) -> None:
        case = parse_case(base_case())
        self.assertEqual(case.item_ids(), ["coat", "umbrella", "camera"])
        self.assertEqual(case.ticket_ids(), ["orig", "repl"])
        self.assertEqual(case.claimant_ids(), ["alice", "bob"])
        self.assertEqual(case.item("coat").capacity, 3)
        self.assertEqual(case.item("umbrella").capacity, 1)

    def test_replacement_must_list_items(self) -> None:
        data = copy_case(base_case())
        data["tickets"][1].pop("covered_items")
        with self.assertRaises(StructureError) as ctx:
            parse_case(data)
        self.assertEqual(ctx.exception.code, "replacement_without_items")

    def test_original_without_list_covers_everything(self) -> None:
        data = {
            "items": [{"item_id": "a"}, {"item_id": "b"}],
            "tickets": [{"ticket_id": "o", "kind": "original"}],
            "transfers": [],
            "entitlements": [{"ticket_id": "o", "subject": "x", "token": "t"}],
        }
        case = parse_case(data)
        self.assertEqual(case.ticket("o").covered_items, ("a", "b"))

    def test_pieces_default_to_covered_capacity(self) -> None:
        data = copy_case(base_case())
        del data["tickets"][1]["pieces"]
        case = parse_case(data)
        # repl lists only "coat", capacity 3
        self.assertEqual(case.ticket("repl").pieces, 3)

    def test_items_accept_plain_id_list(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [{
            "transfer_id": "t",
            "from_party": "counter",
            "to_party": "clerk",
            "ticket_id": "orig",
            "items": ["umbrella"],
            "sequence": 1,
        }]
        case = parse_case(data)
        self.assertEqual(case.transfers[0].items, (("umbrella", 1),))


class StructuralRefusalTests(unittest.TestCase):
    def assert_code(self, data, code: str) -> None:
        with self.assertRaises(StructureError) as ctx:
            parse_case(data)
        self.assertEqual(ctx.exception.code, code)

    def test_duplicate_item_id(self) -> None:
        data = copy_case(base_case())
        data["items"].append({"item_id": "coat"})
        self.assert_code(data, "duplicate_id")

    def test_duplicate_ticket_id(self) -> None:
        data = copy_case(base_case())
        data["tickets"].append(copy_case(base_case())["tickets"][0])
        self.assert_code(data, "duplicate_id")

    def test_unknown_item_on_ticket(self) -> None:
        data = copy_case(base_case())
        data["tickets"][0]["covered_items"].append("ghost")
        self.assert_code(data, "unknown_item")

    def test_unknown_ticket_in_transfer(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [{
            "transfer_id": "t",
            "from_party": "counter",
            "to_party": "clerk",
            "ticket_id": "nope",
            "items": {"coat": 1},
            "sequence": 1,
        }]
        self.assert_code(data, "broken_reference")

    def test_entitlement_unknown_ticket(self) -> None:
        data = copy_case(base_case())
        data["entitlements"].append(
            {"ticket_id": "nope", "subject": "dave", "token": "tok-d"}
        )
        self.assert_code(data, "broken_reference")

    def test_invalid_kind(self) -> None:
        data = copy_case(base_case())
        data["tickets"][0]["kind"] = "voucher"
        self.assert_code(data, "invalid_kind")

    def test_invalid_status(self) -> None:
        data = copy_case(base_case())
        data["tickets"][0]["status"] = "cancelled"
        self.assert_code(data, "invalid_status")

    def test_invalid_role(self) -> None:
        data = copy_case(base_case())
        data["entitlements"][0]["role"] = "courier"
        self.assert_code(data, "invalid_role")

    def test_zero_item_count_rejected(self) -> None:
        data = copy_case(base_case())
        data["items"][0]["count"] = 0
        self.assert_code(data, "invalid_count")

    def test_boolean_count_rejected(self) -> None:
        data = copy_case(base_case())
        data["items"][0]["count"] = True
        self.assert_code(data, "invalid_count")

    def test_duplicate_entitlement(self) -> None:
        data = copy_case(base_case())
        data["entitlements"].append(copy_case(base_case())["entitlements"][0])
        self.assert_code(data, "duplicate_authorization")

    def test_conflicting_token_limits(self) -> None:
        # the same token is recorded for one ticket with two different budgets;
        # a token is one pool, so its limit must be unambiguous
        data = copy_case(base_case())
        data["entitlements"].append(
            {"ticket_id": "orig", "subject": "alice", "token": "tok-a",
             "role": "agent", "pieces": 1}
        )
        self.assert_code(data, "duplicate_authorization")

        data = copy_case(base_case())
        data["entitlements"].append(
            {"ticket_id": "orig", "subject": "dave", "token": "tok-a", "pieces": 1}
        )
        self.assert_code(data, "conflicting_token_limit")

    def test_negative_sequence_rejected(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [{
            "transfer_id": "t",
            "from_party": "counter",
            "to_party": "clerk",
            "ticket_id": "orig",
            "items": {"coat": 1},
            "sequence": -1,
        }]
        self.assert_code(data, "invalid_sequence")

    def test_pieces_zero_allowed(self) -> None:
        data = copy_case(base_case())
        data["tickets"][1]["pieces"] = 0
        case = parse_case(data)
        self.assertEqual(case.ticket("repl").pieces, 0)

    def test_superseded_without_status_rejected(self) -> None:
        data = copy_case(base_case())
        data["tickets"][0]["superseded_by"] = "repl"
        self.assert_code(data, "invalid_timeline")

    def test_self_supersession_rejected(self) -> None:
        data = copy_case(base_case())
        data["tickets"][0]["status"] = "superseded"
        data["tickets"][0]["superseded_by"] = "orig"
        self.assert_code(data, "superseded_cycle")

    def test_supersession_cycle_rejected(self) -> None:
        data = copy_case(base_case())
        data["tickets"] = [
            {"ticket_id": "a", "kind": "original", "status": "superseded",
             "superseded_by": "b"},
            {"ticket_id": "b", "kind": "replacement", "covered_items": ["coat"],
             "status": "superseded", "superseded_by": "a"},
        ]
        # b is a replacement that supersedes a; a points back at b
        data["tickets"][1]["covered_items"] = ["coat"]
        self.assert_code(data, "superseded_cycle")

    def test_revoked_at_without_revoked_status(self) -> None:
        data = copy_case(base_case())
        data["tickets"][1]["revoked_at"] = 4
        self.assert_code(data, "invalid_timeline")

    def test_issued_after_revoked_rejected(self) -> None:
        data = copy_case(base_case())
        data["tickets"][1]["status"] = "revoked"
        data["tickets"][1]["issued_at"] = 6
        data["tickets"][1]["revoked_at"] = 5
        self.assert_code(data, "invalid_timeline")

    def test_corrupt_case_is_not_mapping(self) -> None:
        with self.assertRaises(StructureError) as ctx:
            parse_case([])  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.code, "corrupt_record")

    def test_missing_ticket_id(self) -> None:
        data = copy_case(base_case())
        del data["tickets"][0]["ticket_id"]
        self.assert_code(data, "missing_field")

    def test_transfer_without_items_field(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [{
            "transfer_id": "t",
            "from_party": "counter",
            "to_party": "clerk",
            "ticket_id": "orig",
            "sequence": 1,
        }]
        self.assert_code(data, "missing_field")


class StatusTimelineTests(unittest.TestCase):
    def test_declared_status_from_start_without_timestamp(self) -> None:
        ticket = Ticket("t", "original", 1, ("a",), status="revoked")
        self.assertEqual(status_at(ticket, 0), "revoked")
        self.assertEqual(status_at(ticket, 100), "revoked")

    def test_timestamped_status(self) -> None:
        ticket = Ticket("t", "original", 1, ("a",), status="revoked", revoked_at=7)
        self.assertEqual(status_at(ticket, 6), "active")
        self.assertEqual(status_at(ticket, 7), "revoked")

    def test_issued_at_delays_activation(self) -> None:
        ticket = Ticket("t", "replacement", 1, ("a",), issued_at=4)
        self.assertEqual(status_at(ticket, 3), "not_issued")
        self.assertEqual(status_at(ticket, 4), "active")


if __name__ == "__main__":
    unittest.main()
