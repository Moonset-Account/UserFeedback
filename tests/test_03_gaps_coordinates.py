"""Evidence-gap tracking and the shared-payload / no-overwrite guarantee.

The acceptance rule: when two digest libraries reference the same event
material and only one algorithm's digest is retained, the missing-evidence
conclusion must be recorded per (library, register, start step) and must
not overwrite the other library's verified result.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boot_measure import Verdict, verify_boot  # noqa: E402
from _helpers import extend, h, zero_register  # noqa: E402

SHA256 = "sha256"
SHA1 = "sha1"
SM3 = "sm3"


class GapFindingTests(unittest.TestCase):
    def test_gap_names_library_register_and_start_step(self):
        z256 = zero_register(SHA256)
        z1 = zero_register(SHA1)
        event = {
            "id": "e-only-sha256",
            "kind": "normal",
            "register": "pcr0",
            "libraries": [SHA256, SHA1],
            "digests": {SHA256: h(SHA256, b"payload-only-sha256").hex()},
        }
        boot = {
            "boot_id": "gap-fields",
            "libraries": {SHA256: SHA256, SHA1: SHA1},
            "initial": {f"{SHA256}:pcr0": z256.hex(), f"{SHA1}:pcr0": z1.hex()},
            "events": [event],
            "checkpoints": [],
        }
        report = verify_boot(boot)

        self.assertEqual(len(report.gaps), 1)
        gap = report.gaps[0]
        self.assertEqual(gap.library, SHA1)
        self.assertEqual(gap.register, "pcr0")
        self.assertEqual(gap.start_step, 1)
        self.assertEqual(gap.event_id, "e-only-sha256")
        self.assertEqual(gap.reason, "no_digest_for_algorithm")
        self.assertIsNone(gap.end_step)  # still open at end of log
        self.assertIsNone(gap.recovered_at_step)
        self.assertIn(SHA256, gap.detail)

        # The sha256 coordinate chain itself is perfectly healthy.
        state256 = next(s for s in report.coordinate_states if s["library"] == SHA256)
        expected256 = extend(SHA256, z256, h(SHA256, b"payload-only-sha256"))
        self.assertEqual(state256["value"], expected256.hex())
        self.assertTrue(state256["verifiable"])
        state1 = next(s for s in report.coordinate_states if s["library"] == SHA1)
        self.assertFalse(state1["verifiable"])
        # The last trusted value (cold-boot initial) is retained for
        # reference but the chain never advances past the break.
        self.assertEqual(state1["value"], z1.hex())
        self.assertEqual(state1["gap_start_step"], 1)

    def test_two_libraries_same_retained_material_do_not_overwrite(self):
        """The exact requirement-9 shape: one event, two banks, one digest alg."""
        z256 = zero_register(SHA256)
        z1 = zero_register(SHA1)
        zsm3 = zero_register(SM3)
        shared_material = b"same-payload-referenced-by-two-libraries"
        event = {
            "id": "e-shared",
            "kind": "normal",
            "register": "pcr0",
            "libraries": [SHA256, SHA1, SM3],
            # Only the sha256 algorithm summary survived; no raw payload.
            "digests": {SHA256: h(SHA256, shared_material).hex()},
        }
        expected_sha256 = extend(SHA256, z256, h(SHA256, shared_material))

        boot = {
            "boot_id": "shared-payload",
            "libraries": {SHA256: SHA256, SHA1: SHA1, SM3: SM3},
            "initial": {
                f"{SHA256}:pcr0": z256.hex(),
                f"{SHA1}:pcr0": z1.hex(),
                f"{SM3}:pcr0": zsm3.hex(),
            },
            "events": [event],
            "checkpoints": [
                {
                    "id": "cp-all-banks",
                    "after": 1,
                    "signed": True,
                    "values": {
                        f"{SHA256}:pcr0": expected_sha256.hex(),
                        f"{SHA1}:pcr0": "00" * 20,
                        f"{SM3}:pcr0": "00" * 32,
                    },
                }
            ],
        }
        report = verify_boot(boot)

        # Two distinct gap findings, one per deficient coordinate — neither
        # overwrites the other (nor the healthy sha256 conclusion).
        self.assertEqual(
            {(g.library, g.register, g.start_step) for g in report.gaps},
            {(SHA1, "pcr0", 1), (SM3, "pcr0", 1)},
        )
        self.assertEqual(len(report.gaps), 2)
        self.assertEqual(
            report.gaps_for(SHA1, "pcr0")[0].event_id, "e-shared"
        )
        self.assertEqual(report.gaps_for(SHA256, "pcr0"), [])

        cp = report.checkpoint_results[0]
        self.assertEqual(cp.verdict, Verdict.INSUFFICIENT_EVIDENCE)
        by_coord = {c.coordinate: c for c in cp.claims}
        self.assertEqual(by_coord[f"{SHA256}:pcr0"].status, Verdict.MATCH)
        self.assertEqual(by_coord[f"{SHA256}:pcr0"].computed, expected_sha256.hex())
        self.assertEqual(
            by_coord[f"{SHA1}:pcr0"].status, Verdict.INSUFFICIENT_EVIDENCE
        )
        self.assertEqual(
            by_coord[f"{SM3}:pcr0"].status, Verdict.INSUFFICIENT_EVIDENCE
        )

        # Every effect row is present and independently addressed.
        effect_coords = {(e.library, e.status)
                          for rec in report.event_records for e in rec.effects}
        self.assertIn((SHA256, "extended"), effect_coords)
        self.assertIn((SHA1, "missing_material"), effect_coords)
        self.assertIn((SM3, "missing_material"), effect_coords)

    def test_shared_raw_payload_extends_both_libraries(self):
        """When the raw payload survives, every listed bank can derive it."""
        z256 = zero_register(SHA256)
        z1 = zero_register(SHA1)
        payload = b"raw-payload-only"
        boot = {
            "boot_id": "raw-shared",
            "libraries": {SHA256: SHA256, SHA1: SHA1},
            "initial": {f"{SHA256}:pcr0": z256.hex(), f"{SHA1}:pcr0": z1.hex()},
            "events": [
                {"id": "e", "kind": "normal", "register": "pcr0",
                 "libraries": [SHA256, SHA1], "payload": payload.hex()}
            ],
            "checkpoints": [
                {"id": "cp", "after": 1, "signed": True, "values": {
                    f"{SHA256}:pcr0": extend(SHA256, z256, h(SHA256, payload)).hex(),
                    f"{SHA1}:pcr0": extend(SHA1, z1, h(SHA1, payload)).hex(),
                }}
            ],
        }
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map()["cp"], Verdict.MATCH)
        self.assertEqual(report.gaps, [])

    def test_gap_start_step_counts_markers_and_prior_events(self):
        """Step numbering is the 1-based position in the full ordered stream."""
        z256 = zero_register(SHA256)
        z1 = zero_register(SHA1)
        good_payload = b"good"
        boot = {
            "boot_id": "step-numbering",
            "libraries": {SHA256: SHA256, SHA1: SHA1},
            "initial": {f"{SHA256}:pcr0": z256.hex(), f"{SHA1}:pcr0": z1.hex()},
            "events": [
                {"id": "e-good", "kind": "normal", "register": "pcr0",
                 "libraries": [SHA256, SHA1], "payload": good_payload.hex()},
                {"id": "m1", "kind": "marker", "note": "between"},
                {"id": "e-bad", "kind": "normal", "register": "pcr0",
                 "libraries": [SHA1],
                 "digests": {SHA256: h(SHA256, b"x").hex()}},
            ],
            "checkpoints": [],
        }
        report = verify_boot(boot)
        gap = report.gaps[0]
        self.assertEqual((gap.library, gap.register, gap.start_step),
                         (SHA1, "pcr0", 3))
        # Step 2 marker produced no coordinate effect at all.
        marker_rec = report.event_records[1]
        self.assertEqual(marker_rec.kind, "marker")
        self.assertEqual(marker_rec.effects[0].status, "marker_only")

    def test_unknown_library_is_a_coordinate_gap_not_a_crash(self):
        z = zero_register(SHA256)
        boot = {
            "boot_id": "unknown-lib",
            "libraries": {SHA256: SHA256},
            "initial": {f"{SHA256}:pcr0": z.hex()},
            "events": [
                {"id": "e", "kind": "normal", "register": "pcr0",
                 "libraries": ["ghost-bank"], "payload": b"x".hex()}
            ],
            "checkpoints": [
                {"id": "cp", "after": 1, "signed": True,
                 "values": {"ghost-bank:pcr0": "00" * 32}}
            ],
        }
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map()["cp"], Verdict.INSUFFICIENT_EVIDENCE)
        gap = report.gaps[0]
        self.assertEqual((gap.library, gap.register, gap.start_step),
                         ("ghost-bank", "pcr0", 1))
        self.assertEqual(gap.reason, "unknown_library")

    def test_invalid_digest_length_opens_gap(self):
        z = zero_register(SHA256)
        boot = {
            "boot_id": "bad-digest",
            "libraries": {SHA256: SHA256},
            "initial": {f"{SHA256}:pcr0": z.hex()},
            "events": [
                {"id": "e", "kind": "normal", "register": "pcr0",
                 "libraries": [SHA256],
                 "digests": {SHA256: "deadbeef"}},  # 4 bytes, not 32
            ],
            "checkpoints": [],
        }
        report = verify_boot(boot)
        self.assertEqual(len(report.gaps), 1)
        self.assertEqual(report.gaps[0].reason, "invalid_digest_length")


if __name__ == "__main__":
    unittest.main(verbosity=2)
