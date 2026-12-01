"""分隔符丢失（缺口）、连续丢失与交错场景的解码测试。"""

import unittest

from evidence_label import LabelSpec, build_runs, verify_label

from fixtures import CODEWORDS, CODEWORDS_LEN1, checksum, make_spec, residue_of


class TestSingleGap(unittest.TestCase):
    def test_gap_position_reported(self):
        spec = make_spec(max_lost=2, checksum=None)
        runs = build_runs(spec, "19", lost=(1,), scale=2.0)
        match = next(
            m for m in verify_label(runs, spec) if m.evidence_id == "19"
        )
        self.assertEqual(match.gaps, (1,))
        self.assertEqual(match.lost_separators, 1)
        self.assertAlmostEqual(match.scale, 2.0, places=6)

    def test_each_gap_index_distinguishable(self):
        spec = make_spec(max_lost=2, checksum=None)
        found_gap_sets = set()
        for gap in (0, 1, 2):
            runs = build_runs(spec, "19", lost=(gap,), scale=1.0)
            match = next(
                m for m in verify_label(runs, spec)
                if m.evidence_id == "19"
            )
            found_gap_sets.add(match.gaps)
        self.assertEqual(found_gap_sets, {(0,), (1,), (2,)})

    def test_gap_merged_width_constrained_by_scale(self):
        # 合并游程宽度错误（模拟弯折处读数损坏）时不得匹配该缺口解。
        spec = make_spec(tolerance=0.02, max_lost=2, checksum=None)
        runs = list(build_runs(spec, "19", lost=(1,), scale=1.0))
        # 合并黑游程理想宽度 5；破坏它。
        merged_idx = runs.index(5.0)
        runs[merged_idx] = 5.6
        matches = verify_label(tuple(runs), spec)
        self.assertFalse(
            any(m.evidence_id == "19" and m.gaps == (1,) for m in matches)
        )


class TestConsecutiveGaps(unittest.TestCase):
    def test_two_gaps_on_len3_tokens(self):
        spec = make_spec(max_lost=2, checksum=None)
        runs = build_runs(spec, "19", lost=(0, 1), scale=1.5)
        match = next(
            m for m in verify_label(runs, spec) if m.evidence_id == "19"
        )
        self.assertEqual(match.gaps, (0, 1))
        self.assertEqual(match.lost_separators, 2)
        self.assertAlmostEqual(match.scale, 1.5, places=6)

    def test_consecutive_gaps_len1_token_extends_same_run(self):
        spec = LabelSpec(CODEWORDS_LEN1, "A", "B", max_lost_separators=3)
        # A | x | x | B，连续丢失前两个分隔符。
        runs = build_runs(spec, "xx", lost=(0, 1), scale=1.0)
        matches = verify_label(runs, spec)
        target = [m for m in matches if m.evidence_id == "xx"]
        self.assertTrue(target)
        self.assertEqual(target[0].gaps, (0, 1))
        # 合并黑游程 2 + 1 + 1 = 4 必须出现且被比例约束接受。
        self.assertIn(4.0, runs)

    def test_three_consecutive_gaps_len1_chain(self):
        spec = LabelSpec(CODEWORDS_LEN1, "A", "B", max_lost_separators=4)
        runs = build_runs(spec, "xxx", lost=(0, 1, 2), scale=2.0)
        matches = verify_label(runs, spec)
        target = [m for m in matches if m.evidence_id == "xxx"]
        self.assertTrue(target)
        self.assertEqual(target[0].gaps, (0, 1, 2))
        # A 末黑 2 + 三个 x 各 1 = 5，缩放 2 -> 10。
        self.assertIn(10.0, runs)


class TestMaxLostLimit(unittest.TestCase):
    def test_solution_requiring_more_gaps_than_allowed_rejected(self):
        spec_strict = make_spec(max_lost=1, checksum=None)
        runs = build_runs(make_spec(max_lost=3), "19", lost=(0, 1), scale=1.0)
        matches = verify_label(runs, spec_strict)
        self.assertFalse(
            any(m.evidence_id == "19" for m in matches)
        )

    def test_zero_lost_rejects_gapped_input(self):
        spec = make_spec(max_lost=0, checksum=None)
        runs = build_runs(spec, "19", lost=(0,), scale=1.0)
        self.assertEqual(verify_label(runs, spec), [])

    def test_allowed_limit_boundary_accepted(self):
        spec = make_spec(max_lost=2, checksum=None)
        runs = build_runs(spec, "19", lost=(0, 1), scale=1.0)
        self.assertTrue(
            any(m.evidence_id == "19" for m in verify_label(runs, spec))
        )


class TestGapWithChecksum(unittest.TestCase):
    def test_gapped_label_passes_checksum(self):
        msg = "19"
        spec = make_spec(
            max_lost=2, checksum=checksum(residue_of(msg))
        )
        runs = build_runs(spec, msg, lost=(2,), scale=1.0)
        match = next(
            m for m in verify_label(runs, spec) if m.evidence_id == msg
        )
        self.assertEqual(match.gaps, (2,))

    def test_gapped_label_failing_checksum_not_confirmed(self):
        spec = make_spec(max_lost=2, checksum=checksum(0))
        runs = build_runs(spec, "19", lost=(1,), scale=1.0)
        self.assertEqual(verify_label(runs, spec), [])


class TestGapDirectionMerge(unittest.TestCase):
    def test_gap_solutions_from_both_directions_merge(self):
        spec = make_spec(max_lost=2, checksum=None)
        runs = build_runs(spec, "19", lost=(1,), scale=1.0)
        target = [
            m for m in verify_label(runs, spec)
            if m.evidence_id == "19" and m.gaps == (1,)
        ]
        self.assertEqual(len(target), 1)
        self.assertEqual(target[0].direction, "forward+reverse")

    def test_reversed_gap_input_normalizes_to_forward_gap_index(self):
        spec = make_spec(max_lost=2, checksum=None)
        runs = build_runs(spec, "19", lost=(0,), scale=1.0)
        rev_matches = verify_label(tuple(reversed(runs)), spec)
        # 反向读取的缺口标签经归一化后，缺口下标回到正向坐标 (0,)。
        self.assertTrue(
            any(
                m.evidence_id == "19" and m.gaps == (0,)
                for m in rev_matches
            )
        )


if __name__ == "__main__":
    unittest.main()
