"""前缀扫描规划器的单元测试。

覆盖：正常场景、题面要求的边界与交错情况——
- 合并规则（最长优先）导致同一字面前缀落在不相邻的权重区间（c 与 ch）；
- 合并规则互为前缀（ch 是 chh 的前缀）时的边界枚举；
- 展开权重碰巧相同不能被当成原文命中；
- 转义、任意单字符、任意长后缀；
- 索引以原文和行号打破同序；
- 无匹配可能的整段被跳过。
"""

import unittest

from prefix_scan_planner import (
    ANY_MANY,
    ANY_ONE,
    LIT,
    Collation,
    ScanRange,
    TextIndex,
    literal_prefix,
    match_tokens,
    parse_pattern,
    plan_scan,
    scan,
)


def make_basic_collation():
    """基础排序规则：a..h + x；ch 合并为权重 50；x 展开为 (1, 2)（即 a、b 的权重）。"""
    return Collation(
        "abcdefghx",
        contractions={"ch": 50},
        expansions={"x": (1, 2)},
    )


def make_nested_contraction_collation():
    """ch 与 chh 互为前缀的合并规则，用于测试最长优先与边界枚举。

    da 的权重 55 落在 ch(50) 与 chh(60) 之间，使两者的索引区间不相邻。
    """
    return Collation("abcdefgh", contractions={"ch": 50, "chh": 60, "da": 55})


class TestSortKey(unittest.TestCase):
    def test_base_weights(self):
        coll = make_basic_collation()
        self.assertEqual(coll.sort_key("a"), (1,))
        self.assertEqual(coll.sort_key("c"), (3,))
        self.assertEqual(coll.sort_key("hx"), (8, 1, 2))

    def test_contraction_merges_to_single_weight(self):
        coll = make_basic_collation()
        self.assertEqual(coll.sort_key("ch"), (50,))
        self.assertEqual(coll.sort_key("ach"), (1, 50))
        self.assertEqual(coll.sort_key("ca"), (3, 1))

    def test_longest_first_contraction(self):
        coll = make_nested_contraction_collation()
        self.assertEqual(coll.sort_key("chh"), (60,))       # 最长优先取 chh
        self.assertEqual(coll.sort_key("chha"), (60, 1))
        self.assertEqual(coll.sort_key("ch"), (50,))
        self.assertEqual(coll.sort_key("chah"), (50, 1, 8))  # cha 不是规则
        self.assertEqual(coll.sort_key("da"), (55,))         # da 整体合并

    def test_expansion_produces_multiple_weights(self):
        coll = make_basic_collation()
        self.assertEqual(coll.sort_key("x"), (1, 2))
        self.assertEqual(coll.sort_key("ax"), (1, 1, 2))

    def test_empty_expansion_rejected(self):
        # 约定每项映射至少产出一个权重
        with self.assertRaises(ValueError):
            Collation("ab", expansions={"a": ()})

    def test_unknown_char_rejected(self):
        coll = make_basic_collation()
        with self.assertRaises(ValueError):
            coll.sort_key("az")

    def test_invalid_construction(self):
        with self.assertRaises(ValueError):
            Collation("")  # 空字符表
        with self.assertRaises(ValueError):
            Collation("aba")  # 重复字符
        with self.assertRaises(ValueError):
            Collation("ab", contractions={"c": 5})  # 单字符 token
        with self.assertRaises(ValueError):
            Collation("ab", contractions={"az": 5})  # 含表外字符
        with self.assertRaises(ValueError):
            Collation("ab", expansions={"z": (1,)})  # 表外字符


class TestIndexOrder(unittest.TestCase):
    def test_sorted_by_weights_then_text_then_rowid(self):
        coll = make_basic_collation()
        # "x" 与 "ab" 权重同为 (1, 2)，靠原文打破同序；同原文靠行号。
        idx = TextIndex(coll, [(5, "x"), (3, "ab"), (7, "ab"), (9, "b")])
        # 权重 (1,2) 的行在前（同权重按原文 "ab"<"x"，同原文按行号 3<7），
        # 权重 (2,) 的 "b" 排在最后。
        self.assertEqual(
            [(text, rowid) for _, text, rowid in idx.entries],
            [("ab", 3), ("ab", 7), ("x", 5), ("b", 9)],
        )


class TestPatternParsing(unittest.TestCase):
    def test_plain_literal(self):
        self.assertEqual(
            parse_pattern("abc"), [(LIT, "a"), (LIT, "b"), (LIT, "c")]
        )

    def test_wildcards(self):
        self.assertEqual(
            parse_pattern("a?b*"),
            [(LIT, "a"), (ANY_ONE, ""), (LIT, "b"), (ANY_MANY, "")],
        )

    def test_escapes(self):
        self.assertEqual(parse_pattern(r"a\*b"), [(LIT, "a"), (LIT, "*"), (LIT, "b")])
        self.assertEqual(parse_pattern(r"\?"), [(LIT, "?")])
        self.assertEqual(parse_pattern("\\\\"), [(LIT, "\\")])

    def test_dangling_escape_rejected(self):
        with self.assertRaises(ValueError):
            parse_pattern("ab\\")

    def test_literal_prefix_extraction(self):
        self.assertEqual(literal_prefix(parse_pattern("abc*")), "abc")
        self.assertEqual(literal_prefix(parse_pattern("ab?c")), "ab")
        self.assertEqual(literal_prefix(parse_pattern("*abc")), "")
        self.assertEqual(literal_prefix(parse_pattern("")), "")


class TestMatchTokens(unittest.TestCase):
    def test_literal_and_wildcards(self):
        self.assertTrue(match_tokens(parse_pattern("abc"), "abc"))
        self.assertFalse(match_tokens(parse_pattern("abc"), "abd"))
        self.assertTrue(match_tokens(parse_pattern("a?c"), "abc"))
        self.assertFalse(match_tokens(parse_pattern("a?c"), "ac"))    # ? 必须吃一个字符
        self.assertFalse(match_tokens(parse_pattern("a?c"), "abbc"))  # ? 只能吃一个
        self.assertTrue(match_tokens(parse_pattern("a*"), "a"))
        self.assertTrue(match_tokens(parse_pattern("a*c"), "abbbc"))
        self.assertTrue(match_tokens(parse_pattern("*"), "anything"))
        self.assertTrue(match_tokens(parse_pattern("*"), ""))
        self.assertFalse(match_tokens(parse_pattern(""), "a"))
        self.assertTrue(match_tokens(parse_pattern(""), ""))


class TestPrefixScan(unittest.TestCase):
    def test_c_prefix_hits_two_disjoint_ranges(self):
        """c 与 ch 的首权重落在两个不相邻的范围，查 c 开头必须顾及两处。"""
        coll = make_basic_collation()
        rows = [
            (1, "ca"), (2, "cb"),           # 首权重 3
            (3, "cha"), (4, "chb"),         # 首权重 50
            (5, "da"), (6, "ea"), (7, "fa"), (8, "ga"), (9, "ha"),  # 中间整段
            (10, "ab"),
        ]
        idx = TextIndex(coll, rows)
        result = idx.scan("c*")
        # 两处候选都命中
        self.assertEqual(result.rowids, (1, 2, 3, 4))
        # 两个不相邻的范围：权重 (3,) 一段、(50,) 一段
        self.assertEqual(len(result.ranges), 2)
        self.assertEqual(
            [(r.start, r.stop) for r in result.ranges], [(1, 3), (8, 10)]
        )
        self.assertEqual(result.ranges[0].weight_prefixes, ((3,),))
        self.assertEqual(result.ranges[1].weight_prefixes, ((50,),))
        # 中间的 d..h 整段被跳过：只扫描了 4 行
        self.assertEqual(result.scanned, 4)

    def test_expansion_collision_is_not_a_text_hit(self):
        """x 展开后的权重 (1,2) 碰巧与 "ab" 相同，不能被当成原文命中。"""
        coll = make_basic_collation()
        rows = [(1, "ab"), (2, "abc"), (3, "x"), (4, "xa"), (5, "ac")]
        idx = TextIndex(coll, rows)

        result = idx.scan("ab*")
        # 候选区间覆盖权重前缀 (1,2)：ab、x、xa、abc 四行都被扫描
        self.assertEqual(result.scanned, 4)
        # 但按原文核实后只有真正以 "ab" 开头的行命中
        self.assertEqual(result.rowids, (1, 2))

        # 反向：查 x 开头时，"ab" 开头的行也只是候选而非命中
        result_x = idx.scan("x*")
        self.assertEqual(result_x.scanned, 4)
        self.assertEqual(result_x.rowids, (3, 4))

    def test_contraction_prefix_boundary_enumeration(self):
        """字面前缀 "ch" 的末分词可能被后续原文补全为更长的 chh。"""
        coll = make_nested_contraction_collation()
        rows = [(1, "cha"), (2, "chha"), (3, "chb"), (4, "ca"), (5, "da")]
        idx = TextIndex(coll, rows)
        result = idx.scan("ch*")
        # 权重前缀 (50,) 与 (60,) 两个范围，被权重 55 的 da 整段隔开
        self.assertEqual(len(result.ranges), 2)
        self.assertEqual(
            sorted(p for r in result.ranges for p in r.weight_prefixes),
            [(50,), (60,)],
        )
        # 命中按索引顺序：cha(1)、chb(3)、chha(2)；da(5) 整段被跳过
        self.assertEqual(result.rowids, (1, 3, 2))
        self.assertEqual(result.scanned, 3)

    def test_contraction_inside_literal_prefix(self):
        """合并规则出现在字面开头中间：'ach' 的权重前缀是 (1, 50)。"""
        coll = make_basic_collation()
        rows = [(1, "acha"), (2, "acx"), (3, "achb"), (4, "aca")]
        idx = TextIndex(coll, rows)
        result = idx.scan("ach*")
        self.assertEqual(result.rowids, (1, 3))
        # 只扫描权重前缀 (1, 50) 的一段，acx/aca 整段被跳过
        self.assertEqual(len(result.ranges), 1)
        self.assertEqual(result.ranges[0].weight_prefixes, ((1, 50),))
        self.assertEqual(result.scanned, 2)

    def test_adjacent_ranges_are_merged(self):
        """相邻的权重前缀区间合并为一个扫描范围。"""
        coll = Collation("ab", contractions={"aa": 3})
        rows = [(1, "a"), (2, "ab"), (3, "aa"), (4, "aaa")]
        idx = TextIndex(coll, rows)
        # 权重顺序：(1,)a、(1,2)ab、(3,)aa、(3,1)aaa
        # 前缀 (1,) 与 (3,) 的区间相邻，合并为 [0, 4)
        result = idx.scan("a*")
        self.assertEqual(len(result.ranges), 1)
        self.assertEqual((result.ranges[0].start, result.ranges[0].stop), (0, 4))
        self.assertEqual(result.rowids, (1, 2, 3, 4))
        self.assertEqual(result.scanned, 4)

    def test_single_char_wildcard(self):
        coll = make_basic_collation()
        rows = [(1, "abc"), (2, "ac"), (3, "abbc"), (4, "axc")]
        idx = TextIndex(coll, rows)
        result = idx.scan("a?c")
        # 索引顺序：axc(1,1,2,3) 在 abc(1,2,3) 之前
        self.assertEqual(result.rowids, (4, 1))
        # 字面开头是 "a"，四行都以 a 开头，全部成为候选
        self.assertEqual(result.scanned, 4)

    def test_star_only_scans_everything(self):
        coll = make_basic_collation()
        rows = [(1, "a"), (2, "chb"), (3, "xa")]
        idx = TextIndex(coll, rows)
        result = idx.scan("*")
        # 索引顺序：a(1,)、xa(1,2,1)、chb(50,2)
        self.assertEqual(result.rowids, (1, 3, 2))
        self.assertEqual(len(result.ranges), 1)
        self.assertEqual((result.ranges[0].start, result.ranges[0].stop), (0, 3))
        self.assertEqual(result.scanned, 3)

    def test_question_only_matches_single_char_texts(self):
        coll = make_basic_collation()
        rows = [(1, "a"), (2, "ab"), (3, "b"), (4, "")]
        idx = TextIndex(coll, rows)
        result = idx.scan("?")
        self.assertEqual(result.rowids, (1, 3))
        self.assertEqual(result.scanned, 4)  # 无字面开头，全表扫描

    def test_empty_pattern_matches_only_empty_text(self):
        coll = make_basic_collation()
        rows = [(1, ""), (2, "a")]
        idx = TextIndex(coll, rows)
        result = idx.scan("")
        self.assertEqual(result.rowids, (1,))
        self.assertEqual(result.scanned, 2)

    def test_no_match_segment_skipped(self):
        """没有任何行落在推导区间内时，扫描范围为空、不读任何行。"""
        coll = make_basic_collation()
        rows = [(1, "aa"), (2, "bb")]
        idx = TextIndex(coll, rows)
        result = idx.scan("g*")
        self.assertEqual(result.rowids, ())
        self.assertEqual(result.ranges, ())
        self.assertEqual(result.scanned, 0)

    def test_unknown_char_in_literal_prefix_short_circuits(self):
        """字面开头含字符表之外的字符：不可能有匹配，直接空计划。"""
        coll = make_basic_collation()
        idx = TextIndex(coll, [(1, "a"), (2, "b")])
        result = idx.scan("z*")
        self.assertEqual(result.rowids, ())
        self.assertEqual(result.ranges, ())
        self.assertEqual(result.scanned, 0)

    def test_results_follow_index_order_not_rowid_order(self):
        coll = make_basic_collation()
        rows = [(40, "cb"), (10, "cha"), (30, "ca"), (20, "chb")]
        idx = TextIndex(coll, rows)
        result = idx.scan("c*")
        # 索引顺序：ca(30)、cb(40) 在权重 3 段；cha(10)、chb(20) 在权重 50 段
        self.assertEqual(result.rowids, (30, 40, 10, 20))


class TestEscapesInScan(unittest.TestCase):
    def setUp(self):
        # 字符表包含模式元字符本身，便于测试转义
        self.coll = Collation("ab*?\\")
        self.idx = TextIndex(
            self.coll,
            [(1, "a*b"), (2, "a?b"), (3, "a\\b"), (4, "aab"), (5, "*")],
        )

    def test_escaped_star_is_literal(self):
        result = self.idx.scan(r"a\*b")
        self.assertEqual(result.rowids, (1,))

    def test_escaped_question_is_literal(self):
        result = self.idx.scan(r"a\?b")
        self.assertEqual(result.rowids, (2,))

    def test_escaped_backslash_is_literal(self):
        result = self.idx.scan("a\\\\b")
        self.assertEqual(result.rowids, (3,))

    def test_escaped_star_at_whole_pattern(self):
        result = self.idx.scan(r"\*")
        self.assertEqual(result.rowids, (5,))

    def test_unescaped_meta_chars_still_wild(self):
        # 索引顺序按权重：aab(1,1,2)、a*b(1,3,2)、a?b(1,4,2)、a\b(1,5,2)
        result = self.idx.scan("a*b")
        self.assertEqual(result.rowids, (4, 1, 2, 3))
        result = self.idx.scan("a?b")
        self.assertEqual(result.rowids, (4, 1, 2, 3))


class TestPlanOnly(unittest.TestCase):
    def test_plan_without_scanning(self):
        coll = make_basic_collation()
        idx = TextIndex(coll, [(1, "ca"), (2, "cha"), (3, "da")])
        ranges = idx.plan("c*")
        self.assertTrue(all(isinstance(r, ScanRange) for r in ranges))
        self.assertEqual(len(ranges), 2)
        self.assertEqual(sum(r.size for r in ranges), 2)

    def test_plan_scan_accepts_parsed_tokens(self):
        coll = make_basic_collation()
        idx = TextIndex(coll, [(1, "ab"), (2, "x")])
        tokens = parse_pattern("ab*")
        ranges = plan_scan(idx, tokens)
        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0].weight_prefixes, ((1, 2),))


if __name__ == "__main__":
    unittest.main()
