"""Recipe/Calibration 值对象、正演公式与饱和删失判定的单元测试。"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from forensic_recipe.model import (  # noqa: E402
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


def _tiny_case(tolerance: float = 1e-9, range_max: float = 10.0) -> CaseData:
    cfg = CaseConfig(
        bands=("a", "b"), tolerance=tolerance, range_max=range_max,
        share_min=1, share_max=3, max_colorants=2,
    )
    return CaseData(
        config=cfg,
        colorants={"X": Colorant(id="X", response=(1.0, 2.0))},
        papers={"P": Paper(id="P", response=(0.5, 0.5))},
        gain_candidates=(1.0, 2.0),
        dark_candidates=(0.0, 0.1),
        records=[],
    )


class RecipeTests(unittest.TestCase):
    def test_canonical_recipe_from_dict_sorts_items(self):
        r = Recipe.from_dict(
            {"colorants": [{"id": "C_b", "share": 2}, {"id": "C_a", "share": 1}]}
        )
        self.assertEqual(r.items, (("C_a", 1), ("C_b", 2)))
        self.assertEqual(str(r), "C_a×1+C_b×2")
        self.assertEqual(r.to_dict()["colorants"][0]["id"], "C_a")

    def test_unsorted_constructor_rejected(self):
        with self.assertRaises(ValueError):
            Recipe((("C_b", 1), ("C_a", 2)))

    def test_duplicate_colorant_rejected(self):
        with self.assertRaises(ValueError):
            Recipe((("C_a", 1), ("C_a", 2)))

    def test_shares_must_be_positive_integers(self):
        for bad in (0, -1, 1.5, True):  # True 是 bool，不是合法整数份额
            with self.assertRaises(ValueError):
                Recipe((("C_a", bad),))

    def test_recipe_is_hashable_identity(self):
        r1 = Recipe((("C_a", 1), ("C_b", 2)))
        r2 = Recipe.from_dict(
            {"colorants": [{"id": "C_b", "share": 2}, {"id": "C_a", "share": 1}]}
        )
        self.assertEqual({r1, r2}, {r1})


class CalibrationTests(unittest.TestCase):
    def test_gain_must_be_positive(self):
        with self.assertRaises(ValueError):
            Calibration(gain=0.0, dark=0.0)
        with self.assertRaises(ValueError):
            Calibration(gain=-1.0, dark=0.0)

    def test_key_and_dict_roundtrip(self):
        c = Calibration(2.0, 0.02)
        self.assertEqual(c.key(), (2.0, 0.02))
        self.assertEqual(Calibration.from_dict(c.to_dict()), c)


class ForwardModelTests(unittest.TestCase):
    def test_forward_matches_hand_computed_linear_then_gain_dark(self):
        case = _tiny_case()
        recipe = Recipe((("X", 2),))  # 混合向量 (2,4)
        cal = Calibration(gain=2.0, dark=0.1)
        pred = forward_reading(case, "P", recipe, cal)
        # linear = paper(0.5,0.5) + (2,4) = (2.5,4.5)
        # y = 2*linear + 0.1 = (5.1, 9.1)
        self.assertTrue(math.isclose(pred[0], 5.1, abs_tol=1e-12))
        self.assertTrue(math.isclose(pred[1], 9.1, abs_tol=1e-12))

    def test_exact_band_equality_tolerance(self):
        case = _tiny_case(tolerance=1e-6)
        rec = Record(
            id="r", role="unknown_ink", scan_id="S", paper_id="P",
            reading=(1.0, 2.0),
        )
        ok_checks = evaluate_bands(case, rec, (1.0 + 0.5e-6, 2.0 - 0.5e-6))
        self.assertTrue(all(b.compatible for b in ok_checks))
        bad_checks = evaluate_bands(case, rec, (1.0 + 2e-6, 2.0))
        self.assertFalse(all(b.compatible for b in bad_checks))
        self.assertAlmostEqual(bad_checks[0].residual, 2e-6)

    def test_saturated_band_is_censored_inequality_not_exact(self):
        case = _tiny_case(tolerance=1e-6, range_max=1.0)
        rec = Record(
            id="sat", role="unknown_ink", scan_id="S", paper_id="P",
            reading=(1.0, 2.0), saturated_bands=(0,),
        )
        # 真实预测远超量程 -> 饱和端 1.0 仍相容（不能把 1.0 当精确值）
        over = evaluate_bands(case, rec, (1.2, 2.0))
        self.assertTrue(over[0].saturated)
        self.assertTrue(over[0].compatible)
        self.assertEqual(over[0].rule.startswith("censored_high"), True)
        # 预测恰好等于饱和端 -> 相容
        at_cap = evaluate_bands(case, rec, (1.0, 2.0))
        self.assertTrue(at_cap[0].compatible)
        # 预测明显低于量程 -> 不相容（删失下界被违反）
        under = evaluate_bands(case, rec, (0.99, 2.0))
        self.assertFalse(under[0].compatible)
        # 容差边界内的轻微低估仍相容
        near = evaluate_bands(case, rec, (1.0 - 5e-7, 2.0))
        self.assertTrue(near[0].compatible)

    def test_record_validation_rejects_card_without_recipe(self):
        with self.assertRaises(ValueError):
            Record(
                id="c", role="calibration_card", scan_id="S", paper_id="P",
                reading=(1.0, 2.0),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
