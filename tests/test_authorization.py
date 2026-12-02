"""Core authorization, exact recovery, negative coefficients, and remix tests."""

import unittest
from fractions import Fraction

from mixing_authorization import (
    authorize_mix,
    check_remix_safety,
    is_in_row_space,
)
from mixing_authorization.rational_linalg import solve_row_combination


def reconstruct(matrix, coefficients):
    return tuple(
        sum(coefficients[i] * matrix[i][j] for i in range(len(matrix)))
        for j in range(len(matrix[0]))
    )


class AuthorizationCoreTests(unittest.TestCase):
    allowed = (
        (1, 1, 0),  # licensed chorus A + B
        (0, 0, 1),  # separately licensed solo C
    )
    device = (
        (1, 1, 0),
        (0, 1, 1),
        (1, 0, 1),
    )

    def test_normal_mixed_permissions_recover_exact_requests(self):
        requests = [
            {"id": "chorus_ab", "combination": (1, 1, 0)},
            {"id": "solo_c", "combination": (0, 0, 1)},
            {"id": "licensed_negative_mix", "combination": (2, 2, -3)},
            {"id": "duet_ac_unlicensed", "combination": (1, 0, 1)},
            {"id": "solo_a_unlicensed", "combination": (1, 0, 0)},
        ]
        report = authorize_mix(
            self.device,
            self.allowed,
            requests,
            sample_count=4,
        )

        self.assertTrue(report.compliant)
        self.assertEqual(
            report.published_request_ids,
            ("chorus_ab", "solo_c", "licensed_negative_mix"),
        )
        self.assertEqual(
            report.blocked_request_ids,
            ("duet_ac_unlicensed", "solo_a_unlicensed"),
        )

        plan = report.publication_plan()
        self.assertEqual(
            {item["request_id"] for item in plan["exact_recoverable"]},
            {request["id"] for request in requests},
        )
        self.assertEqual(
            {item["request_id"] for item in plan["published_channels"]},
            set(report.published_request_ids),
        )
        self.assertEqual(
            {item["request_id"] for item in plan["permission_denied_requests"]},
            {"duet_ac_unlicensed", "solo_a_unlicensed"},
        )
        self.assertEqual(plan["unrecoverable_requests"], [])
        self.assertTrue(plan["remix_safety"]["safe"])

        chorus = report.verdict("chorus_ab")
        self.assertTrue(chorus.exact_recoverable)
        self.assertTrue(chorus.authorized)
        self.assertEqual(chorus.mix_coefficients, (1, 0, 0))
        self.assertEqual(reconstruct(self.device, chorus.mix_coefficients), (1, 1, 0))

        solo_c = report.verdict("solo_c")
        self.assertEqual(
            solo_c.mix_coefficients,
            (Fraction(-1, 2), Fraction(1, 2), Fraction(1, 2)),
        )
        self.assertEqual(reconstruct(self.device, solo_c.mix_coefficients), (0, 0, 1))

        negative = report.verdict("licensed_negative_mix")
        self.assertTrue(negative.publishable)
        self.assertEqual(reconstruct(self.device, negative.mix_coefficients), (2, 2, -3))
        # It is 2 * chorus permission row - 3 * solo-C permission row.
        self.assertEqual(
            solve_row_combination(self.allowed, (2, 2, -3)),
            (Fraction(2), Fraction(-3)),
        )

    def test_recoverable_but_unauthorized_request_keeps_permission_basis(self):
        report = authorize_mix(
            self.device,
            self.allowed,
            [{"id": "solo_a", "combination": (1, 0, 0)}],
        )
        verdict = report.verdict("solo_a")

        self.assertTrue(verdict.exact_recoverable)
        self.assertFalse(verdict.authorized)
        self.assertFalse(verdict.publishable)
        self.assertEqual(
            verdict.mix_coefficients,
            (Fraction(1, 2), Fraction(-1, 2), Fraction(1, 2)),
        )
        self.assertEqual(
            reconstruct(self.device, verdict.mix_coefficients),
            (1, 0, 0),
        )
        self.assertEqual(len(verdict.permission_evidence), 1)

        evidence = verdict.permission_evidence[0]
        self.assertEqual(evidence.space_id, "allowed-combinations:global")
        self.assertEqual(evidence.basis, ((Fraction(-1), Fraction(1), Fraction(0)),))
        self.assertEqual(evidence.witness, (Fraction(-1), Fraction(1), Fraction(0)))
        self.assertEqual(evidence.pairing, Fraction(-1))
        self.assertTrue(any("outside" in reason for reason in verdict.reasons))

    def test_unrecoverable_request_returns_device_row_space_basis(self):
        # Device row space equals the licensed span here.  e0 is outside it.
        matrix = ((1, 1, 0), (0, 0, 1))
        allowed = ((1, 1, 0), (0, 0, 1))
        report = authorize_mix(
            matrix,
            allowed,
            [{"id": "unrecorded_solo_a", "combination": (1, 0, 0)}],
        )
        verdict = report.verdict("unrecorded_solo_a")

        self.assertFalse(verdict.exact_recoverable)
        self.assertFalse(verdict.publishable)
        self.assertIsNone(verdict.mix_coefficients)
        self.assertEqual(len(verdict.recovery_evidence), 1)

        evidence = verdict.recovery_evidence[0]
        self.assertEqual(evidence.space_id, "device-rows:device")
        self.assertEqual(evidence.basis, ((Fraction(-1), Fraction(1), Fraction(0)),))
        self.assertEqual(evidence.witness, (Fraction(-1), Fraction(1), Fraction(0)))
        self.assertEqual(evidence.pairing, Fraction(-1))

    def test_same_device_row_can_serve_several_requests_with_negative_coeffs(self):
        shared_row = ((1, 1, 1),)
        allowed = ((1, 1, 1),)
        report = authorize_mix(
            shared_row,
            allowed,
            [
                {"id": "up", "combination": (2, 2, 2)},
                {"id": "down", "combination": (-3, -3, -3)},
            ],
        )

        self.assertEqual(report.published_request_ids, ("up", "down"))
        self.assertEqual(report.verdict("up").mix_coefficients, (2,))
        self.assertEqual(report.verdict("down").mix_coefficients, (-3,))
        self.assertEqual(
            reconstruct(shared_row, report.verdict("down").mix_coefficients),
            (-3, -3, -3),
        )

    def test_every_external_remix_of_published_channels_stays_licensed(self):
        published = [
            ("chorus", (1, 1, 0)),
            ("solo_c", (0, 0, 1)),
        ]
        safety = check_remix_safety(published, self.allowed)
        self.assertTrue(safety.safe)
        self.assertEqual(safety.channel_ids, ("chorus", "solo_c"))
        self.assertEqual(
            safety.published_span_basis,
            ((Fraction(1), Fraction(1), Fraction(0)), (Fraction(0), Fraction(0), Fraction(1))),
        )

        # Arbitrary rational external remixes, including negative weights.
        remixes = [
            (Fraction(2, 3), Fraction(-5, 2)),
            (Fraction(-7), Fraction(11)),
            (Fraction(1, 10), Fraction(0)),
        ]
        for alpha, beta in remixes:
            mixed = (
                alpha * 1 + beta * 0,
                alpha * 1 + beta * 0,
                alpha * 0 + beta * 1,
            )
            self.assertTrue(is_in_row_space(mixed, self.allowed), mixed)

        unsafe = check_remix_safety([("rogue", (1, 0, 0))], self.allowed)
        self.assertFalse(unsafe.safe)
        self.assertEqual(len(unsafe.violations), 1)
        self.assertEqual(unsafe.violations[0].channel_id, "rogue")
        self.assertIsNotNone(unsafe.violations[0].witness)

    def test_report_json_contains_exact_string_coefficients(self):
        report = authorize_mix(
            ((1, 0), (0, 1)),
            ((1, -1),),
            [{"id": "sub", "combination": (1, -1)}],
        )
        data = report.to_data()
        self.assertEqual(data["published_request_ids"], ["sub"])
        plan = data["publication_plan"]["published_channels"][0]
        self.assertEqual(plan["mix_coefficients"], ["1", "-1"])
        json_text = report.to_json()
        self.assertIn('"1/2"', authorize_mix(
            ((2, 0), (0, 2)),
            ((1, 0), (0, 1)),
            [{"id": "half", "combination": (1, 0)}],
        ).to_json())


if __name__ == "__main__":
    unittest.main()
