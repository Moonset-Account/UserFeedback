"""匹配器单元测试：闭区间容差、基数最优与暴力枚举对照。"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution.geometry import PredictedMark  # noqa: E402
from attribution.matching import match_observations  # noqa: E402
from attribution.model import Mark  # noqa: E402


def preds_from_positions(positions):
    return [
        PredictedMark(
            phase=0.0,
            revolution=0,
            position=float(p),
            page_index=0,
            direction=1,
            spacing=1.0,
            phase0=0.0,
            circumference=1000.0,
        )
        for p in positions
    ]


def brute_force_best(observed, predicted):
    """枚举每个观测“不匹配或匹配某个未占用预测”，求最大基数下最小残差和。"""
    p_count = len(predicted)
    best_card = -1
    best_cost = float("inf")

    def rec(i, used, card, cost):
        nonlocal best_card, best_cost
        if i == len(observed):
            if card > best_card or (card == best_card and cost < best_cost):
                best_card = card
                best_cost = cost
            return
        # 该观测记为多记（不配对）
        rec(i + 1, used, card, cost)
        o = observed[i]
        for j, p in enumerate(predicted):
            if j in used:
                continue
            dist = abs(o.position - p.position)
            if dist <= o.error + 1e-9:
                rec(i + 1, used | {j}, card + 1, cost + dist)

    rec(0, set(), 0, 0.0)
    return best_card, best_cost


class TestMatching(unittest.TestCase):
    def test_exact_one_to_one_ordered(self):
        obs = [Mark(10.0, 0.0), Mark(30.0, 0.0), Mark(50.0, 0.0)]
        preds = preds_from_positions([10.0, 30.0, 50.0])
        pairs = match_observations(obs, preds)
        self.assertEqual(len(pairs), 3)
        self.assertEqual([(p.obs_index, p.pred_index) for p in pairs], [(0, 0), (1, 1), (2, 2)])
        self.assertAlmostEqual(sum(p.distance for p in pairs), 0.0)

    def test_tolerance_boundary_is_inclusive(self):
        preds = preds_from_positions([100.0])
        # 残差恰好等于误差半径 -> 必须匹配（题面“带误差”的边界）。
        pairs = match_observations([Mark(100.5, 0.5)], preds)
        self.assertEqual(len(pairs), 1)
        self.assertAlmostEqual(pairs[0].distance, 0.5)
        # 超出一个微小量 -> 不匹配。
        pairs = match_observations([Mark(100.5 + 1e-4, 0.5)], preds)
        self.assertEqual(pairs, [])

    def test_empty_side(self):
        self.assertEqual(match_observations([], preds_from_positions([1.0])), [])
        self.assertEqual(match_observations([Mark(1.0)], []), [])

    def test_crossed_assignments_resolved(self):
        # 两个观测与两个预测交叉可行，但顺序配对残差更小。
        obs = [Mark(10.0, 2.0), Mark(12.0, 2.0)]
        preds = preds_from_positions([10.5, 11.5])
        pairs = match_observations(obs, preds)
        self.assertEqual(len(pairs), 2)
        total = sum(p.distance for p in pairs)
        # 顺序配对：|10-10.5| + |12-11.5| = 1.0；交叉为 1.5+1.5=3.0
        self.assertAlmostEqual(total, 1.0, places=9)

    def test_random_cases_match_brute_force(self):
        rng = random.Random(424242)
        for trial in range(120):
            o_count = rng.randint(0, 5)
            p_count = rng.randint(0, 5)
            obs = [
                Mark(position=rng.uniform(0, 100), error=rng.choice([0.0, 0.5, 1.0, 3.0]))
                for _ in range(o_count)
            ]
            preds = preds_from_positions(rng.uniform(0, 100) for _ in range(p_count))
            pairs = match_observations(obs, preds)
            card = len(pairs)
            cost = sum(p.distance for p in pairs)
            brute_card, brute_cost = brute_force_best(obs, preds)
            self.assertEqual(
                card,
                brute_card,
                msg=f"trial {trial}: card {card} != brute {brute_card}",
            )
            if brute_card > 0:
                self.assertAlmostEqual(
                    cost, brute_cost, places=8,
                    msg=f"trial {trial}: cost {cost} != brute {brute_cost}",
                )
            # 匹配必须是双射且全部在容差内。
            self.assertEqual(len({p.obs_index for p in pairs}), card)
            self.assertEqual(len({p.pred_index for p in pairs}), card)
            for p in pairs:
                self.assertLessEqual(p.distance, p.tolerance + 1e-9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
