"""声明数最小化优化目标的测试。"""

from __future__ import annotations

import itertools
import unittest

from supplychain import AuditModel, audit_media
from supplychain.solver import Problem

from tests._helpers import base_input


class NoticeOptimizationTest(unittest.TestCase):
    def test_base_case_minimizes_to_two_notices(self) -> None:
        result = audit_media(base_input())
        self.assertTrue(result.releasable)
        # 所有可行解都至少需要 notice_copyright 与 patent_grant 两种声明
        self.assertEqual(result.distinct_notice_count, 2)

    def test_cost_matches_union_of_package_notices(self) -> None:
        result = audit_media(base_input())
        union: set[str] = set()
        for pkg in result.package_notices:
            union.update(pkg.notice_ids)
        self.assertEqual(len(union), result.distinct_notice_count)

    def test_prefers_term_with_no_obligation_over_paid_one(self) -> None:
        data = base_input()
        # 每个组件都增加零义务条款；给 app 原 eula 附加一种声明，
        # 使"全部选零义务条款"成为严格最优（全局 0 种声明）
        data["components"][0]["terms"][0]["obligations"] = [
            "notice_copyright",
            "eula_extra",
        ]
        data["components"][0]["terms"].append(
            {"term_id": "public_domain", "obligations": []}
        )
        data["components"][1]["terms"].append(
            {"term_id": "free_license", "obligations": []}
        )
        data["components"][2]["terms"].append(
            {"term_id": "free_license", "obligations": []}
        )
        data["notices"]["eula_extra"] = "EULA 附加声明"
        result = audit_media(data)
        self.assertTrue(result.releasable)
        app = next(c for c in result.choices if c.component == "app")
        self.assertEqual(app.term_id, "public_domain")
        self.assertEqual(result.distinct_notice_count, 0)
        for pkg in result.package_notices:
            self.assertEqual(pkg.notice_ids, ())

    def test_shared_obligation_counts_as_single_notice(self) -> None:
        data = base_input()
        # 所有组件所有条款都只带 notice_copyright 一种义务
        for comp in data["components"]:
            for term in comp["terms"]:
                term["obligations"] = ["notice_copyright"]
        result = audit_media(data)
        self.assertTrue(result.releasable)
        self.assertEqual(result.distinct_notice_count, 1)
        for pkg in result.package_notices:
            self.assertEqual(pkg.notice_ids, ("notice_copyright",))

    def test_optimality_matches_brute_force(self) -> None:
        """对小规模实例穷举全部条款组合，核对最小声明数完全一致。"""
        data = base_input()
        # 裁剪到 2 个版本、每版本 2 条款，组合空间 4
        data["packages"] = [
            {
                "package_id": "only",
                "files": [
                    {"path": "a", "component": "app", "version": "1.0"},
                    {
                        "path": "l",
                        "component": "libcrypto",
                        "version": "2.1",
                    },
                ],
            }
        ]
        data["relationships"] = [
            {
                "relation": "static_inclusion",
                "upper": {"component": "app", "version": "1.0"},
                "lower": {"component": "libcrypto", "version": "2.1"},
            }
        ]

        model = AuditModel.from_dict(data)
        result = audit_media(data)
        self.assertTrue(result.releasable)

        problem = Problem.build(model)
        brute_costs: list[int] = []
        for app_term, lib_term in itertools.product(
            ("eula", "oss"), ("apache", "gpl")
        ):
            assignment = {
                problem.var_index[(("app", "1.0"), "eula")]: app_term == "eula",
                problem.var_index[(("app", "1.0"), "oss")]: app_term == "oss",
                problem.var_index[(("libcrypto", "2.1"), "apache")]: (
                    lib_term == "apache"
                ),
                problem.var_index[(("libcrypto", "2.1"), "gpl")]: (
                    lib_term == "gpl"
                ),
            }
            if problem._consistent_with({}, assignment):
                brute_costs.append(problem._notice_cost(assignment))
        self.assertTrue(brute_costs, "穷举至少应存在一个可行解")
        self.assertEqual(result.distinct_notice_count, min(brute_costs))


if __name__ == "__main__":
    unittest.main()
