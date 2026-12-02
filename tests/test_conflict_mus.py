"""不可发布场景与极小冲突核（MUS）的实测验证。"""

from __future__ import annotations

import unittest

from supplychain import AuditModel, audit_media
from supplychain.solver import Problem

from tests._helpers import base_input


def _full_atom_ids(model: AuditModel) -> frozenset[str]:
    return frozenset(a.atom_id for a in Problem.build(model).atoms)


class ForbiddenObligationConflictTest(unittest.TestCase):
    def _unsat_data(self) -> dict:
        data = base_input()
        # libcrypto 唯一条款 gpl_only 带 copyleft，经静态并入传给 app；
        # app 两条款分别带 copyleft / proprietary_notice，二者冲突；
        # 同时全局禁用 copyleft，使两个选择都不可行。
        data["components"][1]["terms"] = [
            {"term_id": "gpl_only", "obligations": ["copyleft"]}
        ]
        data["components"][0]["terms"] = [
            {"term_id": "gpl_app", "obligations": ["copyleft"]},
            {"term_id": "proprietary", "obligations": ["proprietary_notice"]},
        ]
        data["rule_table"]["static_inclusion"] = ["copyleft"]
        data["conflicting_obligations"] = [
            ["copyleft", "proprietary_notice"]
        ]
        data["forbidden_obligations"] = ["copyleft"]
        data["relationships"] = [
            r
            for r in data["relationships"]
            if r["relation"] == "static_inclusion"
        ]
        return data

    def test_not_releasable(self) -> None:
        result = audit_media(self._unsat_data())
        self.assertFalse(result.releasable)
        self.assertTrue(result.minimal_core_verified)
        self.assertGreaterEqual(len(result.conflict_items), 1)

    def test_every_item_removal_resolves_conflict(self) -> None:
        data = self._unsat_data()
        model = AuditModel.from_dict(data)
        full = _full_atom_ids(model)
        result = audit_media(data)
        for item in result.conflict_items:
            self.assertTrue(
                item.removal_resolves,
                f"{item.atom_id} 标记未通过实测",
            )
            # 独立复核：从完整约束集删除该原子
            trial = Problem.build(model, full - {item.atom_id})
            self.assertTrue(
                trial.is_satisfiable(),
                f"删除 {item.atom_id} 后仍不可满足",
            )

    def test_file_atom_traceable_to_packaged_file(self) -> None:
        result = audit_media(self._unsat_data())
        file_items = [i for i in result.conflict_items if i.kind == "file"]
        self.assertTrue(file_items)
        for item in file_items:
            self.assertTrue(item.files)
            self.assertEqual(item.files[0]["package_id"], "pkg-server")
            self.assertTrue(item.files[0]["path"])

    def test_policy_item_traceable_to_files(self) -> None:
        result = audit_media(self._unsat_data())
        policy_items = [
            i for i in result.conflict_items if i.kind == "forbidden_policy"
        ]
        self.assertTrue(policy_items)
        # 禁用策略也要能追到携带该义务的实际打包文件
        for item in policy_items:
            paths = {(f["package_id"], f["path"]) for f in item.files}
            self.assertIn(("pkg-server", "lib/libcrypto.a"), paths)


class MutexDeadlockTest(unittest.TestCase):
    def _deadlock_data(self) -> dict:
        data = base_input()
        data["components"] = [
            {
                "component": "A",
                "version": "1",
                "terms": [
                    {
                        "term_id": "a1",
                        "obligations": [],
                        "incompatible_terms": ["B/1#b1", "B/1#b2"],
                    },
                    {"term_id": "a2", "obligations": []},
                ],
            },
            {
                "component": "B",
                "version": "1",
                "terms": [
                    {
                        "term_id": "b1",
                        "obligations": [],
                        "incompatible_terms": ["A/1#a2"],
                    },
                    {
                        "term_id": "b2",
                        "obligations": [],
                        "incompatible_terms": ["A/1#a2"],
                    },
                ],
            },
        ]
        data["packages"] = [
            {
                "package_id": "p",
                "files": [
                    {"path": "a", "component": "A", "version": "1"},
                    {"path": "b", "component": "B", "version": "1"},
                ],
            }
        ]
        data["relationships"] = []
        data["rule_table"] = {}
        data["conflicting_obligations"] = []
        data["forbidden_obligations"] = []
        return data

    def test_mutex_deadlock_mus(self) -> None:
        data = self._deadlock_data()
        model = AuditModel.from_dict(data)
        full = _full_atom_ids(model)
        result = audit_media(data)
        self.assertFalse(result.releasable)
        self.assertTrue(result.minimal_core_verified)
        kinds = {i.kind for i in result.conflict_items}
        self.assertIn("mutex", kinds)
        for item in result.conflict_items:
            self.assertTrue(
                Problem.build(model, full - {item.atom_id}).is_satisfiable()
            )

    def test_mutex_item_files_cover_both_versions(self) -> None:
        result = audit_media(self._deadlock_data())
        mutex_item = next(i for i in result.conflict_items if i.kind == "mutex")
        components = {f["component"] for f in mutex_item.files}
        self.assertEqual(components, {"A", "B"})


class RelationshipConflictTest(unittest.TestCase):
    def test_removing_relationship_resolves_propagation_conflict(self) -> None:
        data = base_input()
        # libcrypto 唯一条款带 copyleft；app 唯一条款带 proprietary_notice；
        # 冲突义务对 + 静态并入传递 -> 无解；删除关系边即解除
        data["components"][1]["terms"] = [
            {"term_id": "gpl_only", "obligations": ["copyleft"]}
        ]
        data["components"][0]["terms"] = [
            {"term_id": "proprietary", "obligations": ["proprietary_notice"]}
        ]
        data["components"][2]["terms"] = [
            {"term_id": "mit", "obligations": []}
        ]
        data["rule_table"]["static_inclusion"] = ["copyleft"]
        data["rule_table"]["dynamic_linking"] = []
        data["conflicting_obligations"] = [
            ["copyleft", "proprietary_notice"]
        ]
        data["forbidden_obligations"] = []
        data["relationships"] = [
            r
            for r in data["relationships"]
            if r["relation"] == "static_inclusion"
        ]
        model = AuditModel.from_dict(data)
        full = _full_atom_ids(model)
        result = audit_media(data)
        self.assertFalse(result.releasable)
        self.assertTrue(result.minimal_core_verified)

        rel_items = [i for i in result.conflict_items if i.kind == "relationship"]
        self.assertTrue(rel_items, "冲突核应包含关系边原子")
        for item in rel_items:
            self.assertTrue(
                Problem.build(model, full - {item.atom_id}).is_satisfiable()
            )
            ev = item.evidence
            self.assertEqual(ev["upper"], {"component": "app", "version": "1.0"})
            self.assertEqual(
                ev["lower"], {"component": "libcrypto", "version": "2.1"}
            )


class SingleTermPropagationTest(unittest.TestCase):
    def test_single_term_version_conflict_yields_verified_core(self) -> None:
        data = base_input()
        # util 只有一个条款且带 copyleft；app 唯一条款带 proprietary_notice，
        # 经静态/动态规则组合产生冲突时仍能给出经过实测的冲突核
        data["components"][2]["terms"] = [
            {"term_id": "only", "obligations": ["copyleft"]}
        ]
        data["components"][0]["terms"] = [
            {"term_id": "only", "obligations": ["proprietary_notice"]}
        ]
        data["rule_table"]["dynamic_linking"] = ["copyleft"]
        data["rule_table"]["separate_process"] = []
        data["conflicting_obligations"] = [
            ["copyleft", "proprietary_notice"]
        ]
        model = AuditModel.from_dict(data)
        full = _full_atom_ids(model)
        result = audit_media(data)
        self.assertFalse(result.releasable)
        self.assertTrue(result.minimal_core_verified)
        for item in result.conflict_items:
            self.assertTrue(
                Problem.build(model, full - {item.atom_id}).is_satisfiable()
            )


if __name__ == "__main__":
    unittest.main()
