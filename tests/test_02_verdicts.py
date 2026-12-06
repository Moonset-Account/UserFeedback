"""Checkpoint three-way classification: match / mismatch / insufficient.

Also covers verdict priority (explicit mismatch wins over a coexisting gap)
and per-claim detail retention.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boot_measure import Verdict, verify_boot  # noqa: E402
from _helpers import extend, h, zero_register  # noqa: E402

A = "sha256"
B = "sha1"


def two_bank_chain():
    """One good event with payload shared by both banks; returns state."""
    za, zb = zero_register(A), zero_register(B)
    payload = b"shared-payload"
    ra = extend(A, za, h(A, payload))
    rb = extend(B, zb, h(B, payload))
    event = {
        "id": "e1",
        "kind": "normal",
        "register": "pcr0",
        "libraries": [A, B],
        "payload": payload.hex(),
    }
    return za, zb, ra, rb, event


def boot_with_checkpoints(checkpoints, events=None, initial=None):
    za, zb, ra, rb, default_event = two_bank_chain()
    return {
        "boot_id": "verdicts",
        "libraries": {A: A, B: B},
        "initial": initial or {f"{A}:pcr0": za.hex(), f"{B}:pcr0": zb.hex()},
        "events": events if events is not None else [default_event],
        "checkpoints": checkpoints,
    }


class VerdictClassificationTests(unittest.TestCase):
    def test_match_when_all_claims_equal_replay(self):
        _, _, ra, rb, _ = two_bank_chain()
        boot = boot_with_checkpoints([
            {"id": "cp-ok", "after": 1, "signed": True,
             "values": {f"{A}:pcr0": ra.hex(), f"{B}:pcr0": rb.hex()}},
        ])
        report = verify_boot(boot)
        cp = report.checkpoint_results[0]
        self.assertEqual(cp.verdict, Verdict.MATCH)
        self.assertEqual(cp.verdict_zh, "匹配")
        self.assertTrue(cp.signed)
        self.assertEqual({c.status for c in cp.claims}, {Verdict.MATCH})

    def test_explicit_mismatch_on_corrupt_claim(self):
        _, _, ra, rb, _ = two_bank_chain()
        wrong = bytearray.fromhex(ra.hex())
        wrong[-1] ^= 0xFF
        boot = boot_with_checkpoints([
            {"id": "cp-bad", "after": 1, "signed": True,
             "values": {f"{A}:pcr0": bytes(wrong).hex(), f"{B}:pcr0": rb.hex()}},
        ])
        report = verify_boot(boot)
        cp = report.checkpoint_results[0]
        self.assertEqual(cp.verdict, Verdict.MISMATCH)
        self.assertEqual(cp.verdict_zh, "明确不符")
        by_coord = {c.coordinate: c for c in cp.claims}
        self.assertEqual(by_coord[f"{A}:pcr0"].status, Verdict.MISMATCH)
        self.assertEqual(by_coord[f"{A}:pcr0"].computed, ra.hex())
        self.assertEqual(by_coord[f"{A}:pcr0"].expected, bytes(wrong).hex())
        self.assertEqual(by_coord[f"{B}:pcr0"].status, Verdict.MATCH)
        self.assertEqual(report.summary["verdict_counts"][Verdict.MISMATCH], 1)

    def test_mismatch_caused_by_tampered_event_payload(self):
        """Checkpoint matches the honest chain; the uploaded event differs."""
        za, zb, ra, rb, honest_event = two_bank_chain()
        tampered = dict(honest_event)
        tampered["payload"] = b"shared-PAYLOAD".hex()  # different bytes
        boot = boot_with_checkpoints(
            [{"id": "cp", "after": 1, "signed": True,
              "values": {f"{A}:pcr0": ra.hex(), f"{B}:pcr0": rb.hex()}}],
            events=[tampered],
        )
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map()["cp"], Verdict.MISMATCH)

    def test_insufficient_when_one_bank_lacks_algorithm_digest(self):
        za, zb, ra, _, good_event = two_bank_chain()
        # Second event retains only the sha256 digest, no payload.
        deficient = {
            "id": "e2",
            "kind": "normal",
            "register": "pcr0",
            "libraries": [A, B],
            "digests": {A: h(A, b"only-sha256-material").hex()},
        }
        ra_after_e2 = extend(A, ra, h(A, b"only-sha256-material"))
        boot = boot_with_checkpoints(
            [{"id": "cp-gap", "after": 2, "signed": True,
              "values": {f"{A}:pcr0": ra_after_e2.hex(),
                         f"{B}:pcr0": "aa" * 20}}],
            events=[good_event, deficient],
        )
        report = verify_boot(boot)
        cp = report.checkpoint_results[0]
        self.assertEqual(cp.verdict, Verdict.INSUFFICIENT_EVIDENCE)
        self.assertEqual(cp.verdict_zh, "证据不足")
        by_coord = {c.coordinate: c for c in cp.claims}
        self.assertEqual(by_coord[f"{A}:pcr0"].status, Verdict.MATCH)
        self.assertEqual(by_coord[f"{A}:pcr0"].computed, ra_after_e2.hex())
        b_claim = by_coord[f"{B}:pcr0"]
        self.assertEqual(b_claim.status, Verdict.INSUFFICIENT_EVIDENCE)
        self.assertIsNone(b_claim.computed)
        self.assertEqual(b_claim.gap_start_step, 2)
        self.assertIn("no_digest_for_algorithm", b_claim.reasons)
        # Checkpoint snapshot carries the open gap finding.
        self.assertEqual(len(cp.gaps), 1)
        self.assertEqual(cp.gaps[0].library, B)
        self.assertEqual(cp.gaps[0].start_step, 2)

    def test_mismatch_priority_over_coexisting_gap(self):
        """One claim is definitively wrong while another lacks material."""
        _, _, ra, _, good_event = two_bank_chain()
        deficient = {
            "id": "e2", "kind": "normal", "register": "pcr0",
            "libraries": [A, B],
            "digests": {A: h(A, b"x").hex()},
        }
        wrong_a = "ff" * 32
        boot = boot_with_checkpoints(
            [{"id": "cp-mixed", "after": 2, "signed": True,
              "values": {f"{A}:pcr0": wrong_a,
                         f"{B}:pcr0": "bb" * 20}}],
            events=[good_event, deficient],
        )
        report = verify_boot(boot)
        cp = report.checkpoint_results[0]
        self.assertEqual(cp.verdict, Verdict.MISMATCH)
        statuses = {c.coordinate: c.status for c in cp.claims}
        self.assertEqual(statuses[f"{A}:pcr0"], Verdict.MISMATCH)
        self.assertEqual(statuses[f"{B}:pcr0"], Verdict.INSUFFICIENT_EVIDENCE)

    def test_unsigned_checkpoint_still_classified_but_flagged(self):
        _, _, ra, rb, _ = two_bank_chain()
        boot = boot_with_checkpoints([
            {"id": "cp-unsigned", "after": 1, "signed": False,
             "values": {f"{A}:pcr0": ra.hex(), f"{B}:pcr0": rb.hex()}},
        ])
        report = verify_boot(boot)
        cp = report.checkpoint_results[0]
        self.assertFalse(cp.signed)
        self.assertEqual(cp.verdict, Verdict.MATCH)

    def test_checkpoint_before_any_event_matches_initial(self):
        za, zb, _, _, _ = two_bank_chain()
        boot = boot_with_checkpoints([
            {"id": "cp-zero", "after": 0, "signed": True,
             "values": {f"{A}:pcr0": za.hex(), f"{B}:pcr0": zb.hex()}},
        ])
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map()["cp-zero"], Verdict.MATCH)

    def test_claim_on_unknown_coordinate_is_insufficient_from_step_zero(self):
        boot = boot_with_checkpoints([
            {"id": "cp-ghost", "after": 0, "signed": True,
             "values": {"ghost-lib:ghost-reg": "00" * 8}},
        ])
        # Remove initials entirely so nothing is known.
        boot["initial"] = {}
        report = verify_boot(boot)
        cp = report.checkpoint_results[0]
        self.assertEqual(cp.verdict, Verdict.INSUFFICIENT_EVIDENCE)
        claim = cp.claims[0]
        self.assertEqual(claim.gap_start_step, 0)
        self.assertIn("missing_initial", claim.reasons)
        gap = report.gaps[0]
        self.assertEqual((gap.library, gap.register), ("ghost-lib", "ghost-reg"))
        self.assertEqual(gap.start_step, 0)

    def test_empty_checkpoint_claims_is_match(self):
        boot = boot_with_checkpoints([
            {"id": "cp-empty", "after": 1, "signed": True, "values": {}},
        ])
        report = verify_boot(boot)
        cp = report.checkpoint_results[0]
        self.assertEqual(cp.verdict, Verdict.MATCH)
        self.assertEqual(cp.claims, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
