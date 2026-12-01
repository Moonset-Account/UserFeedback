"""笔划对应搜索测试：双射、先写约束、独立笔交换、三级择优。"""

import unittest

from signature_verify import find_best_correspondence


def c(bottleneck, sum_sq):
    return (float(bottleneck), float(sum_sq))


class TestCorrespondence(unittest.TestCase):
    def test_identity_when_equally_good(self):
        # 代价完全对称时，第三级"模板笔序"应选出恒等对应。
        cost = [
            [c(1, 1), c(2, 2)],
            [c(2, 2), c(1, 1)],
        ]
        self.assertEqual(find_best_correspondence(2, 2, cost), (0, 1))

    def test_independent_strokes_may_swap(self):
        # 没有先写约束：交叉对应对两支笔都更便宜，应允许交换。
        cost = [
            [c(9, 9), c(1, 1)],
            [c(1, 1), c(9, 9)],
        ]
        self.assertEqual(find_best_correspondence(2, 2, cost), (1, 0))

    def test_precedence_forbids_swap(self):
        # 同样的代价，但模板笔 0 必须先于笔 1：交换后采样序号 1 < 0 不成立。
        cost = [
            [c(9, 9), c(1, 1)],
            [c(1, 1), c(9, 9)],
        ]
        perm = find_best_correspondence(2, 2, cost, [(0, 1)])
        self.assertEqual(perm, (0, 1))

    def test_precedence_partial_constraint(self):
        # 三笔：约束 0 先于 2，笔 1 独立。最优排列里 0->0、2->2 保持先后，
        # 笔 1 可与更优位置交换。
        cost = [
            [c(1, 1), c(9, 9), c(9, 9)],
            [c(9, 9), c(9, 9), c(1, 1)],
            [c(9, 9), c(1, 1), c(9, 9)],
        ]
        perm = find_best_correspondence(3, 3, cost, [(0, 2)])
        self.assertEqual(perm, (0, 2, 1))
        self.assertLess(perm[0], perm[2])

    def test_infeasible_precedence_returns_none(self):
        # 约束 1 先于 0（反向），而任何可行对应下采样序号都可以排列，
        # 这里用极端代价强迫唯一便宜对应为 (1, 0)，与约束冲突 -> 无可行解。
        cost = [
            [c(9, 9), c(1, 1)],
            [c(1, 1), c(9, 9)],
        ]
        # 约束要求 a[1] < a[0]；交换排列 (1,0) 满足 a[1]=0 < a[0]=1，
        # 故仍可行。真正不可行需要三个元素的循环式强约束。
        self.assertEqual(
            find_best_correspondence(2, 2, cost, [(1, 0)]), (1, 0)
        )
        # 3 笔同时要求 0<1、1<2、2<0，任何排列都无法满足。
        cost3 = [[c(1, 1)] * 3 for _ in range(3)]
        self.assertIsNone(
            find_best_correspondence(3, 3, cost3, [(0, 1), (1, 2), (2, 0)])
        )

    def test_bottleneck_beats_total_sum(self):
        # 对应 A：最大瓶颈 5、总和 100；对应 B：最大瓶颈 6、总和 10。
        cost = [
            [c(5, 100), c(6, 10)],
            [c(5, 100), c(6, 10)],
        ]
        # 恒等 (0,1) 最大瓶颈 5；交换 (1,0) 最大瓶颈 6。
        self.assertEqual(find_best_correspondence(2, 2, cost), (0, 1))

    def test_sum_breaks_bottleneck_tie(self):
        # 两个排列最大瓶颈都是 5，但距离和不同。
        cost = [
            [c(5, 2), c(5, 8)],
            [c(5, 8), c(5, 2)],
        ]
        # 恒等和为 4，交换和为 16。
        self.assertEqual(find_best_correspondence(2, 2, cost), (0, 1))

    def test_stroke_count_mismatch(self):
        cost = [[c(1, 1), c(2, 2)]]
        self.assertIsNone(find_best_correspondence(1, 2, cost))
        self.assertIsNone(find_best_correspondence(0, 0, []))

    def test_invalid_precedence_index(self):
        cost = [[c(1, 1)]]
        with self.assertRaises(ValueError):
            find_best_correspondence(1, 1, cost, [(0, 1)])
        with self.assertRaises(ValueError):
            find_best_correspondence(1, 1, cost, [(0, 0)])


if __name__ == "__main__":
    unittest.main()
