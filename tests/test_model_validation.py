"""输入模型的结构、引用与环校验。"""

from __future__ import annotations

import unittest

from supplychain import AuditModel, ModelError

from tests._helpers import base_input


class ModelValidationTest(unittest.TestCase):
    def test_valid_input_builds(self) -> None:
        model = AuditModel.from_dict(base_input())
        self.assertEqual(len(model.components), 3)
        self.assertEqual(len(model.packages), 2)
        self.assertEqual(len(model.relationships), 3)
        self.assertEqual(
            model.present_versions,
            frozenset(
                {
                    ("app", "1.0"),
                    ("libcrypto", "2.1"),
                    ("util", "0.9"),
                }
            ),
        )

    def test_duplicate_component_version_rejected(self) -> None:
        data = base_input()
        data["components"].append(
            {"component": "app", "version": "1.0", "terms": [{"term_id": "x"}]}
        )
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_duplicate_term_id_rejected(self) -> None:
        data = base_input()
        data["components"][0]["terms"][1]["term_id"] = "eula"
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_empty_terms_rejected(self) -> None:
        data = base_input()
        data["components"][0]["terms"] = []
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_unknown_mutex_reference_rejected(self) -> None:
        data = base_input()
        data["components"][0]["terms"][0]["incompatible_terms"] = ["ghost/9#x"]
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_file_reference_unknown_component_rejected(self) -> None:
        data = base_input()
        data["packages"][0]["files"].append(
            {"path": "x", "component": "nope", "version": "1"}
        )
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_duplicate_path_in_package_rejected(self) -> None:
        data = base_input()
        data["packages"][0]["files"].append(
            {"path": "bin/app", "component": "util", "version": "0.9"}
        )
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_same_path_in_two_packages_allowed(self) -> None:
        data = base_input()
        data["packages"][1]["files"].append(
            {"path": "bin/app", "component": "util", "version": "0.9"}
        )
        model = AuditModel.from_dict(data)  # 不抛异常即可
        self.assertIn(("util", "0.9"), model.present_versions)

    def test_unknown_relation_type_rejected(self) -> None:
        data = base_input()
        data["relationships"][0]["relation"] = "magic"
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_relationship_endpoint_rejected(self) -> None:
        data = base_input()
        data["relationships"][0]["lower"] = {"component": "x", "version": "1"}
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_self_relationship_rejected(self) -> None:
        data = base_input()
        data["relationships"][0]["lower"] = {"component": "app", "version": "1.0"}
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_cyclic_relationships_rejected(self) -> None:
        data = base_input()
        data["relationships"].append(
            {
                "relation": "dynamic_linking",
                "upper": {"component": "libcrypto", "version": "2.1"},
                "lower": {"component": "app", "version": "1.0"},
            }
        )
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_bad_conflict_pair_rejected(self) -> None:
        data = base_input()
        data["conflicting_obligations"] = [["only-one"]]
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_rule_table_unknown_relation_rejected(self) -> None:
        data = base_input()
        data["rule_table"]["magic"] = []
        with self.assertRaises(ModelError):
            AuditModel.from_dict(data)

    def test_non_dict_input_rejected(self) -> None:
        with self.assertRaises(ModelError):
            AuditModel.from_dict([])  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
