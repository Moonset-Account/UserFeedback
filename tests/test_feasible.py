"""可发布正常场景：可行性、跨包一致性、义务传递。"""

from __future__ import annotations

import unittest

from supplychain import audit_media

from tests._helpers import base_input


def strict_optimal_input() -> dict:
    """在基线数据上让带 copyleft 的条款额外携带一种声明义务。

    这样 apache / eula / mit 组合成为唯一的最小声明解，测试可以稳定
    断言具体条款，而不依赖求解器在同成本解之间的遍历顺序。
    """
    data = base_input()
    data["components"][1]["terms"][1]["obligations"] = [
        "copyleft",
        "notice_copyright",
        "gpl_notice",
    ]
    data["components"][0]["terms"][1]["obligations"] = [
        "notice_copyright",
        "copyleft",
        "gpl_notice",
    ]
    data["notices"]["gpl_notice"] = "GPL 附加声明"
    return data


class FeasibleAuditTest(unittest.TestCase):
    def setUp(self) -> None:
        self.data = strict_optimal_input()
        self.result = audit_media(self.data)

    def test_releasable(self) -> None:
        self.assertTrue(self.result.releasable)
        self.assertEqual(self.result.conflict_items, ())

    def test_every_present_version_has_one_choice(self) -> None:
        keys = {(c.component, c.version) for c in self.result.choices}
        self.assertEqual(
            keys,
            {("app", "1.0"), ("libcrypto", "2.1"), ("util", "0.9")},
        )

    def test_same_version_in_two_packages_uses_one_term(self) -> None:
        # app/1.0 同时出现在两个安装包，只能出现一次选择，且证据含两个包
        app_choices = [c for c in self.result.choices if c.component == "app"]
        self.assertEqual(len(app_choices), 1)
        self.assertEqual(
            sorted(app_choices[0].packages), ["pkg-desktop", "pkg-server"]
        )
        util_choices = [c for c in self.result.choices if c.component == "util"]
        self.assertEqual(len(util_choices), 1)
        self.assertEqual(
            sorted(util_choices[0].packages), ["pkg-desktop", "pkg-server"]
        )

    def test_static_inclusion_propagates_obligations(self) -> None:
        # 严格最优解中 libcrypto 选 apache，patent_grant 经静态并入传到 app
        choice_lib = next(
            c for c in self.result.choices if c.component == "libcrypto"
        )
        self.assertEqual(choice_lib.term_id, "apache")
        choice_app = next(c for c in self.result.choices if c.component == "app")
        self.assertIn("patent_grant", choice_app.effective_obligations)
        self.assertNotIn("patent_grant", choice_app.own_obligations)

    def test_no_version_holds_conflicting_pair(self) -> None:
        # 任何组件版本的有效义务都不得同时包含冲突义务对
        for choice in self.result.choices:
            self.assertFalse(
                {"copyleft", "patent_grant"}.issubset(
                    choice.effective_obligations
                )
            )

    def test_every_package_lists_notices(self) -> None:
        by_id = {p.package_id: p for p in self.result.package_notices}
        self.assertEqual(set(by_id), {"pkg-server", "pkg-desktop"})
        # desktop 不含 libcrypto 文件，但 app 经传递持有 patent_grant，
        # 因此 desktop 也必须附专利声明
        desktop_ids = set(by_id["pkg-desktop"].notice_ids)
        self.assertIn("patent_grant", desktop_ids)
        self.assertIn("notice_copyright", desktop_ids)
        # desktop 不含 libcrypto 文件，不直接出现 libcrypto 的来源条目
        sources = {
            (s["component"], s["version"])
            for e in by_id["pkg-desktop"].entries
            for s in e.sources
        }
        self.assertNotIn(("libcrypto", "2.1"), sources)

    def test_propagation_source_recorded(self) -> None:
        desktop = next(
            p for p in self.result.package_notices if p.package_id == "pkg-desktop"
        )
        patent_entry = next(
            e for e in desktop.entries if e.notice_id == "patent_grant"
        )
        source = patent_entry.sources[0]
        self.assertEqual(source["component"], "app")
        self.assertEqual(
            source["propagated_from"],
            {"component": "libcrypto", "version": "2.1"},
        )

    def test_notice_text_attached(self) -> None:
        server = next(
            p for p in self.result.package_notices if p.package_id == "pkg-server"
        )
        texts = {e.notice_id: e.notice_text for e in server.entries}
        self.assertEqual(texts["notice_copyright"], "版权声明")
        self.assertEqual(texts["patent_grant"], "专利授权声明")


class PropagationBlockingTest(unittest.TestCase):
    def test_dynamic_linking_does_not_propagate_copyleft(self) -> None:
        data = strict_optimal_input()
        # 让 util 携带 copyleft；只保留动态链接边，且规则表不传 copyleft
        data["relationships"] = [
            r
            for r in data["relationships"]
            if r["relation"] == "dynamic_linking"
        ]
        data["rule_table"]["dynamic_linking"] = ["notice_copyright"]
        data["components"][2]["terms"][0]["obligations"] = [
            "notice_copyright",
            "copyleft",
        ]
        result = audit_media(data)
        self.assertTrue(result.releasable)
        app = next(c for c in result.choices if c.component == "app")
        self.assertNotIn("copyleft", app.effective_obligations)
        # util 自身仍持有 copyleft
        util = next(c for c in result.choices if c.component == "util")
        self.assertIn("copyleft", util.effective_obligations)

    def test_rule_table_switch_blocks_propagation(self) -> None:
        data = strict_optimal_input()
        # 静态并入规则表关闭 patent_grant 后，app 不再有效持有该义务
        data["rule_table"]["static_inclusion"] = [
            "copyleft",
            "notice_copyright",
        ]
        result = audit_media(data)
        self.assertTrue(result.releasable)
        app = next(c for c in result.choices if c.component == "app")
        self.assertNotIn("patent_grant", app.effective_obligations)

    def test_transitive_propagation_through_chain(self) -> None:
        data = strict_optimal_input()
        # 新增底层 kernel，libcrypto 静态并入它；copyleft 可沿链传到 app
        data["components"].append(
            {
                "component": "kernel",
                "version": "3",
                "terms": [
                    {
                        "term_id": "gpl",
                        "obligations": ["copyleft", "gpl_notice"],
                    },
                    {
                        "term_id": "bsd",
                        "obligations": ["notice_copyright"],
                    },
                ],
            }
        )
        data["packages"][0]["files"].append(
            {"path": "lib/kernel.o", "component": "kernel", "version": "3"}
        )
        data["relationships"].append(
            {
                "relation": "static_inclusion",
                "upper": {"component": "libcrypto", "version": "2.1"},
                "lower": {"component": "kernel", "version": "3"},
            }
        )
        # kernel 选 gpl：copyleft 沿链传到 app，与 libcrypto apache 传来的
        # patent_grant 在 app 上构成冲突 -> 该选择不可行，唯一可行解选 bsd
        result = audit_media(data)
        self.assertTrue(result.releasable)
        kernel = next(c for c in result.choices if c.component == "kernel")
        self.assertEqual(kernel.term_id, "bsd")


if __name__ == "__main__":
    unittest.main()
