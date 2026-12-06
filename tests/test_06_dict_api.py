"""Flexible input encodings, JSON round-trip, batch API and engine use."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boot_measure import (  # noqa: E402
    BootInput,
    ReplayEngine,
    Verdict,
    parse_hex,
    verify_boot,
    verify_boot_batch,
)
from boot_measure.encoding import BootVerificationError as EncError  # noqa: E402
from _helpers import extend, h, zero_register  # noqa: E402


class EncodingTests(unittest.TestCase):
    def test_parse_hex_forms(self):
        self.assertEqual(parse_hex("00abCD"), bytes.fromhex("00abcd"))
        self.assertEqual(parse_hex("0xDEAD"), bytes.fromhex("dead"))
        self.assertEqual(parse_hex("00:11:22"), bytes([0x00, 0x11, 0x22]))
        self.assertEqual(parse_hex("AA-BB"), bytes([0xAA, 0xBB]))
        self.assertEqual(parse_hex(b"\x01\x02"), b"\x01\x02")
        self.assertEqual(parse_hex(""), b"")

    def test_parse_hex_rejects_bad_input(self):
        with self.assertRaises(EncError):
            parse_hex("abc")  # odd length
        with self.assertRaises(EncError):
            parse_hex("zz")
        with self.assertRaises(EncError):
            parse_hex(1.5)  # type: ignore[arg-type]

    def test_nested_and_separated_coordinate_mappings(self):
        z256 = zero_register("sha256")
        payload = b"encoding"
        expected = extend("sha256", z256, h("sha256", payload))

        # Nested library -> register form, hex with separators + 0x.
        boot_nested = {
            "libraries": [{"name": "sha256", "algorithm": "sha256"}],
            "initial": {"sha256": {"pcr0": "00:" * 31 + "00"}},
            "events": [{
                "id": "e", "kind": "normal", "register": "pcr0",
                "libraries": ["sha256"], "payload": payload.hex(),
            }],
            "checkpoints": [{
                "id": "cp", "after": 1, "signed": "true",
                "values": {"sha256": {"pcr0": "0x" + expected.hex()}},
            }],
        }
        report = verify_boot(boot_nested)
        self.assertEqual(report.verdict_map()["cp"], Verdict.MATCH)

    def test_payload_text_is_utf8_raw_payload(self):
        z = zero_register("sha256")
        text = "ASCII/UTF-8 启动度量"
        expected = extend("sha256", z, h("sha256", text.encode("utf-8")))
        boot = {
            "libraries": {"sha256": "sha256"},
            "initial": {"sha256:pcr0": z.hex()},
            "events": [{
                "id": "e", "kind": "normal", "register": "pcr0",
                "libraries": ["sha256"], "payload_text": text,
            }],
            "checkpoints": [{
                "id": "cp", "after": 1, "signed": True,
                "values": {"sha256:pcr0": expected.hex()},
            }],
        }
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map()["cp"], Verdict.MATCH)


class BatchAndReportTests(unittest.TestCase):
    def _tiny_boot(self, boot_id, payload=b"x"):
        z = zero_register("sha256")
        return {
            "boot_id": boot_id,
            "libraries": {"sha256": "sha256"},
            "initial": {"sha256:pcr0": z.hex()},
            "events": [{
                "id": "e", "kind": "normal", "register": "pcr0",
                "libraries": ["sha256"], "payload": payload.hex(),
            }],
            "checkpoints": [{
                "id": "cp", "after": 1, "signed": True,
                "values": {"sha256:pcr0": extend("sha256", z, h("sha256", payload)).hex()},
            }],
        }

    def test_batch_verifies_each_cold_boot_independently(self):
        reports = verify_boot_batch([self._tiny_boot("boot-A"), self._tiny_boot("boot-B", b"y")])
        self.assertEqual(len(reports), 2)
        self.assertEqual([r.boot_id for r in reports], ["boot-A", "boot-B"])
        self.assertTrue(all(r.verdict_map()["cp"] == Verdict.MATCH for r in reports))

    def test_full_report_dict_round_trip(self):
        report = verify_boot(self._tiny_boot("json"))
        data = report.to_dict()
        text = report.to_json()
        reloaded = json.loads(text)
        self.assertEqual(reloaded, data)
        # Required top-level sections exist for audit consumers.
        for key in ("boot_id", "summary", "checkpoints", "gaps",
                    "event_records", "coordinate_states"):
            self.assertIn(key, data)
        cp = data["checkpoints"][0]
        for key in ("id", "after", "signed", "verdict", "verdict_zh", "claims", "gaps"):
            self.assertIn(key, cp)
        claim = cp["claims"][0]
        for key in ("library", "register", "coordinate", "status", "expected",
                    "computed", "gap_start_step", "reasons"):
            self.assertIn(key, claim)

    def test_boot_input_from_dict_and_stepwise_engine(self):
        raw = self._tiny_boot("stepwise")
        boot_input = BootInput.from_dict(raw)
        engine = ReplayEngine(boot_input)
        # Lower-level incremental usage: feed events one at a time and
        # evaluate a checkpoint at the current boundary.
        engine.apply_event(boot_input.events[0], step=1)
        cp_result = engine.evaluate_checkpoint(boot_input.checkpoints[0])
        self.assertEqual(cp_result.verdict, Verdict.MATCH)
        self.assertEqual(len(engine.event_records), 1)
        self.assertEqual(engine.gaps, [])
        # The one-shot entry point is the supported whole-log path.
        self.assertEqual(verify_boot(raw).verdict_map()["cp"], Verdict.MATCH)


if __name__ == "__main__":
    unittest.main(verbosity=2)
