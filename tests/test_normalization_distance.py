"""规范化键与题面受限换位距离的测试（含 Unicode 边界）。"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dictionary_index import (  # noqa: E402
    InvalidDistanceError,
    edit_distance,
    normalize_key,
    validate_max_distance,
)


class NormalizeKeyTests(unittest.TestCase):
    def test_prompt_examples(self):
        # 题面建表五行的检索键：先 casefold 再 NFC。
        self.assertEqual(normalize_key("CA"), "ca")
        self.assertEqual(normalize_key("ca"), "ca")
        self.assertEqual(normalize_key("AC"), "ac")
        self.assertEqual(normalize_key("ac"), "ac")
        self.assertEqual(normalize_key("abc"), "abc")
        self.assertEqual(normalize_key("cab"), "cab")

    def test_casefold_before_nfc(self):
        # ß 的完整大小写折叠展开为 ss。
        self.assertEqual(normalize_key("STRAßE"), "strasse")
        self.assertEqual(len(normalize_key("STRAßE")), 7)

    def test_nfc_equivalence_of_composed_and_decomposed(self):
        composed = "école"          # é 为单个码点 U+00E9
        decomposed = "école"       # e + 组合重音 U+0301
        self.assertEqual(normalize_key(composed), normalize_key(decomposed))
        self.assertEqual(normalize_key(decomposed), "école")

    def test_casefold_then_nfc_idempotent(self):
        for word in ["CA", "ac", "Straße", "İstanbul", "ΦΩΣ", "  "]:
            key = normalize_key(word)
            self.assertEqual(normalize_key(key), key)

    def test_non_string_rejected(self):
        with self.assertRaises(TypeError):
            normalize_key(123)  # type: ignore[arg-type]


class EditDistanceRuleTests(unittest.TestCase):
    def test_identical_and_empty(self):
        self.assertEqual(edit_distance("", ""), 0)
        self.assertEqual(edit_distance("ca", "ca"), 0)
        self.assertEqual(edit_distance("abc", "abc"), 0)
        self.assertEqual(edit_distance("abc", ""), 3)
        self.assertEqual(edit_distance("", "abc"), 3)

    def test_insert_delete_substitute_cost_one(self):
        self.assertEqual(edit_distance("ca", "cab"), 1)   # 末尾插入 b
        self.assertEqual(edit_distance("cab", "ca"), 1)     # 删除 b
        self.assertEqual(edit_distance("ca", "xa"), 1)      # 替换 c->x
        self.assertEqual(edit_distance("kitten", "sitting"), 3)

    def test_adjacent_transposition_prefix_tail_rule(self):
        # ca <-> ac：两前缀末两字交叉相等，换位代价 1。
        self.assertEqual(edit_distance("ca", "ac"), 1)
        self.assertEqual(edit_distance("ac", "ca"), 1)
        # 非 BMP 码点按码点计数：两个码点的相邻换位同样代价 1。
        self.assertEqual(edit_distance("a\U0001F600", "\U0001F600a"), 1)

    def test_prompt_critical_case_ca_vs_abc_is_three(self):
        # 题面明确规定：换位仅在两个前缀末两字交叉相等时，按截去末两字 +1
        # 计入。"ca" 与 "abc" 在该受限递推下距离为 3（不是 2），
        # 因此距离上限放宽到 2 时，行 40（abc）仍必须被排除。
        self.assertEqual(edit_distance("ca", "abc"), 3)
        self.assertEqual(edit_distance("abc", "ca"), 3)

    def test_transposition_inside_overlap_not_double_counted_as_two(self):
        # "abc" -> "bac" 是首两字相邻换位：末两字规则在比较 "ab"/"ba"
        # 的前缀格上命中，整串距离为 1。
        self.assertEqual(edit_distance("abc", "bac"), 1)
        # "abc" -> "acb" 是末两字换位：距离 1。
        self.assertEqual(edit_distance("abc", "acb"), 1)

    def test_distance_matches_independent_reference_dp(self):
        # 用一份独立书写的完整 DP（同样的题面换位规则）交叉核对若干串。
        def reference(a: str, b: str) -> int:
            m, n = len(a), len(b)
            d = [[0] * (n + 1) for _ in range(m + 1)]
            d[0] = list(range(n + 1))
            for i in range(m + 1):
                d[i][0] = i
            for i in range(1, m + 1):
                for j in range(1, n + 1):
                    d[i][j] = min(
                        d[i - 1][j] + 1,
                        d[i][j - 1] + 1,
                        d[i - 1][j - 1] + (a[i - 1] != b[j - 1]),
                    )
                    if (
                        i >= 2 and j >= 2
                        and a[i - 1] == b[j - 2]
                        and a[i - 2] == b[j - 1]
                    ):
                        d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
            return d[m][n]

        pairs = [
            ("", "abc"), ("ca", "abc"), ("ca", "ac"), ("cab", "acb"),
            ("abc", "bca"), ("hello", "helo"), ("revision", "revisoin"),
            ("_unicode_é", "unicode_é"), ("x", "yz"), ("abcd", "badc"),
        ]
        for a, b in pairs:
            self.assertEqual(edit_distance(a, b), reference(a, b), msg=(a, b))


class MaxDistanceValidationTests(unittest.TestCase):
    def test_accepted_range(self):
        for cap in (0, 1, 2, 3):
            self.assertEqual(validate_max_distance(cap), cap)

    def test_out_of_range(self):
        for bad in (-1, 4, 100):
            with self.assertRaises(InvalidDistanceError):
                validate_max_distance(bad)

    def test_wrong_type(self):
        for bad in (1.0, "1", None, True, False):
            with self.assertRaises((InvalidDistanceError, TypeError)):
                validate_max_distance(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
