"""LabelSpec / ModularChecksum / build_runs 的单元测试。"""

import unittest

from evidence_label import LabelSpec, ModularChecksum, build_runs

from fixtures import CODEWORDS, CODEWORDS_LEN1, make_spec, residue_of


class TestModularChecksum(unittest.TestCase):
    def test_known_residue(self):
        cs = ModularChecksum(modulus=11, residue=8, weights=(1, 2))
        self.assertTrue(cs.accepts(("1", "9")))  # 1 + 2*9 = 19 -> 8
        self.assertFalse(cs.accepts(("1", "2")))  # 1 + 2*2 = 5

    def test_weights_cycle(self):
        cs = ModularChecksum(modulus=7, residue=0, weights=(1, 2, 3))
        # 1*1 + 2*2 + 3*3 = 14 -> 0
        self.assertTrue(cs.accepts(("1", "2", "3")))

    def test_value_map_override(self):
        cs = ModularChecksum(
            modulus=5, residue=0, weights=(1,),
            value_map={"a": 2, "b": 3},
        )
        self.assertTrue(cs.accepts(("a", "b")))  # 2+3=5 -> 0

    def test_invalid_construction(self):
        with self.assertRaises(ValueError):
            ModularChecksum(modulus=0, residue=0, weights=(1,))
        with self.assertRaises(ValueError):
            ModularChecksum(modulus=11, residue=11, weights=(1,))
        with self.assertRaises(ValueError):
            ModularChecksum(modulus=11, residue=0, weights=())
        with self.assertRaises(ValueError):
            ModularChecksum(modulus=11, residue=0, weights=(-1,))

    def test_unknown_char_raises(self):
        cs = ModularChecksum(modulus=11, residue=0, weights=(1,))
        with self.assertRaises(KeyError):
            cs.accepts(("z",))


class TestLabelSpecValidation(unittest.TestCase):
    def test_even_length_pattern_rejected(self):
        bad = dict(CODEWORDS)
        bad["q"] = (1, 2)
        with self.assertRaises(ValueError):
            LabelSpec(bad, "A", "B")

    def test_nonpositive_width_rejected(self):
        bad = dict(CODEWORDS)
        bad["q"] = (1, 0, 1)
        with self.assertRaises(ValueError):
            LabelSpec(bad, "A", "B")

    def test_missing_marks_rejected(self):
        with self.assertRaises(ValueError):
            LabelSpec(CODEWORDS, "Z", "B")
        with self.assertRaises(ValueError):
            LabelSpec(CODEWORDS, "A", "Z")

    def test_negative_params_rejected(self):
        with self.assertRaises(ValueError):
            LabelSpec(CODEWORDS, "A", "B", tolerance=-0.1)
        with self.assertRaises(ValueError):
            LabelSpec(CODEWORDS, "A", "B", max_lost_separators=-1)
        with self.assertRaises(ValueError):
            LabelSpec(CODEWORDS, "A", "B", separator_width=0)

    def test_data_chars_exclude_marks(self):
        spec = make_spec()
        self.assertNotIn("A", spec.data_chars)
        self.assertNotIn("B", spec.data_chars)
        self.assertIn("9", spec.data_chars)


class TestBuildRuns(unittest.TestCase):
    def setUp(self):
        self.spec = make_spec()

    def test_clean_run_count(self):
        # START(3) + 每个数据码字 (1 分隔 + 3 元素) + 末分隔(1) + STOP(3)
        runs = build_runs(self.spec, "19", scale=1.0)
        self.assertEqual(len(runs), 3 + 2 * 4 + 1 + 3)
        self.assertTrue(all(r > 0 for r in runs))

    def test_scale_applied_uniformly(self):
        runs = build_runs(self.spec, "19", scale=2.5)
        base = build_runs(self.spec, "19", scale=1.0)
        for got, exp in zip(runs, base):
            self.assertAlmostEqual(got, exp * 2.5)

    def test_single_gap_reduces_run_count_by_two(self):
        clean = build_runs(self.spec, "19")
        gapped = build_runs(self.spec, "19", lost=(1,))
        self.assertEqual(len(clean) - len(gapped), 2)

    def test_gap_merges_adjacent_black_widths(self):
        # 缺口在分隔符 1（"1" 与 "9" 之间）：
        # "1" 末黑条宽 2 + "9" 首黑条宽 3 = 5（缩放 1）。
        gapped = build_runs(self.spec, "19", lost=(1,))
        self.assertIn(5.0, gapped)

    def test_consecutive_gaps_len1_token(self):
        spec = LabelSpec(
            CODEWORDS_LEN1, "A", "B", max_lost_separators=3
        )
        # A | x | x | B，分隔符 0、1 全丢：A 末黑(2)+x(1)+x(1) 合成黑游程 4。
        runs = build_runs(spec, "xx", lost=(0, 1))
        self.assertIn(4.0, runs)
        # 长度 1 码字无内部白空，合并后游程数进一步减少。
        clean = build_runs(spec, "xx")
        self.assertEqual(len(clean) - len(runs), 4)

    def test_invalid_lost_index(self):
        with self.assertRaises(ValueError):
            build_runs(self.spec, "19", lost=(5,))
        with self.assertRaises(ValueError):
            build_runs(self.spec, "19", lost=(1, 1))

    def test_noise_factor(self):
        runs = build_runs(self.spec, "19", noise=0.03)
        base = build_runs(self.spec, "19")
        for got, exp in zip(runs, base):
            self.assertAlmostEqual(got, exp * 1.03)


class TestResidueHelper(unittest.TestCase):
    def test_residue_helper_matches_checksum(self):
        for msg in ["19", "00", "12", "99", "219"]:
            r = residue_of(msg)
            cs = ModularChecksum(modulus=11, residue=r, weights=(1, 2))
            self.assertTrue(cs.accepts(tuple(msg)))


if __name__ == "__main__":
    unittest.main()
