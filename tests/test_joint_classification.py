"""七个合成场景的四分类端到端测试 + 见证代回核对 + 噪声/多扫描边界。"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from forensic_recipe.model import (  # noqa: E402
    STATUS_CONTRADICTION,
    STATUS_NECESSARILY_DIFFERENT,
    STATUS_NECESSARILY_SAME,
    STATUS_POSSIBLY_SAME,
    Calibration,
    CaseConfig,
    CaseData,
    Colorant,
    Paper,
    Recipe,
    Record,
    ROLE_CALIBRATION_CARD,
    ROLE_UNKNOWN_INK,
    forward_reading,
)
from forensic_recipe.enumeration import (  # noqa: E402
    analyze_case,
    enumerate_calibrations,
    enumerate_recipes,
)
from forensic_recipe.synthetic import (  # noqa: E402
    SCENARIO_NAMES,
    build_scenario,
    with_deterministic_noise,
)


def assert_witness_roundtrip(testcase, case, witness):
    """见证中的每个预测都必须能用公开正演 API 由参数重新代回。"""
    testcase.assertIsNotNone(witness)
    testcase.assertTrue(witness.all_compatible())
    for ev in witness.evidence:
        rec = case.record_by_id(ev.record_id)
        rebuilt = forward_reading(case, rec.paper_id, ev.recipe, witness.calibration)
        testcase.assertEqual(len(rebuilt), len(ev.bands))
        for b_ev, pred in zip(ev.bands, rebuilt):
            testcase.assertTrue(
                math.isclose(b_ev.predicted, pred, rel_tol=0.0, abs_tol=1e-12),
                msg=f"witness prediction mismatch on {ev.record_id} band {b_ev.band}",
            )
            testcase.assertTrue(b_ev.compatible)


class ScenarioClassificationTests(unittest.TestCase):
    def test_all_scenarios_match_expected_status(self):
        for name in SCENARIO_NAMES:
            with self.subTest(scenario=name):
                case, expectation = build_scenario(name)
                result = analyze_case(case)
                self.assertEqual(
                    result.status,
                    expectation["expected_status"],
                    msg=f"{name}: got {result.status} ({result.summary_zh})",
                )
                # 枚举规模计数必须与实际空间一致（穷尽性证据）
                self.assertEqual(
                    result.counts["recipes_enumerated"], len(enumerate_recipes(case))
                )
                self.assertEqual(
                    result.counts["calibrations_enumerated"],
                    len(enumerate_calibrations(case)),
                )

    def test_same_recipe_normal(self):
        case, exp = build_scenario("same_recipe")
        res = analyze_case(case)
        self.assertEqual(res.status, STATUS_NECESSARILY_SAME)
        self.assertEqual([c.key() for c in res.feasible_calibrations], [(1.0, 0.0)])
        ev0 = res.evaluation_for(Calibration(1.0, 0.0))
        r_common = Recipe((("C_red", 2), ("C_yel", 1)))
        self.assertEqual(ev0.ink_recipes["ink_A"], [r_common])
        self.assertEqual(ev0.ink_recipes["ink_B"], [r_common])
        self.assertIsNotNone(res.same_witness)
        self.assertIsNone(res.different_witness)
        self.assertEqual(res.same_witness.recipes["ink_A"], r_common)
        self.assertEqual(res.same_witness.recipes["ink_B"], r_common)
        assert_witness_roundtrip(self, case, res.same_witness)
        # 全部证据残差应在浮点量级
        for ev in res.same_witness.evidence:
            self.assertLess(ev.max_exact_abs_residual, 1e-8)

    def test_different_recipe_normal(self):
        case, _ = build_scenario("different_recipe")
        res = analyze_case(case)
        self.assertEqual(res.status, STATUS_NECESSARILY_DIFFERENT)
        self.assertIsNone(res.same_witness)
        self.assertIsNotNone(res.different_witness)
        w = res.different_witness
        self.assertEqual(w.recipes["ink_A"], Recipe((("C_red", 2),)))
        self.assertEqual(w.recipes["ink_B"], Recipe((("C_blu", 3),)))
        assert_witness_roundtrip(self, case, w)

    def test_metamer_gives_possible_same_with_both_witnesses(self):
        case, _ = build_scenario("metamer_possible_same")
        res = analyze_case(case)
        self.assertEqual(res.status, STATUS_POSSIBLY_SAME)
        ev0 = res.evaluation_for(Calibration(1.0, 0.0))
        m1 = Recipe((("M1", 1),))
        m2 = Recipe((("M2", 1),))
        self.assertEqual(set(ev0.ink_recipes["ink_A"]), {m1, m2})
        self.assertEqual(set(ev0.ink_recipes["ink_B"]), {m1, m2})
        # 同配方见证与不同配方见证都必须存在
        self.assertIsNotNone(res.same_witness)
        self.assertIsNotNone(res.different_witness)
        self.assertEqual(
            res.same_witness.recipes["ink_A"], res.same_witness.recipes["ink_B"]
        )
        self.assertNotEqual(
            res.different_witness.recipes["ink_A"],
            res.different_witness.recipes["ink_B"],
        )
        assert_witness_roundtrip(self, case, res.same_witness)
        assert_witness_roundtrip(self, case, res.different_witness)

    def test_saturation_censored_keeps_true_recipe(self):
        case, exp = build_scenario("saturation_censored")
        res = analyze_case(case)
        self.assertEqual(res.status, exp["expected_status"])  # necessarily_same
        w = res.same_witness
        assert_witness_roundtrip(self, case, w)
        ink_a_ev = next(ev for ev in w.evidence if ev.record_id == "ink_A")
        sat_bands = [b for b in ink_a_ev.bands if b.saturated]
        self.assertEqual([b.band_index for b in sat_bands], [0, 1])
        for b in sat_bands:
            self.assertTrue(b.compatible)
            self.assertGreater(b.predicted, case.config.range_max)  # 真实 1.2 > 1.0
        # 非饱和带精确吻合
        exact = [b for b in ink_a_ev.bands if not b.saturated]
        self.assertTrue(all(abs(b.residual) < 1e-8 for b in exact))

    def test_contradiction_cards_stage(self):
        case, _ = build_scenario("contradiction_cards")
        res = analyze_case(case)
        self.assertEqual(res.status, STATUS_CONTRADICTION)
        self.assertIsNotNone(res.contradiction)
        self.assertEqual(res.contradiction.stage, "cards")
        self.assertEqual(res.feasible_calibrations, [])
        ev0 = res.evaluation_for(Calibration(1.0, 0.0))
        self.assertFalse(ev0.cards_ok)
        self.assertEqual(ev0.failing_cards, ["card_4_rogue"])
        # 诊断明细包含每个候选校准的卡片失败情况
        per_cal = res.contradiction.detail["per_calibration_card_failures"]
        self.assertEqual(len(per_cal), res.counts["calibrations_enumerated"])

    def test_deterministic_noise_robustness(self):
        base, _ = build_scenario("same_recipe")
        noisy = with_deterministic_noise(base, seed=42, amplitude=1e-5)
        self.assertNotEqual(noisy.records[0].reading, base.records[0].reading)
        res = analyze_case(noisy)
        self.assertEqual(res.status, STATUS_NECESSARILY_SAME)
        assert_witness_roundtrip(self, noisy, res.same_witness)


class ScanBoundaryTests(unittest.TestCase):
    """一次扫描共用一组校准；不同扫描互不约束；跨扫描查询直接报错。"""

    def _two_scan_case(self) -> CaseData:
        cfg = CaseConfig(bands=("b1", "b2"), tolerance=1e-9, range_max=10.0)
        case = CaseData(
            config=cfg,
            colorants={"X": Colorant(id="X", response=(1.0, 1.0))},
            papers={"P": Paper(id="P", response=(0.2, 0.3))},
            gain_candidates=(1.0, 2.0),
            dark_candidates=(0.0,),
            records=[],
            query_ink_ids=("ink_A", "ink_B"),
        )
        r = Recipe((("X", 1),))
        c1 = Calibration(1.0, 0.0)
        c2 = Calibration(2.0, 0.0)
        y1 = forward_reading(case, "P", r, c1)
        y2 = forward_reading(case, "P", r, c2)
        case.records = [
            Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P", reading=y1),
            Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P", reading=y1),
            Record(id="card_s1", role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id="P",
                   reading=y1, recipe=r),
            # S2 是另一次扫描，使用另一组校准；不得约束 S1 的结论
            Record(id="ink_C", role=ROLE_UNKNOWN_INK, scan_id="S2", paper_id="P", reading=y2),
            Record(id="card_s2", role=ROLE_CALIBRATION_CARD, scan_id="S2", paper_id="P",
                   reading=y2, recipe=r),
        ]
        return case

    def test_other_scan_records_do_not_constrain_query_scan(self):
        case = self._two_scan_case()
        res = analyze_case(case)
        self.assertEqual(res.scan_id, "S1")
        self.assertEqual(res.status, STATUS_NECESSARILY_SAME)
        self.assertEqual([c.key() for c in res.feasible_calibrations], [(1.0, 0.0)])

    def test_query_inks_in_different_scans_rejected(self):
        case = self._two_scan_case()
        case.query_ink_ids = ("ink_A", "ink_C")
        with self.assertRaises(ValueError):
            analyze_case(case)

    def test_missing_cards_in_scan_rejected(self):
        cfg = CaseConfig(bands=("b1",))
        case = CaseData(
            config=cfg,
            colorants={"X": Colorant(id="X", response=(1.0,))},
            papers={"P": Paper(id="P", response=(0.2,))},
            gain_candidates=(1.0,), dark_candidates=(0.0,),
            records=[
                Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P",
                       reading=(1.2,)),
                Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P",
                       reading=(1.2,)),
            ],
            query_ink_ids=("ink_A", "ink_B"),
        )
        with self.assertRaises(ValueError):
            analyze_case(case)


if __name__ == "__main__":
    unittest.main(verbosity=2)
