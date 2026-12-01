"""多解歧义、结果归并与端到端复核流程测试。"""

import unittest

from evidence_label import (
    LabelSpec,
    ModularChecksum,
    build_runs,
    verify_label,
)
from evidence_label.decoder import LabelDecoder

from fixtures import CODEWORDS, checksum, make_spec, residue_of


class TestDistinctSolutions(unittest.TestCase):
    def test_all_structural_alternatives_returned_without_checksum(self):
        # 无校验时，结构上可解释的不同编号都应返回，不做单一猜测。
        spec = make_spec(tolerance=0.20, max_lost=1, checksum=None)
        runs = build_runs(spec, "19", scale=1.0)
        matches = verify_label(runs, spec)
        ids = {m.evidence_id for m in matches}
        self.assertIn("19", ids)
        self.assertGreaterEqual(len(ids), 1)

    def test_checksum_narrows_to_confirmed_ids_only(self):
        spec_loose = make_spec(tolerance=0.20, max_lost=1, checksum=None)
        runs = build_runs(spec_loose, "19", scale=1.0)
        structural = {m.evidence_id for m in verify_label(runs, spec_loose)}

        spec_gated = make_spec(
            tolerance=0.20, max_lost=1,
            checksum=checksum(residue_of("19")),
        )
        confirmed = {m.evidence_id for m in verify_label(runs, spec_gated)}
        # 校验通过的集合是结构候选集合的子集，且包含真实编号。
        self.assertTrue(confirmed.issubset(structural))
        self.assertIn("19", confirmed)

    def test_distinct_gap_layouts_are_separate_matches(self):
        spec = make_spec(max_lost=2, checksum=None)
        runs = build_runs(spec, "19", lost=(0,), scale=1.0)
        matches = verify_label(runs, spec)
        gap_sets = {m.gaps for m in matches if m.evidence_id == "19"}
        # 同一编号在不同缺口布局下是不同的物理解，须分别列出。
        self.assertIn((0,), gap_sets)


class TestNoLocalClosestGuessing(unittest.TestCase):
    def test_readable_but_bad_checksum_yields_empty_confirmation(self):
        # 字符可逐字读出，但同余式不成立：禁止把局部最接近编号当确证。
        spec = make_spec(checksum=checksum(0))
        runs = build_runs(spec, "19", scale=1.0)  # 残差 8 != 0
        self.assertEqual(verify_label(runs, spec), [])

    def test_corrupted_run_not_silently_corrected(self):
        # 宽度损坏导致无统一比例时，不得"就近"输出一个编号。
        spec = make_spec(tolerance=0.02, checksum=None)
        runs = list(build_runs(spec, "19", scale=1.0))
        runs[4] *= 1.5
        self.assertEqual(verify_label(tuple(runs), spec), [])


class TestDirectionMergeSemantics(unittest.TestCase):
    def test_same_physical_label_merged_across_directions(self):
        spec = make_spec(checksum=None)
        runs = build_runs(spec, "19", scale=1.0)
        matches = verify_label(runs, spec)
        target = [m for m in matches if m.evidence_id == "19"]
        self.assertEqual(len(target), 1)
        self.assertEqual(target[0].direction, "forward+reverse")

    def test_forward_and_reverse_inputs_equivalent(self):
        spec = make_spec(checksum=None)
        runs = build_runs(spec, "19", scale=2.5)
        forward = verify_label(runs, spec)
        backward = verify_label(tuple(reversed(runs)), spec)
        self.assertEqual(
            {(m.evidence_id, m.gaps) for m in forward},
            {(m.evidence_id, m.gaps) for m in backward},
        )


class TestEndToEnd(unittest.TestCase):
    def test_full_pipeline_with_scale_gaps_and_checksum(self):
        msg = "219"
        spec = make_spec(
            tolerance=0.08, max_lost=2,
            checksum=checksum(residue_of(msg)),
        )
        runs = build_runs(spec, msg, lost=(1,), scale=4.0)
        matches = verify_label(runs, spec)
        target = [m for m in matches if m.evidence_id == msg]
        self.assertEqual(len(target), 1)
        match = target[0]
        self.assertEqual(match.gaps, (1,))
        self.assertEqual(match.lost_separators, 1)
        self.assertAlmostEqual(match.scale, 4.0, places=6)
        self.assertTrue(
            match.scale_low <= 4.0 <= match.scale_high
        )

    def test_decoder_reusable_across_inputs(self):
        spec = make_spec(checksum=None)
        decoder = LabelDecoder(spec)
        first = build_runs(spec, "19", scale=1.0)
        second = build_runs(spec, "99", scale=2.0)
        ids_first = {m.evidence_id for m in decoder.decode(first)}
        ids_second = {m.evidence_id for m in decoder.decode(second)}
        self.assertIn("19", ids_first)
        self.assertIn("99", ids_second)

    def test_results_sorted_deterministically(self):
        spec = make_spec(tolerance=0.25, max_lost=2, checksum=None)
        runs = build_runs(spec, "19", scale=1.0)
        matches = verify_label(runs, spec)
        keys = [(m.evidence_id, m.gaps, m.direction) for m in matches]
        self.assertEqual(keys, sorted(keys))


if __name__ == "__main__":
    unittest.main()
