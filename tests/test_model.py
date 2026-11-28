"""合成状态表模型的静态校验测试。"""

from __future__ import annotations

import copy
import unittest

from handover_acceptance.model import State, ValidationError


def minimal_state() -> dict:
    return {
        "schema_version": 1,
        "device_id": "dev-1",
        "pages": [
            {"page_id": "p1", "total_fields": 4, "internal_ranges": [[2, 3]]},
            {
                "page_id": "p2",
                "total_fields": 3,
                "internal_ranges": [],
                "required_accessory": "dock",
            },
        ],
        "modes": [
            {
                "mode_id": "normal",
                "safe": False,
                "inherits": [],
                "inherit_detail": "public",
                "page_grants": [
                    {"page_id": "p1", "detail": "full"},
                    {"page_id": "p2", "detail": "public"},
                ],
            },
            {
                "mode_id": "safe",
                "safe": True,
                "inherits": ["normal"],
                "inherit_detail": "public",
                "page_grants": [],
            },
        ],
        "boot_defaults": {"soft_reset": "safe", "hard_reset": "normal"},
        "accessories": [{"accessory_id": "dock", "mounted": True}],
        "role_claims": [{"claim_id": "c1", "roles": ["r1"]}],
        "switch_rules": [
            {
                "from_mode": "safe",
                "event": "soft_reset",
                "to_mode": "safe",
                "roles": None,
            }
        ],
        "approved_processes": [
            {
                "process_id": "proc-1",
                "role_claim": "c1",
                "entry_mode": "safe",
                "reset_event": "soft_reset",
                "hot_unplug": None,
                "events": ["soft_reset"],
                "approved_pages": ["p1"],
            }
        ],
    }


class StateValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.data = minimal_state()

    def test_build_valid_state(self) -> None:
        state = State.build(self.data)
        self.assertEqual(state.device_id, "dev-1")
        self.assertEqual(set(state.pages), {"p1", "p2"})
        self.assertEqual(set(state.modes), {"normal", "safe"})

    def test_root_must_be_object(self) -> None:
        with self.assertRaises(ValidationError):
            State.build([])  # type: ignore[arg-type]

    def test_missing_device_id(self) -> None:
        del self.data["device_id"]
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_duplicate_page_id(self) -> None:
        self.data["pages"].append(
            {"page_id": "p1", "total_fields": 2, "internal_ranges": []}
        )
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_internal_range_out_of_bounds(self) -> None:
        self.data["pages"][0]["internal_ranges"] = [[4, 9]]
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_bad_total_fields(self) -> None:
        self.data["pages"][0]["total_fields"] = 0
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_mode_grants_unknown_page(self) -> None:
        self.data["modes"][0]["page_grants"].append(
            {"page_id": "ghost", "detail": "public"}
        )
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_duplicate_page_grant(self) -> None:
        self.data["modes"][0]["page_grants"].append(
            {"page_id": "p1", "detail": "public"}
        )
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_invalid_detail_value(self) -> None:
        self.data["modes"][0]["page_grants"][0]["detail"] = "secret"
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_inheritance_unknown_parent(self) -> None:
        self.data["modes"][1]["inherits"] = ["ghost"]
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_inheritance_cycle_rejected(self) -> None:
        self.data["modes"][0]["inherits"] = ["safe"]
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_boot_default_unknown_mode(self) -> None:
        self.data["boot_defaults"]["soft_reset"] = "ghost"
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_boot_default_unknown_event(self) -> None:
        self.data["boot_defaults"]["warm_reset"] = "safe"
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_switch_rule_unknown_mode_and_duplicate(self) -> None:
        bad = copy.deepcopy(self.data)
        bad["switch_rules"][0]["to_mode"] = "ghost"
        with self.assertRaises(ValidationError):
            State.build(bad)

        duplicate = copy.deepcopy(self.data)
        duplicate["switch_rules"].append(
            {
                "from_mode": "safe",
                "event": "soft_reset",
                "to_mode": "normal",
                "roles": None,
            }
        )
        with self.assertRaises(ValidationError):
            State.build(duplicate)

    def test_process_unknown_references(self) -> None:
        cases = [
            ("role_claim", "ghost"),
            ("entry_mode", "ghost"),
            ("hot_unplug", "ghost"),
        ]
        for key, value in cases:
            bad = copy.deepcopy(self.data)
            bad["approved_processes"][0][key] = value
            with self.assertRaises(ValidationError):
                State.build(bad)

    def test_process_bad_reset_event(self) -> None:
        self.data["approved_processes"][0]["reset_event"] = "warm_reset"
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_process_unknown_approved_page(self) -> None:
        self.data["approved_processes"][0]["approved_pages"].append("ghost")
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_page_requires_unknown_accessory(self) -> None:
        self.data["accessories"] = []
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_duplicate_process_id(self) -> None:
        self.data["approved_processes"].append(
            copy.deepcopy(self.data["approved_processes"][0])
        )
        with self.assertRaises(ValidationError):
            State.build(self.data)

    def test_duplicate_role_claim(self) -> None:
        self.data["role_claims"].append(
            {"claim_id": "c1", "roles": ["r2"]}
        )
        with self.assertRaises(ValidationError):
            State.build(self.data)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
