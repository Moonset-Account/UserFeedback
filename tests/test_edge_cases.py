"""边界与交错情况：空介质、无文件包、多包交错、无义务条款。"""

from __future__ import annotations

import unittest

from supplychain import audit_media

from tests._helpers import base_input


class EmptyMediaTest(unittest.TestCase):
    def test_no_packages_is_releasable_with_empty_outputs(self) -> None:
        data = base_input()
        data["packages"] = []
        result = audit_media(data)
        self.assertTrue(result.releasable)
        self.assertEqual(result.choices, ())
        self.assertEqual(result.package_notices, ())
        self.assertEqual(result.distinct_notice_count, 0)
        self.assertEqual(result.conflict_items, ())

    def test_package_without_files_has_empty_notices(self) -> None:
        data = base_input()
        data["packages"].append({"package_id": "pkg-empty", "files": []})
        result = audit_media(data)
        self.assertTrue(result.releasable)
        empty = next(
            p for p in result.package_notices if p.package_id == "pkg-empty"
        )
        self.assertEqual(empty.notice_ids, ())
        self.assertEqual(empty.entries, ())


class InterleavingTest(unittest.TestCase):
    def test_three_packages_share_versions_still_one_choice_each(self) -> None:
        data = base_input()
        data["packages"].append(
            {
                "package_id": "pkg-cloud",
                "files": [
                    {
                        "path": "cloud/app",
                        "component": "app",
                        "version": "1.0",
                    },
                    {
                        "path": "cloud/libcrypto.a",
                        "component": "libcrypto",
                        "version": "2.1",
                    },
                ],
            }
        )
        result = audit_media(data)
        self.assertTrue(result.releasable)
        for component in ("app", "libcrypto", "util"):
            choices = [c for c in result.choices if c.component == component]
            self.assertEqual(len(choices), 1, f"{component} 出现了多套条款选择")
        app = next(c for c in result.choices if c.component == "app")
        self.assertEqual(
            sorted(app.packages),
            ["pkg-cloud", "pkg-desktop", "pkg-server"],
        )

    def test_same_file_path_different_packages_independent(self) -> None:
        data = base_input()
        data["packages"][1]["files"].append(
            {
                "path": "bin/app",  # 与 pkg-server 内同名路径
                "component": "util",
                "version": "0.9",
            }
        )
        result = audit_media(data)
        self.assertTrue(result.releasable)
        self.assertEqual(len(result.choices), 3)

    def test_version_not_packaged_has_no_choice(self) -> None:
        # 定义了组件但没有任何文件打包它：不产生选择变量与声明
        data = base_input()
        data["components"].append(
            {
                "component": "unused",
                "version": "9",
                "terms": [
                    {"term_id": "t", "obligations": ["copyleft"]},
                ],
            }
        )
        data["relationships"].append(
            {
                "relation": "static_inclusion",
                "upper": {"component": "app", "version": "1.0"},
                "lower": {"component": "unused", "version": "9"},
            }
        )
        result = audit_media(data)
        self.assertTrue(result.releasable)
        self.assertFalse(
            any(c.component == "unused" for c in result.choices)
        )


class ZeroObligationTermTest(unittest.TestCase):
    def test_term_without_obligations_needs_no_notice(self) -> None:
        data = base_input()
        for comp in data["components"]:
            comp["terms"] = [
                {"term_id": "free", "obligations": []},
            ]
        result = audit_media(data)
        self.assertTrue(result.releasable)
        self.assertEqual(result.distinct_notice_count, 0)
        for pkg in result.package_notices:
            self.assertEqual(pkg.notice_ids, ())

    def test_unmapped_obligation_uses_obligation_id_as_notice_id(self) -> None:
        data = base_input()
        data["notices"] = {}
        result = audit_media(data)
        self.assertTrue(result.releasable)
        ids = {n for p in result.package_notices for n in p.notice_ids}
        self.assertIn("notice_copyright", ids)
        entry = result.package_notices[0].entries[0]
        self.assertIsNone(entry.notice_text)
        self.assertEqual(entry.notice_id, entry.obligations[0])


if __name__ == "__main__":
    unittest.main()
