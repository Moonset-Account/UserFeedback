"""layout_diff 的单元测试:正常场景、边界与交错(抵消)情形。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from layout_diff import (
    CompatDecl,
    Constraint,
    Field,
    Layout,
    ReviewLimitError,
    Unit,
    intervals_of,
    review,
)


def decl(**layout_domains):
    """便捷构造:{layout 名: {字段名: 取值集合}} -> CompatDecl。"""
    return CompatDecl(
        {l: {f: frozenset(vs) for f, vs in fmap.items()}
         for l, fmap in layout_domains.items()}
    )


class TestIntervalsOf(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(intervals_of([]), [])

    def test_runs(self):
        self.assertEqual(intervals_of([1, 2, 3, 5, 7, 8]), [(1, 3), (5, 5), (7, 8)])

    def test_dedup_and_sort(self):
        self.assertEqual(intervals_of([8, 7, 8, 1]), [(1, 1), (7, 8)])


class TestModelValidation(unittest.TestCase):
    def test_negative_offset_rejected(self):
        with self.assertRaises(ValueError):
            Field("x", -1, 4)

    def test_negative_length_rejected(self):
        with self.assertRaises(ValueError):
            Field("x", 0, -1)

    def test_overlap_within_layout_rejected(self):
        with self.assertRaises(ValueError):
            Layout("L", (Field("a", 0, 8), Field("b", 4, 8)), lambda e: True)

    def test_undeclared_decision_field_rejected(self):
        with self.assertRaises(ValueError):
            Layout("L", (Field("a", 0, 8),), lambda e: True,
                   decision_fields=("nope",))

    def test_domain_value_over_16_bits_rejected(self):
        with self.assertRaises(ValueError):
            decl(L={"x": {0, 1 << 16}})


class TestIdenticalLayouts(unittest.TestCase):
    def test_compatible(self):
        fields = (Field("x", 0, 8), Field("y", 8, 8))
        a = Layout("A", fields, lambda e: e["x"] >= e["y"],
                   decision_fields=("x", "y"))
        b = Layout("B", fields, lambda e: e["x"] >= e["y"],
                   decision_fields=("x", "y"))
        rep = review(a, b, decl(A={"x": range(4), "y": range(4)},
                                B={"x": range(4), "y": range(4)}))
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 16)
        self.assertFalse(rep.common_range_empty)
        self.assertEqual(rep.divergences, ())


class TestFieldReuse(unittest.TestCase):
    def test_same_bits_different_names_agree(self):
        # 字段复用:两版在同一物理位上声明不同名的字段,语义相同 -> 一致
        a = Layout("A", (Field("code", 0, 8),), lambda e: e["code"] == 0xAB,
                   decision_fields=("code",))
        b = Layout("B", (Field("tag", 0, 8),), lambda e: e["tag"] == 0xAB,
                   decision_fields=("tag",))
        rep = review(a, b, decl(A={"code": range(256)}, B={"tag": range(256)}))
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 256)

    def test_length_mismatch_diverges_with_intervals(self):
        # A.x 为 4 位,B.x 复用同起点但 5 位;判定 x >= 8
        a = Layout("A", (Field("x", 0, 4),), lambda e: e["x"] >= 8,
                   decision_fields=("x",))
        b = Layout("B", (Field("x", 0, 5),), lambda e: e["x"] >= 8,
                   decision_fields=("x",))
        rep = review(a, b, decl(A={"x": range(16)}, B={"x": range(32)}))
        self.assertFalse(rep.compatible)
        self.assertEqual(rep.examined, 32)
        # 分歧恰在 B.x ∈ [16,23](此时 A.x = B.x-16 ∈ [0,7] < 8)
        self.assertEqual(rep.divergent_fields["B"]["x"], ((16, 23),))
        self.assertEqual(rep.divergent_fields["A"]["x"], ((0, 7),))
        self.assertEqual(len(rep.divergences), 8)
        # 具体实例:message=16 -> A 拒绝,B 许可
        by_msg = {c.message: c for c in rep.divergences}
        self.assertIn(16, by_msg)
        case = by_msg[16]
        self.assertEqual(case.values["A"]["x"], 0)
        self.assertEqual(case.values["B"]["x"], 16)
        self.assertEqual(case.conclusions, {"A": False, "B": True})
        # 应收紧的兼容声明
        self.assertEqual(rep.tightening["A"]["x"], ((8, 15),))
        self.assertEqual(rep.tightening["B"]["x"], ((0, 15), (24, 31)))

    def test_tightening_is_sound(self):
        # 应用建议的收紧后,两版在收紧范围内处处一致
        a = Layout("A", (Field("x", 0, 4),), lambda e: e["x"] >= 8,
                   decision_fields=("x",))
        b = Layout("B", (Field("x", 0, 5),), lambda e: e["x"] >= 8,
                   decision_fields=("x",))
        rep = review(a, b, decl(A={"x": range(16)}, B={"x": range(32)}))
        self.assertFalse(rep.compatible)

        def expand(ivs):
            out = set()
            for lo, hi in ivs:
                out.update(range(lo, hi + 1))
            return out

        tightened = decl(
            A={"x": expand(rep.tightening["A"]["x"])},
            B={"x": expand(rep.tightening["B"]["x"])},
        )
        rep2 = review(a, b, tightened)
        self.assertTrue(rep2.compatible)
        self.assertGreater(rep2.examined, 0)


class TestZeroLengthSelection(unittest.TestCase):
    def test_zero_length_decodes_to_zero_and_agrees(self):
        a = Layout("A", (Field("f", 0, 4),), lambda e: True)
        b = Layout("B", (Field("f", 0, 4), Field("z", 8, 0)),
                   lambda e: e["z"] == 0, decision_fields=("z",))
        rep = review(a, b, decl(A={"f": range(16)}, B={"f": range(16)}))
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 16)

    def test_zero_length_impossible_requirement_diverges(self):
        # 零长选段恒为 0,要求 z != 0 的判定恒假 -> 处处分歧
        a = Layout("A", (Field("f", 0, 4),), lambda e: True)
        b = Layout("B", (Field("f", 0, 4), Field("z", 8, 0)),
                   lambda e: e["z"] != 0, decision_fields=("z",))
        rep = review(a, b, decl(A={"f": range(16)}, B={"f": range(16)}))
        self.assertFalse(rep.compatible)
        self.assertEqual(len(rep.divergences), 16)
        # 零长字段的分歧取值精确为 {0}
        self.assertEqual(rep.divergent_fields["B"]["z"], ((0, 0),))
        # 收紧后该字段无任何允许取值
        self.assertEqual(rep.tightening["B"]["z"], ())

    def test_zero_length_domain_masks_to_zero(self):
        # 低位有效:零长字段的声明值掩码后都是 0
        a = Layout("A", (Field("z", 0, 0),), lambda e: e["z"] == 0,
                   decision_fields=("z",))
        b = Layout("B", (Field("z", 0, 0),), lambda e: e["z"] == 0,
                   decision_fields=("z",))
        rep = review(a, b, decl(A={"z": {1, 2, 3}}, B={"z": {0}}))
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 1)


class TestCrossIntegerBoundary(unittest.TestCase):
    def test_field_crossing_16bit_boundary_exact(self):
        # w 跨 16 位字边界(位 12..19);判定 w >= 16 等价于高半字节非零
        a = Layout("A", (Field("w", 12, 8),), lambda e: e["w"] >= 16,
                   decision_fields=("w",))
        b = Layout("B", (Field("lo", 12, 4), Field("hi", 16, 4)),
                   lambda e: e["hi"] != 0, decision_fields=("hi",))
        rep = review(a, b, decl(A={"w": range(256)},
                                B={"lo": range(16), "hi": range(16)}))
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 256)

    def test_cross_boundary_divergence_intervals(self):
        # 同上布局,但 B 判定低半字节 -> 分歧区间精确落在边界两侧
        a = Layout("A", (Field("w", 12, 8),), lambda e: e["w"] >= 16,
                   decision_fields=("w",))
        b = Layout("B", (Field("lo", 12, 4), Field("hi", 16, 4)),
                   lambda e: e["lo"] != 0, decision_fields=("lo",))
        rep = review(a, b, decl(A={"w": range(256)},
                                B={"lo": range(16), "hi": range(16)}))
        self.assertFalse(rep.compatible)
        ivs = rep.divergent_fields["A"]["w"]
        # w ∈ [1,15](A 拒 B 许)以及 16 的倍数 w ∈ {16,32,...,240}(A 许 B 拒);
        # 15 与 16 相邻,区间合并为 (1,16),其余为单点区间
        self.assertEqual(ivs[0], (1, 16))
        self.assertIn((32, 32), ivs)
        self.assertIn((240, 240), ivs)
        self.assertEqual(len(ivs), 1 + 14)
        # 分歧报文确实跨越 16 位边界存放(位 12..19)
        msgs = {c.message for c in rep.divergences}
        self.assertIn(1 << 12, msgs)    # w = 1
        self.assertIn(16 << 12, msgs)   # w = 16,高位落在第二个字


class TestCancellation(unittest.TestCase):
    def test_swapped_fields_cancel_out(self):
        # 两个局部差异互相抵消:B 把 x/y 的物理位置互换,
        # 判定为 x+y >= 10,对交换对称 -> 整体判定处处一致
        a = Layout("A", (Field("x", 0, 4), Field("y", 4, 4)),
                   lambda e: e["x"] + e["y"] >= 10,
                   decision_fields=("x", "y"))
        b = Layout("B", (Field("x", 4, 4), Field("y", 0, 4)),
                   lambda e: e["x"] + e["y"] >= 10,
                   decision_fields=("x", "y"))
        domains = decl(A={"x": range(16), "y": range(16)},
                       B={"x": range(16), "y": range(16)})
        rep = review(a, b, domains)
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 256)
        # 确实存在两版解码值不同的报文(局部差异真实发生但被抵消)
        env_a = a.decode(0x01)
        env_b = b.decode(0x01)
        self.assertNotEqual(env_a, env_b)
        self.assertEqual(env_a["x"] + env_a["y"], env_b["x"] + env_b["y"])

    def test_partial_cancellation_still_detected(self):
        # 判定不对称(x + 2*y),交换布局不能抵消 -> 检出分歧
        a = Layout("A", (Field("x", 0, 4), Field("y", 4, 4)),
                   lambda e: e["x"] + 2 * e["y"] >= 10,
                   decision_fields=("x", "y"))
        b = Layout("B", (Field("x", 4, 4), Field("y", 0, 4)),
                   lambda e: e["x"] + 2 * e["y"] >= 10,
                   decision_fields=("x", "y"))
        rep = review(a, b, decl(A={"x": range(16), "y": range(16)},
                                B={"x": range(16), "y": range(16)}))
        self.assertFalse(rep.compatible)
        self.assertGreater(len(rep.divergences), 0)


class TestConditionalConstraints(unittest.TestCase):
    def setUp(self):
        self.a = Layout(
            "A",
            (Field("kind", 0, 2), Field("ext", 2, 4)),
            lambda e: True,
            constraints=(Constraint(
                "ext-required",
                lambda e: e["kind"] == 1,
                lambda e: e["ext"] >= 1,
            ),),
        )
        self.b = Layout(
            "B",
            (Field("kind", 0, 2), Field("ext", 2, 4)),
            lambda e: True,
        )
        self.domains = decl(A={"kind": range(4), "ext": range(16)},
                            B={"kind": range(4), "ext": range(16)})

    def test_constraint_branch_divergence(self):
        rep = review(self.a, self.b, self.domains)
        self.assertFalse(rep.compatible)
        # 仅 kind==1 且 ext==0 的报文分歧:A 违反约束拒绝,B 许可
        self.assertEqual(len(rep.divergences), 1)
        case = rep.divergences[0]
        self.assertEqual(case.values["A"], {"kind": 1, "ext": 0})
        self.assertEqual(case.conclusions, {"A": False, "B": True})
        self.assertEqual(case.violated["A"], ("ext-required",))
        self.assertEqual(case.triggered["A"], ("ext-required",))
        # 报告中的约束分支标识
        self.assertEqual(rep.violated_branches["A"], ("ext-required",))
        self.assertEqual(rep.triggered_branches["A"], ("ext-required",))
        self.assertEqual(rep.violated_branches["B"], ())
        # 分歧字段区间
        self.assertEqual(rep.divergent_fields["A"]["kind"], ((1, 1),))
        self.assertEqual(rep.divergent_fields["A"]["ext"], ((0, 0),))
        # 收紧建议:kind 排除 1 或 ext 排除 0(按字段投影给出)
        self.assertEqual(rep.tightening["A"]["kind"], ((0, 0), (2, 3)))
        self.assertEqual(rep.tightening["A"]["ext"], ((1, 15),))

    def test_constraint_satisfied_branch_compatible(self):
        # 兼容声明排除 kind==1 的分支后两版一致
        domains = decl(A={"kind": {0, 2, 3}, "ext": range(16)},
                       B={"kind": {0, 2, 3}, "ext": range(16)})
        rep = review(self.a, self.b, domains)
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 3 * 16)


class TestEmptyCommonRange(unittest.TestCase):
    def test_disjoint_domains_vacuous_agreement(self):
        a = Layout("A", (Field("x", 0, 4),), lambda e: True)
        b = Layout("B", (Field("x", 0, 4),), lambda e: False)
        rep = review(a, b, decl(A={"x": range(8)}, B={"x": range(8, 16)}))
        self.assertTrue(rep.compatible)
        self.assertTrue(rep.common_range_empty)
        self.assertEqual(rep.examined, 0)
        self.assertIn("EMPTY", rep.format())


class TestUnitsAndPadding(unittest.TestCase):
    def test_byte_unit_matches_bit_unit(self):
        a = Layout("A", (Field("f", 1, 1, Unit.BYTES),),
                   lambda e: e["f"] >= 5, decision_fields=("f",))
        b = Layout("B", (Field("f", 8, 8, Unit.BITS),),
                   lambda e: e["f"] >= 5, decision_fields=("f",))
        rep = review(a, b, decl(A={"f": range(256)}, B={"f": range(256)}))
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 256)

    def test_low_bits_significant_padding(self):
        # 声明值 0x1F 落入 4 位字段时仅低 4 位有效 -> 0x0F
        a = Layout("A", (Field("x", 0, 4),), lambda e: e["x"] == 15,
                   decision_fields=("x",))
        b = Layout("B", (Field("x", 0, 4),), lambda e: e["x"] == 15,
                   decision_fields=("x",))
        rep = review(a, b, decl(A={"x": {0x1F}}, B={"x": {0x0F}}))
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 1)
        case_msg = 0x0F
        self.assertEqual(a.decode(case_msg)["x"], 15)


class TestEnumLimit(unittest.TestCase):
    def test_limit_exceeded(self):
        a = Layout("A", (Field("x", 0, 16),), lambda e: True)
        b = Layout("B", (Field("y", 16, 16),), lambda e: True)
        with self.assertRaises(ReviewLimitError):
            review(a, b, decl(), enum_limit=1000)

    def test_limit_not_exceeded(self):
        a = Layout("A", (Field("x", 0, 4),), lambda e: True)
        b = Layout("B", (Field("x", 0, 4),), lambda e: True)
        rep = review(a, b, decl(), enum_limit=1000)
        self.assertTrue(rep.compatible)
        self.assertEqual(rep.examined, 16)


class TestReportFormat(unittest.TestCase):
    def test_format_contains_fields_and_intervals(self):
        a = Layout("A", (Field("x", 0, 4),), lambda e: e["x"] >= 8,
                   decision_fields=("x",))
        b = Layout("B", (Field("x", 0, 5),), lambda e: e["x"] >= 8,
                   decision_fields=("x",))
        rep = review(a, b, decl(A={"x": range(16)}, B={"x": range(32)}))
        text = rep.format()
        self.assertIn("compatible: NO", text)
        self.assertIn("B.x", text)
        self.assertIn("[16,23]", text)
        self.assertIn("tightening", text)


if __name__ == "__main__":
    unittest.main()
