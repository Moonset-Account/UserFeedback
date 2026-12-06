"""End-to-end synthetic cold-boot acceptance scenario.

One uploaded boot log interleaves:

* three digest libraries (sha256 / sha1 / sm3) sharing one event stream;
* payload-only events and a digest-only event that starves two banks;
* marker events (including one carrying misleading target fields);
* blocked replay steps, a signed *partial* reset recovering exactly the two
  starved coordinates (the sha256 chain and a second register untouched);
* seven checkpoints at every relevant boundary, including a mixed
  mismatch+gap checkpoint and an unsigned tampered checkpoint.

All expected register values are computed here directly with hashlib (the
same independent oracle used by the other modules), never via the engine.
A second trivial cold boot is verified through the batch API.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boot_measure import Verdict, verify_boot, verify_boot_batch  # noqa: E402
from _helpers import extend, h, zero_register  # noqa: E402

A = "sha256-bank"
B = "sha1-bank"
C = "sm3-bank"
ALG_A, ALG_B, ALG_C = "sha256", "sha1", "sm3"


def build_scenario():
    za = zero_register(ALG_A)          # 32 zero bytes
    zb = zero_register(ALG_B)          # 20 zero bytes
    zc = zero_register(ALG_C)          # 32 zero bytes

    p1 = b"bootloader-stage1"
    p3 = b"firmware-manifest-v3"
    p4 = b"kernel-image"               # only its sha256 digest survives
    p6 = b"console=ttyS0"
    p8 = b"post-reset-measurement"
    p9 = b"secondary-register-data"

    # Independent oracle values.
    vA1 = extend(ALG_A, za, h(ALG_A, p1))
    vB1 = extend(ALG_B, zb, h(ALG_B, p1))
    vC1 = extend(ALG_C, zc, h(ALG_C, p1))

    vA2 = extend(ALG_A, vA1, h(ALG_A, p3))
    vB2 = extend(ALG_B, vB1, h(ALG_B, p3))
    vC2 = extend(ALG_C, vC1, h(ALG_C, p3))

    vA3 = extend(ALG_A, vA2, h(ALG_A, p4))  # sha256 has the retained digest

    vA4 = extend(ALG_A, vA3, h(ALG_A, p6))

    ib = b"\x11" * 20                  # signed new initial for sha1/pcr0
    ic = b"\x22" * 32                  # signed new initial for sm3/pcr0

    vA5 = extend(ALG_A, vA4, h(ALG_A, p8))
    wB = extend(ALG_B, ib, h(ALG_B, p8))
    sC = extend(ALG_C, ic, h(ALG_C, p8))
    qA1 = extend(ALG_A, za, h(ALG_A, p9))   # sha256/pcr1, never reset

    boot = {
        "boot_id": "acceptance-cold-boot-001",
        "libraries": {
            A: ALG_A,
            B: {"algorithm": ALG_B},
            C: {"name": C, "algorithm": ALG_C},
        },
        "initial": {
            f"{A}:pcr0": za.hex(),
            f"{B}:pcr0": zb.hex(),
            f"{C}:pcr0": zc.hex(),
            f"{A}:pcr1": za.hex(),
        },
        "events": [
            {"id": "e-bootloader", "kind": "normal", "register": "pcr0",
             "libraries": [A, B, C], "payload": p1.hex()},
            {"id": "m-firmware", "kind": "marker",
             "note": "firmware manifest marker",
             # Misleading targeting fields must be ignored for markers:
             "register": "pcr0", "libraries": [A, B, C], "digests": {}},
            {"id": "e-manifest", "kind": "normal", "register": "pcr0",
             "libraries": [A, B, C], "payload": p3.hex()},
            {"id": "e-only-sha256", "kind": "normal", "register": "pcr0",
             "libraries": [A, B, C],
             "digests": {ALG_A: h(ALG_A, p4).hex()}},
            {"id": "m-kernel", "kind": "marker", "note": "kernel stage marker"},
            {"id": "e-cmdline", "kind": "normal", "register": "pcr0",
             "libraries": [A, B, C], "payload": p6.hex()},
            {"id": "r-pcr0-reset", "kind": "reset", "signed": "signed",
             "note": "attested local reset of sha1/sm3 pcr0",
             "values": {f"{B}:pcr0": ib.hex(), f"{C}:pcr0": ic.hex()}},
            {"id": "e-postreset", "kind": "normal", "register": "pcr0",
             "libraries": [A, B, C], "payload": p8.hex()},
            {"id": "e-pcr1", "kind": "normal", "register": "pcr1",
             "libraries": [A], "payload": p9.hex()},
        ],
        "checkpoints": [
            {"id": "cp-boot", "after": 1, "signed": True,
             "values": {f"{A}:pcr0": vA1.hex(), f"{B}:pcr0": vB1.hex(),
                        f"{C}:pcr0": vC1.hex()}},
            {"id": "cp-manifest", "after": 3, "signed": True,
             "values": {f"{A}:pcr0": vA2.hex(), f"{B}:pcr0": vB2.hex(),
                        f"{C}:pcr0": vC2.hex()}},
            {"id": "cp-gap", "after": 6, "signed": True,
             "values": {f"{A}:pcr0": vA4.hex(), f"{A}:pcr1": za.hex(),
                        f"{B}:pcr0": "aa" * 20, f"{C}:pcr0": "bb" * 32}},
            {"id": "cp-reset-boundary", "after": 7, "signed": True,
             "values": {f"{A}:pcr0": vA4.hex(), f"{A}:pcr1": za.hex(),
                        f"{B}:pcr0": ib.hex(), f"{C}:pcr0": ic.hex()}},
            {"id": "cp-final", "after": 9, "signed": True,
             "values": {f"{A}:pcr0": vA5.hex(), f"{B}:pcr0": wB.hex(),
                        f"{C}:pcr0": sC.hex(), f"{A}:pcr1": qA1.hex()}},
            {"id": "cp-tampered", "after": 9, "signed": False,
             "values": {f"{A}:pcr0": vA5.hex(),
                        f"{B}:pcr0": bytes([wB[0] ^ 0xFF]) + wB[1:],
                        f"{C}:pcr0": sC.hex(), f"{A}:pcr1": qA1.hex()}},
            {"id": "cp-mixed", "after": 6, "signed": True,
             "values": {f"{A}:pcr0": "ff" * 32, f"{B}:pcr0": "cc" * 20}},
        ],
    }
    expected_final = {
        (A, "pcr0"): vA5, (B, "pcr0"): wB, (C, "pcr0"): sC, (A, "pcr1"): qA1,
    }
    expected_verdicts = {
        "cp-boot": Verdict.MATCH,
        "cp-manifest": Verdict.MATCH,
        "cp-gap": Verdict.INSUFFICIENT_EVIDENCE,
        "cp-reset-boundary": Verdict.MATCH,
        "cp-final": Verdict.MATCH,
        "cp-tampered": Verdict.MISMATCH,
        "cp-mixed": Verdict.MISMATCH,
    }
    return boot, expected_final, expected_verdicts


class SyntheticAcceptanceScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.boot, cls.expected_final, cls.expected_verdicts = build_scenario()
        cls.report = verify_boot(cls.boot)

    def test_all_checkpoint_verdicts_match_oracle_expectation(self):
        self.assertEqual(self.report.verdict_map(), self.expected_verdicts)
        zh = self.report.verdicts_zh()
        self.assertEqual(zh["cp-gap"], "证据不足")
        self.assertEqual(zh["cp-tampered"], "明确不符")
        self.assertEqual(zh["cp-final"], "匹配")

    def test_final_coordinate_states_match_independent_oracle(self):
        states = {
            (s["library"], s["register"]): bytes.fromhex(s["value"])
            for s in self.report.coordinate_states
        }
        self.assertEqual(states, self.expected_final)
        self.assertTrue(all(s["verifiable"] for s in self.report.coordinate_states))

    def test_gap_segments_are_per_coordinate_and_recovered_by_signed_reset(self):
        gaps = self.report.gaps
        self.assertEqual([(g.library, g.register) for g in gaps],
                         [(B, "pcr0"), (C, "pcr0")])
        for gap in gaps:
            self.assertEqual(gap.start_step, 4)
            self.assertEqual(gap.event_id, "e-only-sha256")
            self.assertEqual(gap.reason, "no_digest_for_algorithm")
            self.assertEqual(gap.end_step, 6)
            self.assertEqual(gap.recovered_at_step, 7)
        # The sha256 bank never had a gap on pcr0 or pcr1.
        self.assertEqual([g for g in gaps if g.library == A], [])

    def test_cp_gap_claim_level_detail(self):
        cp = next(c for c in self.report.checkpoint_results if c.id == "cp-gap")
        by_coord = {c.coordinate: c for c in cp.claims}
        self.assertEqual(by_coord[f"{A}:pcr0"].status, Verdict.MATCH)
        self.assertEqual(by_coord[f"{A}:pcr1"].status, Verdict.MATCH)
        self.assertEqual(by_coord[f"{B}:pcr0"].status, Verdict.INSUFFICIENT_EVIDENCE)
        self.assertEqual(by_coord[f"{C}:pcr0"].status, Verdict.INSUFFICIENT_EVIDENCE)
        self.assertEqual(by_coord[f"{B}:pcr0"].gap_start_step, 4)
        self.assertEqual(by_coord[f"{C}:pcr0"].gap_start_step, 4)
        self.assertEqual(len(cp.gaps), 2)

    def test_cp_mixed_reports_mismatch_with_gap_detail_preserved(self):
        cp = next(c for c in self.report.checkpoint_results if c.id == "cp-mixed")
        self.assertEqual(cp.verdict, Verdict.MISMATCH)
        by_coord = {c.coordinate: c.status for c in cp.claims}
        self.assertEqual(by_coord[f"{A}:pcr0"], Verdict.MISMATCH)
        self.assertEqual(by_coord[f"{B}:pcr0"], Verdict.INSUFFICIENT_EVIDENCE)

    def test_tampered_unsigned_checkpoint_is_mismatch_and_flagged(self):
        cp = next(c for c in self.report.checkpoint_results if c.id == "cp-tampered")
        self.assertFalse(cp.signed)
        self.assertEqual(cp.verdict, Verdict.MISMATCH)
        bad = next(c for c in cp.claims if c.coordinate == f"{B}:pcr0")
        self.assertEqual(bad.status, Verdict.MISMATCH)

    def test_event_record_sequence_and_reset_effects(self):
        records = self.report.event_records
        self.assertEqual([r.step for r in records], list(range(1, 10)))
        self.assertEqual(
            [r.kind for r in records],
            ["normal", "marker", "normal", "normal", "marker",
             "normal", "reset", "normal", "normal"],
        )
        # Markers stay record-only despite misleading target fields.
        for step in (2, 5):
            rec = records[step - 1]
            self.assertEqual(rec.effects[0].status, "marker_only")
            self.assertEqual(len(rec.effects), 1)
        reset_rec = records[6]
        self.assertEqual([e.status for e in reset_rec.effects],
                         ["reset_applied", "reset_applied"])
        reset_after = {e.coordinate: e.after for e in reset_rec.effects}
        self.assertEqual(reset_after[f"{B}:pcr0"], "11" * 20)
        self.assertEqual(reset_after[f"{C}:pcr0"], "22" * 32)

    def test_extended_effects_match_oracle_step_by_step(self):
        effects = {
            (e.step, e.coordinate): e
            for rec in self.report.event_records for e in rec.effects
            if e.status == "extended"
        }
        self.assertEqual(
            effects[(1, f"{A}:pcr0")].after,
            extend(ALG_A, zero_register(ALG_A), h(ALG_A, b"bootloader-stage1")).hex(),
        )
        self.assertEqual(
            effects[(4, f"{A}:pcr0")].after,
            extend(ALG_A,
                   extend(ALG_A,
                          extend(ALG_A, zero_register(ALG_A), h(ALG_A, b"bootloader-stage1")),
                          h(ALG_A, b"firmware-manifest-v3")),
                   h(ALG_A, b"kernel-image")).hex(),
        )
        self.assertEqual(
            effects[(8, f"{B}:pcr0")].before, "11" * 20,
        )
        self.assertEqual(
            effects[(8, f"{B}:pcr0")].after,
            extend(ALG_B, b"\x11" * 20, h(ALG_B, b"post-reset-measurement")).hex(),
        )
        # Blocked steps for B/C after the gap.
        blocked = {(e.step, e.coordinate) for rec in self.report.event_records
                   for e in rec.effects if e.status == "blocked_by_gap"}
        self.assertIn((6, f"{B}:pcr0"), blocked)
        self.assertIn((6, f"{C}:pcr0"), blocked)
        self.assertNotIn((8, f"{B}:pcr0"), blocked)  # reset recovered

    def test_summary_counts_and_json(self):
        s = self.report.summary
        self.assertEqual(s["event_count"], 9)
        self.assertEqual(s["normal_event_count"], 6)
        self.assertEqual(s["marker_event_count"], 2)
        self.assertEqual(s["reset_event_count"], 1)
        self.assertEqual(s["signed_reset_events"], 1)
        self.assertEqual(s["reset_targets_applied"], 2)
        self.assertEqual(s["checkpoint_count"], 7)
        self.assertEqual(s["verdict_counts"], {
            Verdict.MATCH: 4,
            Verdict.MISMATCH: 2,
            Verdict.INSUFFICIENT_EVIDENCE: 1,
        })
        self.assertEqual(s["gap_segment_count"], 2)
        self.assertEqual(s["gap_coordinate_count"], 2)
        # The whole report must survive a JSON round trip for audit export.
        reloaded = json.loads(self.report.to_json())
        self.assertEqual(reloaded["summary"]["verdict_counts"], s["verdict_counts"])
        self.assertEqual(len(reloaded["checkpoints"]), 7)
        self.assertEqual(len(reloaded["event_records"]), 9)

    def test_batch_with_second_cold_boot(self):
        z = zero_register(ALG_A)
        second_boot = {
            "boot_id": "acceptance-cold-boot-002",
            "libraries": {A: ALG_A},
            "initial": {f"{A}:pcr0": z.hex()},
            "events": [{"id": "m", "kind": "marker", "note": "quiet boot"}],
            "checkpoints": [{
                "id": "cp-initial", "after": 1, "signed": True,
                "values": {f"{A}:pcr0": z.hex()},
            }],
        }
        reports = verify_boot_batch([self.boot, second_boot])
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[0].boot_id, "acceptance-cold-boot-001")
        self.assertEqual(reports[1].boot_id, "acceptance-cold-boot-002")
        self.assertEqual(reports[1].verdict_map(), {"cp-initial": Verdict.MATCH})
        # The first report is independent of the second boot.
        self.assertEqual(len(reports[0].gaps), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
