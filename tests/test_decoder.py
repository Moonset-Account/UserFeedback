"""正向/倒向扫描、统一缩放比例与误差边界的解码测试。"""

import unittest

from evidence_label import build_runs, verify_label
from evidence_label.decoder import LabelDecoder

from fixtures import CODEWORDS, checksum, make_spec, residue_of


class TestCleanRoundtrip(unittest.TestCase):
    def test_single_message_decodes_forward(self):
        spec = make_spec(checksum=None)
        runs = build_runs(spec, "19", scale=3.0)
        matches = verify_label(runs, spec)
        ids = {m.evidence_id for m in matches}
        self.assertIn("19", ids)
        match = next(m for m in matches if m.evidence_id == "19")
        self.assertEqual(match.gaps, ())
        self.assertEqual(match.lost_separators, 0)
        # 比例代表值落在可行区间内并接近真实比例 3。
        self.assertAlmostEqual(match.scale, 3.0, places=6)
        self.assertLessEqual(match.scale_low, 3.0)
        self.assertGreaterEqual(match.scale_high, 3.0)

    def test_forward_and_reverse_merge_into_one_match(self):
        spec = make_spec(checksum=None)
        runs = build_runs(spec, "19", scale=2.0)
        matches = verify_label(runs, spec)
        target = [m for m in matches if m.evidence_id == "19"]
        self.assertEqual(len(target), 1)
        self.assertEqual(target[0].direction, "forward+reverse")

    def test_reversed_runs_input_still_recognized(self):
        spec = make_spec(checksum=None)
        runs = build_runs(spec, "19", scale=1.0)
        matches = verify_label(tuple(reversed(runs)), spec)
        # 反向读取的同一物理标签仍须归一化识别出同一编号。
        self.assertTrue(
            any(m.evidence_id == "19" for m in matches)
        )
        target = next(m for m in matches if m.evidence_id == "19")
        self.assertIn("reverse", target.direction.split("+"))

    def test_longer_message_roundtrip(self):
        spec = make_spec(checksum=None, max_lost=0)
        runs = build_runs(spec, "219", scale=1.7)
        matches = verify_label(runs, spec)
        self.assertIn("219", {m.evidence_id for m in matches})


class TestUniformScale(unittest.TestCase):
    def test_single_scale_must_cover_whole_string(self):
        # 两段游程各自看似合理但需要互斥的比例时，不得给出解。
        spec = make_spec(tolerance=0.02, checksum=None, max_lost=0)
        runs = list(build_runs(spec, "19", scale=1.0))
        # 只放大后半段，破坏整串统一比例。
        mid = len(runs) // 2
        runs = tuple(runs[:mid] + [r * 1.4 for r in runs[mid:]])
        matches = verify_label(runs, spec)
        self.assertNotIn("19", {m.evidence_id for m in matches})

    def test_scale_interval_reflects_tolerance(self):
        spec = make_spec(tolerance=0.10, checksum=None)
        runs = build_runs(spec, "19", scale=4.0)
        match = next(
            m for m in verify_label(runs, spec) if m.evidence_id == "19"
        )
        # 最紧约束来自宽度最小的理想元素（宽 1）。
        self.assertAlmostEqual(match.scale_low, 4.0 * 0.9, places=6)
        self.assertAlmostEqual(match.scale_high, 4.0 * 1.1, places=6)


class TestToleranceBoundary(unittest.TestCase):
    def _perturb_single_run(self, spec, msg, index, factor, **kwargs):
        runs = list(build_runs(spec, msg, scale=1.0, **kwargs))
        runs[index] *= factor
        return tuple(runs)

    def test_width_just_inside_tolerance_accepted(self):
        spec = make_spec(tolerance=0.05, checksum=None)
        # 只扰动一个游程 +4.9%，其余精确：统一比例仍可在容差内解释。
        runs = self._perturb_single_run(spec, "19", index=4, factor=1.049)
        matches = verify_label(runs, spec)
        self.assertIn("19", {m.evidence_id for m in matches})

    def test_width_just_outside_tolerance_rejected(self):
        spec = make_spec(tolerance=0.05, checksum=None)
        # 单个游程偏离 15%，远超 5% 容差：不存在能同时解释整串的统一比例。
        runs = self._perturb_single_run(spec, "19", index=4, factor=1.15)
        matches = verify_label(runs, spec)
        self.assertNotIn("19", {m.evidence_id for m in matches})

    def test_zero_tolerance_requires_exact_widths(self):
        spec = make_spec(tolerance=0.0, checksum=None)
        exact = build_runs(spec, "19", scale=2.0)
        self.assertIn(
            "19", {m.evidence_id for m in verify_label(exact, spec)}
        )
        runs = list(build_runs(spec, "19", scale=2.0))
        runs[4] *= 1.01  # 单个游程 1% 偏差，零容差下无统一比例可解释。
        self.assertNotIn(
            "19", {m.evidence_id for m in verify_label(tuple(runs), spec)}
        )

    def test_uniform_scaling_is_always_tolerated(self):
        # 均匀放大/缩小只是改变统一比例，任何容率下都应接受。
        spec = make_spec(tolerance=0.0, checksum=None)
        runs = build_runs(spec, "19", scale=7.3)
        self.assertIn(
            "19", {m.evidence_id for m in verify_label(runs, spec)}
        )


class TestChecksumGate(unittest.TestCase):
    def test_matching_residue_accepted(self):
        msg = "19"
        spec = make_spec(checksum=checksum(residue_of(msg)))
        runs = build_runs(spec, msg, scale=1.0)
        matches = verify_label(runs, spec)
        self.assertIn(msg, {m.evidence_id for m in matches})

    def test_wrong_residue_rejects_even_though_chars_readable(self):
        # 字符完全可读出，但同余式不成立：不能把局部最接近编号当确证。
        spec = make_spec(checksum=checksum(0))
        runs = build_runs(spec, "19", scale=1.0)  # 19 的残差是 8，不是 0
        matches = verify_label(runs, spec)
        self.assertEqual(matches, [])

    def test_no_checksum_returns_structural_matches(self):
        spec = make_spec(checksum=None)
        runs = build_runs(spec, "12", scale=1.0)
        matches = verify_label(runs, spec)
        self.assertIn("12", {m.evidence_id for m in matches})


class TestInputValidation(unittest.TestCase):
    def setUp(self):
        self.decoder = LabelDecoder(make_spec())

    def test_empty_runs_rejected(self):
        with self.assertRaises(ValueError):
            self.decoder.decode(())

    def test_nonpositive_run_rejected(self):
        with self.assertRaises(ValueError):
            self.decoder.decode((2.0, 1.0, 0.0))

    def test_even_length_runs_rejected(self):
        with self.assertRaises(ValueError):
            self.decoder.decode((2.0, 1.0, 2.0, 1.0))


if __name__ == "__main__":
    unittest.main()
