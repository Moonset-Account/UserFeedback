"""题面关键交错情形的专项测试：

1. ``twist_switch_contradiction``：两处墨迹单独穷尽拟合都唯一指向同一
   配方，但校色卡把共享校准锁到另一组 -> 联合结论必须从“看似必然同”
   翻转为“整次测量矛盾”，且诊断给出校准分组证据。
2. ``twist_alias_flip``：单独拟合假设的增益下两墨唯一同配方（线性别名），
   校色卡联合锁定真实增益后两墨对应不同真实配方 -> 翻转为“必然不同”。
3. 饱和删失不等式的方向与边界。
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from forensic_recipe.model import (  # noqa: E402
    STATUS_CONTRADICTION,
    STATUS_NECESSARILY_DIFFERENT,
    ROLE_UNKNOWN_INK,
    Calibration,
    CaseConfig,
    CaseData,
    Colorant,
    Paper,
    Recipe,
    Record,
    evaluate_bands,
    forward_reading,
)
from forensic_recipe.enumeration import (  # noqa: E402
    analyze_case,
    fit_ink_standalone,
    fit_ink_under_calibration,
    render_text_report,
)
from forensic_recipe.synthetic import build_scenario  # noqa: E402


class TwistSwitchContradictionTests(unittest.TestCase):
    """题面主句情形：单独拟合都看似唯一，校色卡放入后那套增益不成立。"""

    def setUp(self):
        self.case, self.exp = build_scenario("twist_switch_contradiction")
        self.c_x = Calibration(2.0, 0.0)   # 单独拟合所要求的增益
        self.c0 = Calibration(1.0, 0.0)    # 校色卡强制的共享增益
        self.rx = Recipe((("C_blk", 1),))

    def test_standalone_fits_each_unique_and_identical(self):
        """脱离卡片、每墨独立遍历全部校准×配方：各自唯一配方且相同。"""
        sa_a = fit_ink_standalone(self.case, "ink_A")
        sa_b = fit_ink_standalone(self.case, "ink_B")
        self.assertEqual(sa_a.unique_recipe(), self.rx)
        self.assertEqual(sa_b.unique_recipe(), self.rx)
        # 连校准都唯一指向 cX（这正是“单独看都看似唯一”的诱饵）
        self.assertEqual([c.key() for c in sa_a.calibrations], [(2.0, 0.0)])
        self.assertEqual([c.key() for c in sa_b.calibrations], [(2.0, 0.0)])
        # 固定 cX 下枚举同样只得到 RX
        self.assertEqual(
            fit_ink_under_calibration(self.case, "ink_A", self.c_x), [self.rx]
        )
        self.assertEqual(
            fit_ink_under_calibration(self.case, "ink_B", self.c_x), [self.rx]
        )

    def test_joint_analysis_flips_to_contradiction(self):
        res = analyze_case(self.case)
        # 联合模型结论不是单独拟合暗示的“必然同配方”
        self.assertEqual(res.status, STATUS_CONTRADICTION)
        self.assertEqual(res.status_zh, "整次测量矛盾")
        self.assertIsNotNone(res.contradiction)
        self.assertEqual(res.contradiction.stage, "ink_recipe")

        # 校色卡只接受 c0；单独拟合的 cX 被全部卡片拒绝
        self.assertEqual([c.key() for c in res.feasible_calibrations], [(1.0, 0.0)])
        ev0 = res.evaluation_for(self.c0)
        evx = res.evaluation_for(self.c_x)
        self.assertTrue(ev0.cards_ok)
        self.assertFalse(evx.cards_ok)
        self.assertEqual(set(evx.failing_cards), {"card_1", "card_2", "card_3"})

        # c0 下两处墨迹都没有任何相容配方 -> 不存在联合解
        self.assertEqual(ev0.ink_recipes["ink_A"], [])
        self.assertEqual(ev0.ink_recipes["ink_B"], [])

        # 诊断同时给出“墨迹可拟合的校准”，证明分歧来自校准换组
        ink_feas = res.contradiction.ink_feasible_calibrations
        self.assertIn((2.0, 0.0), [c.key() for c in ink_feas["ink_A"]])
        self.assertIn((2.0, 0.0), [c.key() for c in ink_feas["ink_B"]])
        self.assertEqual(
            [c.key() for c in res.contradiction.card_feasible_calibrations],
            [(1.0, 0.0)],
        )

        # 文本报告必须如实呈现结论与诊断
        text = render_text_report(res)
        self.assertIn("整次测量矛盾", text)
        self.assertIn("矛盾诊断", text)
        self.assertIn("gain=1, dark=0", text)
        self.assertIn("gain=2, dark=0", text)


class TwistAliasFlipTests(unittest.TestCase):
    """线性别名：诱饵校准下共同 RX，卡片校准下两墨真实配方不同。"""

    def setUp(self):
        self.case, self.exp = build_scenario("twist_alias_flip")
        self.c_x = Calibration(2.0, 0.0)
        self.c0 = Calibration(1.0, 0.0)
        self.rx = Recipe((("X", 1),))
        self.r_ta = Recipe((("TA", 1),))
        self.r_tb = Recipe((("TB", 1),))

    def test_separate_fixed_calibration_fits_both_unique_common_recipe(self):
        ra = fit_ink_under_calibration(self.case, "ink_A", self.c_x)
        rb = fit_ink_under_calibration(self.case, "ink_B", self.c_x)
        self.assertEqual(ra, [self.rx])
        self.assertEqual(rb, [self.rx])

    def test_alias_algebra_is_exact_within_float(self):
        # yA = F(cX, P_A, RX) == F(c0, P_A, R_TA)
        ya_spurious = forward_reading(self.case, "P_A", self.rx, self.c_x)
        ya_true = forward_reading(self.case, "P_A", self.r_ta, self.c0)
        yb_spurious = forward_reading(self.case, "P_B", self.rx, self.c_x)
        yb_true = forward_reading(self.case, "P_B", self.r_tb, self.c0)
        for a, b in zip(ya_spurious, ya_true):
            self.assertTrue(math.isclose(a, b, abs_tol=1e-12))
        for a, b in zip(yb_spurious, yb_true):
            self.assertTrue(math.isclose(a, b, abs_tol=1e-12))

    def test_joint_analysis_flips_to_necessarily_different(self):
        res = analyze_case(self.case)
        self.assertEqual(res.status, STATUS_NECESSARILY_DIFFERENT)
        self.assertEqual([c.key() for c in res.feasible_calibrations], [(1.0, 0.0)])
        self.assertFalse(res.evaluation_for(self.c_x).cards_ok)

        ev0 = res.evaluation_for(self.c0)
        self.assertEqual(ev0.ink_recipes["ink_A"], [self.r_ta])
        self.assertEqual(ev0.ink_recipes["ink_B"], [self.r_tb])

        self.assertIsNone(res.same_witness)
        w = res.different_witness
        self.assertIsNotNone(w)
        self.assertTrue(w.all_compatible())
        self.assertEqual(w.calibration, self.c0)
        self.assertEqual(w.recipes["ink_A"], self.r_ta)
        self.assertEqual(w.recipes["ink_B"], self.r_tb)
        # 见证可代回全部卡片与两墨读数
        self.assertEqual({ev.record_id for ev in w.evidence},
                         {"ink_A", "ink_B", "card_1", "card_2", "card_3"})


class SaturationInequalityTests(unittest.TestCase):
    """饱和端只记录端点：判定方向必须是“预测达到/超过量程”。"""

    def _case(self, tol=1e-9, range_max=1.0):
        cfg = CaseConfig(bands=("w1", "w2"), tolerance=tol, range_max=range_max)
        return CaseData(
            config=cfg,
            colorants={"S": Colorant(id="S", response=(0.9, 0.1))},
            papers={"P": Paper(id="P", response=(0.3, 0.3))},
            gain_candidates=(1.0,), dark_candidates=(0.0,), records=[],
        )

    def test_censored_constraint_direction(self):
        case = self._case()
        rec = Record(
            id="ink", role=ROLE_UNKNOWN_INK,
            scan_id="S", paper_id="P", reading=(1.0, 0.4),
            saturated_bands=(0,),
        )
        # 真实配方 S×1 @ c0 -> 带0 pred=1.2（饱和），带1 pred=0.4（精确）
        pred = forward_reading(case, "P", Recipe((("S", 1),)), Calibration(1.0, 0.0))
        checks = evaluate_bands(case, rec, pred)
        self.assertTrue(all(c.compatible for c in checks))
        self.assertTrue(checks[0].saturated and checks[0].compatible)
        # 反例：带0 预测只有 0.8（远低于饱和端），必须判不相容
        bad = evaluate_bands(case, rec, (0.8, 0.4))
        self.assertFalse(bad[0].compatible)
        self.assertTrue(bad[1].compatible)

    def test_saturated_endpoint_never_used_as_exact_value(self):
        case = self._case(tol=1e-6)
        rec = Record(
            id="ink", role="unknown_ink", scan_id="S", paper_id="P",
            reading=(1.0, 0.4), saturated_bands=(0,),
        )
        # 即使预测比记录的饱和端高出很多（1.9），只要超过量程就相容
        checks = evaluate_bands(case, rec, (1.9, 0.4))
        self.assertTrue(checks[0].compatible)
        self.assertEqual(checks[0].residual, 1.9 - 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
