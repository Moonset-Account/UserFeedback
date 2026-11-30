"""Audit output: accepted events, refusal reasons and final ownership."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from claimcheck import (
    COUNT_EXHAUSTED,
    ITEM_NOT_LISTED,
    StructureError,
    TOKEN_LIMIT_EXCEEDED,
    check_claims,
    describe_failures,
    find_mismatches,
    load_case,
    parse_case,
)

from tests.fixtures import base_case, claim, copy_case, transfer


def full_scenario() -> tuple[dict, list[dict]]:
    """Overlapping papers, interleaved claimants, a signed handover, and a
    partial refusal: everything the report has to explain."""

    data = copy_case(base_case())
    data["transfers"] = [
        transfer("t1", "orig", {"camera": 1}, 1, to_party="desk"),
        transfer("t2", "orig", {"camera": 1}, 2, to_party="desk", accepted=False),
        transfer("t3", "orig", {"coat": 1}, 3, to_party="desk", to_signed=False),
    ]
    claims = [
        claim("c1", "alice", "tok-a", "repl", {"coat": 1}, sequence=6),
        claim("c2", "bob", "tok-b", "orig", {"coat": 1}, sequence=7),
        claim("c3", "alice", "tok-a", "repl", {"coat": 2}, sequence=8),
        claim("c4", "bob", "tok-b", "orig", {"umbrella": 1}, sequence=9),
        claim("c5", "alice", "tok-a", "repl", {"camera": 1}, sequence=10),
    ]
    return data, claims


class AcceptedEventsTests(unittest.TestCase):
    def test_accepted_lists_transfers_and_claims_in_timeline_order(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        timeline = [(type(e).__name__, e.sequence) for e in result.accepted]
        self.assertEqual(
            timeline,
            [
                ("TransferOutcome", 1),
                ("ClaimResult", 6),
                ("ClaimResult", 7),
                ("ClaimResult", 9),
            ],
        )

    def test_sequence_numbers_are_monotonic(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        sequences = [e.sequence for e in result.accepted]
        self.assertEqual(sequences, sorted(sequences))


class ReasonTests(unittest.TestCase):
    def test_every_refusal_has_a_reason_and_detail(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        refusals = result.reasons()
        self.assertTrue(refusals)
        for kind, ident, code, detail in refusals:
            self.assertIn(kind, ("transfer", "claim"))
            self.assertTrue(ident)
            self.assertTrue(code)
            self.assertTrue(detail)

    def test_refusal_codes_are_the_expected_ones(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        codes = {(kind, ident): code for kind, ident, code, _ in result.reasons()}
        self.assertEqual(codes[("transfer", "t2")], "transfer_not_accepted")
        self.assertEqual(codes[("transfer", "t3")], "missing_signature")
        self.assertEqual(codes[("claim", "c3")], COUNT_EXHAUSTED)
        self.assertEqual(codes[("claim", "c5")], ITEM_NOT_LISTED)

    def test_describe_failures_names_each_refusal(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        text = describe_failures(result)
        for ident in ("t2", "t3", "c3", "c5"):
            self.assertIn(ident, text)
        self.assertNotIn("no failures", text)

    def test_describe_failures_when_all_clean(self) -> None:
        data = copy_case(base_case())
        result = check_claims(
            parse_case(data),
            [claim("c1", "alice", "tok-a", "orig", {"umbrella": 1}, sequence=1)],
        )
        self.assertEqual(describe_failures(result), "no failures")


class OwnershipTests(unittest.TestCase):
    def test_ownership_reports_ticket_holder_and_remaining(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        ownership = result.ownership
        self.assertEqual(ownership["camera"]["remaining"], 0)
        self.assertEqual(ownership["camera"]["state"], "exhausted")
        self.assertEqual(ownership["umbrella"]["remaining"], 0)
        # coat: 3 physical, 1 claimed on repl + 1 on orig; remaining 1
        self.assertEqual(ownership["coat"]["remaining"], 1)
        self.assertEqual(ownership["coat"]["holder"], "cloakroom")
        self.assertEqual(ownership["coat"]["ticket_kind"], "replacement")

    def test_to_dict_is_json_serialisable(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        payload = result.to_dict()
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        self.assertIn("ownership", payload)
        self.assertIn("reasons", payload)
        roundtrip = json.loads(text)
        self.assertEqual(roundtrip["ownership"]["coat"]["remaining"], 1)
        self.assertTrue(roundtrip["reasons"])

    def test_inventory_tracks_handed_to_and_claimed_by(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        camera = result.inventory["camera"]
        self.assertEqual(camera.handed_to, ("desk",))
        self.assertEqual(camera.claimed_by, ())
        coat = result.inventory["coat"]
        self.assertEqual(coat.claimed_by, ("alice", "bob"))

    def test_leftover_matches_inventory(self) -> None:
        data, claims = full_scenario()
        result = check_claims(parse_case(data), claims)
        for item_id, line in result.inventory.items():
            self.assertEqual(result.leftover[item_id], line.remaining)


class MismatchDetectionTests(unittest.TestCase):
    def test_overdeclared_ticket_is_flagged(self) -> None:
        data = copy_case(base_case())
        data["tickets"][1]["pieces"] = 9
        case = parse_case(data)
        codes = [(m.code, m.ticket_id) for m in find_mismatches(case)]
        self.assertIn(("overdeclared_ticket", "repl"), codes)

    def test_uncovered_item_is_an_error(self) -> None:
        data = copy_case(base_case())
        data["items"].append({"item_id": "hat"})
        case = parse_case(data)
        findings = [m for m in find_mismatches(case) if m.item_id == "hat"]
        self.assertTrue(any(m.code == "uncovered_item" and m.severity == "error"
                            for m in findings))

    def test_empty_ticket_is_flagged(self) -> None:
        data = copy_case(base_case())
        data["tickets"][1]["pieces"] = 0
        case = parse_case(data)
        codes = [m.code for m in find_mismatches(case)]
        self.assertIn("empty_ticket", codes)

    def test_clean_case_has_no_warnings_or_errors(self) -> None:
        case = parse_case(base_case())
        findings = find_mismatches(case)
        self.assertEqual(
            [m for m in findings if m.severity in ("warn", "error")],
            [],
        )


class FileLoadingTests(unittest.TestCase):
    def test_load_case_from_json_file(self) -> None:
        data = copy_case(base_case())
        data["transfers"] = [transfer("t1", "orig", {"umbrella": 1}, 1)]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "case.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            case = load_case(path)
        self.assertEqual(case.item_ids(), ["coat", "umbrella", "camera"])
        result = check_claims(case, [])
        self.assertTrue(result.transfers[0].ok)

    def test_load_case_reports_structure_error(self) -> None:
        broken = {
            "items": [{"item_id": "a"}],
            "tickets": [{"ticket_id": "r", "kind": "replacement"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(broken, handle)
            with self.assertRaises(StructureError) as ctx:
                load_case(path)
        self.assertEqual(ctx.exception.code, "replacement_without_items")


class TokenBudgetTests(unittest.TestCase):
    def test_token_budget_caps_a_single_token_on_one_ticket(self) -> None:
        # alice's token is limited to 1 piece *on the original*; the ticket
        # itself holds 3 coats, and the replacement has its own token entry
        data = copy_case(base_case())
        for rule in data["entitlements"]:
            if rule["ticket_id"] == "orig" and rule["subject"] == "alice":
                rule["pieces"] = 1
        case = parse_case(data)
        result = check_claims(
            case,
            [
                claim("c1", "alice", "tok-a", "orig", {"coat": 2}, sequence=6),
                claim("c2", "bob", "tok-b", "orig", {"coat": 1}, sequence=7),
            ],
        )
        self.assertEqual(result.claims[0].reason, TOKEN_LIMIT_EXCEEDED)
        self.assertTrue(result.claims[1].ok)
        self.assertEqual(result.leftover["coat"], 2)

    def test_budget_is_per_ticket_so_the_other_paper_is_unaffected(self) -> None:
        # the original budget of 1 does not restrict alice's replacement token
        data = copy_case(base_case())
        for rule in data["entitlements"]:
            if rule["ticket_id"] == "orig" and rule["subject"] == "alice":
                rule["pieces"] = 1
        case = parse_case(data)
        result = check_claims(
            case,
            [claim("c1", "alice", "tok-a", "repl", {"coat": 2}, sequence=6)],
        )
        self.assertTrue(result.claims[0].ok)


if __name__ == "__main__":
    unittest.main()
