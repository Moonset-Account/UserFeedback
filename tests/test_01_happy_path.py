"""Normal scenario: two digest libraries, payload + retained digests, markers.

Verifies the extension formula against an independent hashlib oracle and
checks the public dict / dataclass APIs plus JSON serialization.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boot_measure import (  # noqa: E402
    BootInput,
    Checkpoint,
    Event,
    LibrarySpec,
    Verdict,
    verify_boot,
)
from _helpers import extend, h, oracle_replay, zero_register  # noqa: E402

SHA256 = "sha256"
SHA1 = "sha1"


def build_dict_boot():
    z256 = zero_register(SHA256)
    z1 = zero_register(SHA1)
    payload1 = b"bootloader-stage1"
    payload2 = b"kernel-image"
    d256_p2 = h(SHA256, payload2)
    d1_p2 = h(SHA1, payload2)

    boot = {
        "boot_id": "cold-boot-happy",
        "libraries": {
            SHA256: SHA256,
            SHA1: {"name": SHA1, "algorithm": SHA1},
        },
        "initial": {
            f"{SHA256}:pcr0": z256.hex(),
            f"{SHA1}:pcr0": z1.hex(),
        },
        "events": [
            {
                "id": "e1",
                "kind": "normal",
                "register": "pcr0",
                "libraries": [SHA256, SHA1],
                "payload": payload1.hex(),
            },
            {"id": "m1", "kind": "marker", "note": "firmware marker"},
            {
                "id": "e2",
                "kind": "normal",
                "register": "pcr0",
                "libraries": [SHA256, SHA1],
                "digests": {
                    SHA256: d256_p2.hex(),
                    SHA1: d1_p2.hex(),
                },
            },
        ],
        "checkpoints": [
            {
                "id": "cp-after-e1",
                "after": 1,
                "signed": True,
                "values": {
                    f"{SHA256}:pcr0": extend(SHA256, z256, h(SHA256, payload1)).hex(),
                    f"{SHA1}:pcr0": extend(SHA1, z1, h(SHA1, payload1)).hex(),
                },
            },
            {
                "id": "cp-end",
                "signed": "signed",
                "values": {},
            },
        ],
    }
    # Fill cp-end expected values from the independent oracle.
    expected_final = oracle_replay(
        {SHA256: SHA256, SHA1: SHA1},
        {(SHA256, "pcr0"): z256, (SHA1, "pcr0"): z1},
        boot["events"],
    )
    boot["checkpoints"][1]["values"] = {
        f"{lib}:{reg}": value.hex() for (lib, reg), value in expected_final.items()
    }
    return boot, expected_final


class HappyPathTests(unittest.TestCase):
    def test_formula_matches_independent_oracle(self):
        boot, expected_final = build_dict_boot()
        report = verify_boot(boot)

        self.assertEqual(report.verdict_map(), {
            "cp-after-e1": Verdict.MATCH,
            "cp-end": Verdict.MATCH,
        })
        self.assertEqual(report.verdicts_zh(), {
            "cp-after-e1": "匹配",
            "cp-end": "匹配",
        })
        self.assertEqual(report.gaps, [])

        # Final coordinate states equal the independent oracle.
        final = {
            (state["library"], state["register"]): bytes.fromhex(state["value"])
            for state in report.coordinate_states
        }
        self.assertEqual(final, expected_final)

    def test_extension_effects_record_before_after_and_digest(self):
        boot, _ = build_dict_boot()
        report = verify_boot(boot)
        e1_record = report.event_records[0]
        self.assertEqual(e1_record.step, 1)
        self.assertEqual(e1_record.event_id, "e1")
        self.assertEqual(e1_record.kind, "normal")
        statuses = {(e.library, e.status): e for e in e1_record.effects}
        self.assertEqual(set(statuses), {(SHA256, "extended"), (SHA1, "extended")})

        eff256 = statuses[(SHA256, "extended")]
        z256 = zero_register(SHA256)
        self.assertEqual(eff256.before, z256.hex())
        self.assertEqual(eff256.event_digest, h(SHA256, b"bootloader-stage1").hex())
        self.assertEqual(
            eff256.after,
            extend(SHA256, z256, h(SHA256, b"bootloader-stage1")).hex(),
        )
        self.assertEqual(eff256.algorithm, SHA256)

    def test_marker_is_record_only(self):
        boot, _ = build_dict_boot()
        report = verify_boot(boot)
        marker_record = report.event_records[1]
        self.assertEqual(marker_record.kind, "marker")
        self.assertEqual(len(marker_record.effects), 1)
        self.assertEqual(marker_record.effects[0].status, "marker_only")
        self.assertIsNone(marker_record.effects[0].library)
        self.assertEqual(report.summary["marker_event_count"], 1)
        self.assertEqual(report.summary["normal_event_count"], 2)

    def test_report_is_json_serializable(self):
        boot, _ = build_dict_boot()
        report = verify_boot(boot)
        text = report.to_json(indent=2)
        decoded = json.loads(text)
        self.assertEqual(decoded["boot_id"], "cold-boot-happy")
        self.assertEqual(decoded["checkpoints"][0]["verdict"], "match")
        self.assertEqual(decoded["summary"]["verdict_counts"]["match"], 2)
        # to_dict is the same structure
        self.assertEqual(decoded["gaps"], [])

    def test_dataclass_api_with_bytes_and_tuple_coords(self):
        z = zero_register(SHA256)
        payload = b"api-payload"
        expected = extend(SHA256, z, h(SHA256, payload))
        boot = BootInput(
            boot_id="dataclass-api",
            libraries={"sha256": LibrarySpec(name="sha256", algorithm="sha256")},
            initial={("sha256", "pcr7"): z},
            events=[
                Event(
                    id="e1",
                    kind="normal",
                    register="pcr7",
                    libraries=["sha256"],
                    payload=payload,
                )
            ],
            checkpoints=[
                Checkpoint(
                    id="cp",
                    after=1,
                    signed=True,
                    values={("sha256", "pcr7"): expected},
                )
            ],
        )
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map(), {"cp": Verdict.MATCH})
        state = report.coordinate_states[0]
        self.assertEqual(state["value"], expected.hex())
        self.assertTrue(state["verifiable"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
