"""Signed partial resets: reinitialization, gap recovery, unsigned handling."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boot_measure import Verdict, verify_boot  # noqa: E402
from _helpers import extend, h, zero_register  # noqa: E402

A = "sha256"
B = "sha1"


class SignedResetTests(unittest.TestCase):
    def test_signed_partial_reset_restarts_only_targeted_coordinate(self):
        za = zero_register(A)
        payload1 = b"before-reset"
        payload2 = b"after-reset"
        payload_pcr1 = b"other-register"
        a1 = extend(A, za, h(A, payload1))
        new_initial_pcr0 = b"\x5a" * 32
        post_reset = extend(A, new_initial_pcr0, h(A, payload2))
        pcr1_final = extend(A, za, h(A, payload_pcr1))

        boot = {
            "boot_id": "signed-partial-reset",
            "libraries": {A: A},
            "initial": {f"{A}:pcr0": za.hex(), f"{A}:pcr1": za.hex()},
            "events": [
                {"id": "e1", "kind": "normal", "register": "pcr0",
                 "libraries": [A], "payload": payload1.hex()},
                {"id": "r1", "kind": "reset", "signed": True,
                 "values": {f"{A}:pcr0": new_initial_pcr0.hex()}},
                {"id": "e2", "kind": "normal", "register": "pcr0",
                 "libraries": [A], "payload": payload2.hex()},
                {"id": "e3", "kind": "normal", "register": "pcr1",
                 "libraries": [A], "payload": payload_pcr1.hex()},
            ],
            "checkpoints": [
                {"id": "cp-at-reset", "after": 2, "signed": True,
                 "values": {f"{A}:pcr0": new_initial_pcr0.hex(),
                            f"{A}:pcr1": za.hex()}},
                {"id": "cp-final", "after": 4, "signed": "acknowledged",
                 "values": {f"{A}:pcr0": post_reset.hex(),
                            f"{A}:pcr1": pcr1_final.hex()}},
            ],
        }
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map(),
                         {"cp-at-reset": Verdict.MATCH, "cp-final": Verdict.MATCH})
        self.assertEqual(report.gaps, [])
        self.assertEqual(report.summary["signed_reset_events"], 1)
        self.assertEqual(report.summary["reset_targets_applied"], 1)

        reset_effect = report.event_records[1].effects[0]
        self.assertEqual(reset_effect.status, "reset_applied")
        self.assertEqual(reset_effect.after, new_initial_pcr0.hex())

        states = {s["coordinate"]: s for s in report.coordinate_states}
        self.assertEqual(states[f"{A}:pcr0"]["value"], post_reset.hex())
        # pcr1 was never reset and keeps the cold-boot chain.
        self.assertEqual(states[f"{A}:pcr1"]["value"], pcr1_final.hex())

    def test_reset_shorthand_register_libraries_new_initial(self):
        za, zb = zero_register(A), zero_register(B)
        payload = b"post"
        shared_new = b"\x77" * 32  # applied to both banks despite width difference
        boot = {
            "boot_id": "reset-shorthand",
            "libraries": {A: A, B: B},
            "initial": {f"{A}:pcr0": za.hex(), f"{B}:pcr0": zb.hex()},
            "events": [
                {"id": "r", "kind": "partial_reset", "signed": "signed",
                 "register": "pcr0", "libraries": [A, B],
                 "new_initial": shared_new.hex()},
                {"id": "e", "kind": "normal", "register": "pcr0",
                 "libraries": [A, B], "payload": payload.hex()},
            ],
            "checkpoints": [],
        }
        report = verify_boot(boot)
        self.assertEqual(report.summary["reset_targets_applied"], 2)
        states = {s["coordinate"]: s["value"] for s in report.coordinate_states}
        self.assertEqual(states[f"{A}:pcr0"],
                         extend(A, shared_new, h(A, payload)).hex())
        self.assertEqual(states[f"{B}:pcr0"],
                         extend(B, shared_new, h(B, payload)).hex())

    def test_signed_reset_closes_open_gap_and_checkpoint_after_is_match(self):
        za, zb = zero_register(A), zero_register(B)
        new_b = b"\x33" * 20
        post_payload = b"after-gap-reset"
        boot = {
            "boot_id": "gap-recovery",
            "libraries": {A: A, B: B},
            "initial": {f"{A}:pcr0": za.hex(), f"{B}:pcr0": zb.hex()},
            "events": [
                # Step 1: sha1 bank has no usable digest -> gap opens at 1.
                {"id": "e-gap", "kind": "normal", "register": "pcr0",
                 "libraries": [A, B],
                 "digests": {A: h(A, b"gap-material").hex()}},
                # Step 2: signed partial reset reinitializes only sha1/pcr0.
                {"id": "r-fix", "kind": "reset", "signed": True,
                 "values": {f"{B}:pcr0": new_b.hex()}},
                # Step 3: normal event with full payload for both banks.
                {"id": "e-post", "kind": "normal", "register": "pcr0",
                 "libraries": [A, B], "payload": post_payload.hex()},
            ],
            "checkpoints": [
                {"id": "cp-during-gap", "after": 1, "signed": True,
                 "values": {f"{B}:pcr0": b"\x00" * 20}},
                {"id": "cp-recovered", "after": 3, "signed": True,
                 "values": {
                     f"{B}:pcr0": extend(B, new_b, h(B, post_payload)).hex(),
                     f"{A}:pcr0": extend(
                         A,
                         extend(A, za, h(A, b"gap-material")),
                         h(A, post_payload),
                     ).hex(),
                 }},
            ],
        }
        report = verify_boot(boot)
        vmap = report.verdict_map()
        self.assertEqual(vmap["cp-during-gap"], Verdict.INSUFFICIENT_EVIDENCE)
        self.assertEqual(vmap["cp-recovered"], Verdict.MATCH)

        self.assertEqual(len(report.gaps), 1)
        gap = report.gaps[0]
        self.assertEqual((gap.library, gap.register, gap.start_step), (B, "pcr0", 1))
        self.assertEqual(gap.end_step, 1)       # only the deficient step
        self.assertEqual(gap.recovered_at_step, 2)

        cp_gap = report.checkpoint_results[0]
        self.assertEqual(cp_gap.claims[0].status, Verdict.INSUFFICIENT_EVIDENCE)
        cp_ok = report.checkpoint_results[1]
        b_claim = next(c for c in cp_ok.claims if c.coordinate == f"{B}:pcr0")
        self.assertEqual(b_claim.status, Verdict.MATCH)
        self.assertEqual(b_claim.computed,
                         extend(B, new_b, h(B, post_payload)).hex())

    def test_unsigned_reset_does_not_restart_chain(self):
        za = zero_register(A)
        p1, p2 = b"one", b"two"
        a1 = extend(A, za, h(A, p1))
        old_chain_final = extend(A, a1, h(A, p2))
        claimed_post_reset = extend(A, b"\x99" * 32, h(A, p2))

        boot = {
            "boot_id": "unsigned-reset",
            "libraries": {A: A},
            "initial": {f"{A}:pcr0": za.hex()},
            "events": [
                {"id": "e1", "kind": "normal", "register": "pcr0",
                 "libraries": [A], "payload": p1.hex()},
                {"id": "r-unsigned", "kind": "reset", "signed": False,
                 "values": {f"{A}:pcr0": b"\x99" * 32}},
                {"id": "e2", "kind": "normal", "register": "pcr0",
                 "libraries": [A], "payload": p2.hex()},
            ],
            "checkpoints": [
                # Replay from the trusted cold-boot initial -> match.
                {"id": "cp-honest-chain", "after": 3, "signed": True,
                 "values": {f"{A}:pcr0": old_chain_final.hex()}},
                # Device quote that assumed the unsigned reset -> explicit mismatch.
                {"id": "cp-device-claim", "after": 3, "signed": True,
                 "values": {f"{A}:pcr0": claimed_post_reset.hex()}},
            ],
        }
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map(), {
            "cp-honest-chain": Verdict.MATCH,
            "cp-device-claim": Verdict.MISMATCH,
        })
        self.assertEqual(report.summary["unsigned_reset_events_ignored"], 1)
        self.assertEqual(report.summary["unsigned_reset_targets_ignored"], 1)
        ignored = report.summary["ignored_unsigned_resets"][0]
        self.assertEqual(ignored["step"], 2)
        self.assertEqual(ignored["event_id"], "r-unsigned")
        self.assertEqual(ignored["targets"], ["sha256:pcr0"])
        reset_effect = report.event_records[1].effects[0]
        self.assertEqual(reset_effect.status, "reset_ignored_unsigned")
        final_value = report.coordinate_states[0]["value"]
        self.assertEqual(final_value, old_chain_final.hex())

    def test_unsigned_reset_leaves_open_gap_unrecovered(self):
        z1 = zero_register(B)
        boot = {
            "boot_id": "unsigned-reset-gap",
            "libraries": {B: B},
            "initial": {f"{B}:pcr0": z1.hex()},
            "events": [
                {"id": "e-gap", "kind": "normal", "register": "pcr0",
                 "libraries": [B], "digests": {A: "00" * 32}},  # sha256 key only
                {"id": "r-unsigned", "kind": "reset", "signed": "unsigned",
                 "values": {f"{B}:pcr0": b"\x01" * 20}},
            ],
            "checkpoints": [
                {"id": "cp", "after": 2, "signed": True,
                 "values": {f"{B}:pcr0": b"\x01" * 20}},
            ],
        }
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map()["cp"], Verdict.INSUFFICIENT_EVIDENCE)
        gap = report.gaps[0]
        self.assertIsNone(gap.recovered_at_step)
        self.assertIsNone(gap.end_step)


if __name__ == "__main__":
    unittest.main(verbosity=2)
