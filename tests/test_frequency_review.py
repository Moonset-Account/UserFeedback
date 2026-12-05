"""grid_forensics 的合成数据离线测试。

全部输入均在本地构造，不接触真实账户、设备或外部系统，
不包含任何攻击、漏洞利用或绕过性质的用例。
"""

from __future__ import annotations

import math
import random
import unittest
from dataclasses import FrozenInstanceError

from grid_forensics import AlignmentCandidate, find_alignments
from grid_forensics.frequency_review import pair_interval


def lcg_ref(length: int, scale: float = 1.0, offset: float = 50.0) -> list[float]:
    """确定性的整数哈希基准序列（有确定性结构，适合平坦区构造）。"""
    return [
        offset + scale * ((i * 2654435761) % 1000) / 10.0
        for i in range(length)
    ]


def random_ref(length: int, seed: int = 1234) -> list[float]:
    """固定种子的随机游走基准，无重复结构，用于唯一性断言。"""
    rng = random.Random(seed)
    values = [50.0]
    for _ in range(length - 1):
        values.append(values[-1] + rng.uniform(-0.3, 0.3))
    return values


class FindAlignmentsTest(unittest.TestCase):
    # ---- 1. 正常场景：变化序列下未剪接对齐唯一 ----
    def test_unique_unspliced_alignment(self) -> None:
        ref = random_ref(24)
        n, start, bias, tol = 8, 12, 0.3, 0.02
        obs = [ref[start + i] + bias for i in range(n)]

        result = find_alignments(obs, ref, tol)
        self.assertEqual(len(result), 1)
        c = result[0]
        self.assertEqual(c.start, start)
        self.assertEqual(c.end, start + n - 1)
        self.assertIsNone(c.splice_index)
        self.assertEqual(c.skipped_seconds, 0)
        self.assertFalse(c.is_spliced)
        # 全部配对中心均为 0.3，偏置区间应为 [0.28, 0.32]
        self.assertAlmostEqual(c.bias_low, bias - tol)
        self.assertAlmostEqual(c.bias_high, bias + tol)
        self.assertEqual(c.bias_interval, (c.bias_low, c.bias_high))

    def test_no_candidate_when_searching_only_unspliced_on_spliced_data(self) -> None:
        ref = random_ref(30)
        start, k, gap, n, bias = 5, 4, 6, 10, 0.25
        obs = [
            ref[start + i] + bias if i < k else ref[start + i + gap] + bias
            for i in range(n)
        ]
        # 默认不枚举剪接：形状在 k 处断裂，未剪接候选应为空
        self.assertEqual(find_alignments(obs, ref, 0.05), [])

    # ---- 2. 正常场景：一次剪接的起点/位置/跳秒被定位 ----
    def test_splice_basic(self) -> None:
        ref = random_ref(30)
        start, k, gap, n, bias, tol = 5, 4, 6, 10, 0.25, 0.05
        obs = [
            ref[start + i] + bias if i < k else ref[start + i + gap] + bias
            for i in range(n)
        ]
        result = find_alignments(obs, ref, tol, min_gap=3, max_gap=8)

        self.assertTrue(result)
        self.assertTrue(all(c.is_spliced for c in result))
        exact = [
            c
            for c in result
            if c.start == start
            and c.splice_index == k
            and c.skipped_seconds == gap
        ]
        self.assertEqual(len(exact), 1)
        c = exact[0]
        self.assertEqual(c.end, start + (n - 1) + gap)
        self.assertEqual(c.splice_ref_second, start + k + gap)
        self.assertAlmostEqual(c.bias_low, bias - tol)
        self.assertAlmostEqual(c.bias_high, bias + tol)
        # 区间外的偏置不应被接受
        self.assertNotIn(
            True,
            [
                cc.bias_low - 1e-9 <= bias + tol + 1 <= cc.bias_high
                for cc in result
            ],
        )

    # ---- 3. 前后两段必须共用同一个偏置 ----
    def test_shared_bias_required(self) -> None:
        ref = random_ref(20)
        start, k, gap, n = 2, 3, 2, 6
        # 前段只允许偏置 0，后段只允许偏置 10（tol=0，区间退化为点）
        obs_conflict = [
            ref[start + i] if i < k else ref[start + i + gap] + 10.0
            for i in range(n)
        ]
        result = find_alignments(obs_conflict, ref, 0.0, min_gap=1, max_gap=4)
        self.assertFalse(
            any(
                c.start == start
                and c.splice_index == k
                and c.skipped_seconds == gap
                for c in result
            )
        )
        # 未剪接同样无法调和两段
        self.assertEqual(find_alignments(obs_conflict, ref, 0.0), [])

        # 两段偏置一致后，该剪接位置应可行
        obs_ok = [
            ref[start + i] if i < k else ref[start + i + gap]
            for i in range(n)
        ]
        result_ok = find_alignments(obs_ok, ref, 0.0, min_gap=1, max_gap=4)
        self.assertTrue(
            any(
                c.start == start
                and c.splice_index == k
                and c.skipped_seconds == gap
                and c.bias_low == 0.0
                and c.bias_high == 0.0
                for c in result_ok
            )
        )

    # ---- 4. 平坦片段：证据不足，全部歧义保留 ----
    def test_flat_preserves_ambiguity(self) -> None:
        m, n = 12, 5
        ref = [50.0] * m
        obs = [50.3] * n
        tol = 0.1

        unspliced = find_alignments(obs, ref, tol)
        self.assertEqual(len(unspliced), m - n + 1)
        self.assertEqual([c.start for c in unspliced], list(range(m - n + 1)))
        self.assertTrue(all(not c.is_spliced for c in unspliced))
        self.assertTrue(
            all(
                abs(c.bias_low - 0.2) < 1e-12 and abs(c.bias_high - 0.4) < 1e-12
                for c in unspliced
            )
        )

        full = find_alignments(obs, ref, tol, min_gap=1, max_gap=3)
        # 未剪接起点 0..7 共 8 个；剪接起点 0..6，gap 数分别为
        # 3,3,3,3,3,2,1（共 18 组），每组有 n-1=4 个剪接位置 → 72 个
        spliced = [c for c in full if c.is_spliced]
        self.assertEqual(len(full), 8 + 18 * 4)
        self.assertEqual(len(spliced), 72)
        self.assertTrue(
            all(
                abs(c.bias_low - 0.2) < 1e-12 and abs(c.bias_high - 0.4) < 1e-12
                for c in full
            )
        )
        # 同一 (start,gap) 下剪接位置 1..4 全部保留
        sg = [c for c in spliced if c.start == 0 and c.skipped_seconds == 2]
        self.assertEqual(sorted(c.splice_index for c in sg), [1, 2, 3, 4])

    # ---- 5. 交错：平坦区内多个剪接位置同时可行 ----
    def test_interleaving_splice_positions_in_flat_zone(self) -> None:
        m = 20
        ref = lcg_ref(m)
        # 基准 5..14 秒为平坦片段，两侧为变化值
        for t in range(5, 15):
            ref[t] = 50.0
        start, gap, k0, n, bias = 2, 3, 5, 10, 0.0
        obs = [
            ref[start + i] + bias if i < k0
            else ref[start + i + gap] + bias
            for i in range(n)
        ]
        result = find_alignments(obs, ref, 0.0, min_gap=1, max_gap=4)

        at_sg = [
            c for c in result
            if c.start == start and c.skipped_seconds == gap
        ]
        # 平坦区内剪接落在 k=3..9 任一位置都能解释观测；
        # k=1/2 会把变化点 54.4 错配到平坦值 50.0，必须被拒绝。
        self.assertEqual(
            sorted(c.splice_index for c in at_sg), [3, 4, 5, 6, 7, 8, 9]
        )
        self.assertTrue(
            all(
                c.bias_interval == (0.0, 0.0)
                for c in at_sg
            )
        )
        # 平坦区同样允许“未剪接”解释，歧义一并保留
        self.assertTrue(
            any(not c.is_spliced and c.start == start for c in result)
        )

    # ---- 6. 剪接秒数区间的边界与交错 ----
    def test_gap_range_boundaries(self) -> None:
        m, n = 20, 6
        ref = [50.0] * m
        obs = [50.0] * n
        result = find_alignments(obs, ref, 0.0, min_gap=3, max_gap=5)

        unspliced = [c for c in result if not c.is_spliced]
        spliced = [c for c in result if c.is_spliced]
        self.assertEqual([c.start for c in unspliced], list(range(m - n + 1)))
        # gap 只取闭区间 [3,5]，2 与 6 不出现
        self.assertEqual(
            sorted(set(c.skipped_seconds for c in spliced)), [3, 4, 5]
        )
        # 剪接起点边界：max_start = m-n-min_gap = 11
        splice_starts = sorted(set(c.start for c in spliced))
        self.assertEqual(splice_starts, list(range(12)))
        # 起点 11 贴边界时仅最小 gap=3 可行（end 恰好到 m-1）
        edge = [c for c in spliced if c.start == 11]
        self.assertEqual(sorted(set(c.skipped_seconds for c in edge)), [3])
        self.assertTrue(all(c.end == m - 1 for c in edge))
        # 每个 (start,gap) 的剪接位置交错为 1..n-1
        self.assertEqual(
            sorted(set(c.splice_index for c in spliced)), list(range(1, n))
        )

    def test_splice_impossible_when_recording_fills_reference(self) -> None:
        ref = [50.0] * 5
        obs = [50.0] * 5
        result = find_alignments(obs, ref, 0.0, min_gap=1, max_gap=3)
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0].is_spliced)

    # ---- 7. 缺测空值 ----
    def test_all_none_recording_is_unconstrained(self) -> None:
        m, n = 12, 4
        ref = lcg_ref(m)
        obs: list[None] = [None] * n
        result = find_alignments(obs, ref, 0.0, min_gap=1, max_gap=2)

        # 未剪接起点 0..8；剪接起点 0..7，(start,gap) 共 15 组 × 3 个位置
        self.assertEqual(len(result), 9 + 15 * 3)
        self.assertTrue(
            all(
                math.isinf(c.bias_low) and c.bias_low < 0
                and math.isinf(c.bias_high) and c.bias_high > 0
                for c in result
            )
        )
        self.assertIsNone(pair_interval(None, ref[0], 0.0))
        self.assertIsNone(pair_interval(1.0, None, 0.0))

    def test_partial_missing_still_anchors(self) -> None:
        ref = random_ref(16, seed=77)
        start, n, bias = 4, 4, 1.5
        obs = [ref[start + i] + bias for i in range(n)]
        obs[1] = None  # 录音侧缺测一秒
        result = find_alignments(obs, ref, 0.0)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].start, start)
        self.assertEqual(result[0].bias_interval, (bias, bias))

        ref2 = ref[:]
        ref2[start + 2] = None  # 基准侧缺测一秒
        result2 = find_alignments(obs, ref2, 0.0)
        self.assertEqual(len(result2), 1)
        self.assertEqual(result2[0].start, start)

    # ---- 8. 误差半径的边界判定 ----
    def test_tolerance_boundary(self) -> None:
        ref = [10.0, 20.0, 30.0]
        obs = [10.5, 20.4, 30.6]  # 中心偏置 0.5/0.4/0.6
        # tol=0.1：三个闭区间在 0.5 处相切，可行
        ok = find_alignments(obs, ref, 0.1)
        self.assertEqual(len(ok), 1)
        self.assertAlmostEqual(ok[0].bias_low, 0.5)
        self.assertAlmostEqual(ok[0].bias_high, 0.5)
        # tol 略小：交集为空
        self.assertEqual(find_alignments(obs, ref, 0.09), [])
        # 单点配对的区间公式
        lo, hi = pair_interval(10.5, 10.0, 0.25)
        self.assertAlmostEqual(lo, 0.25)
        self.assertAlmostEqual(hi, 0.75)

    # ---- 9. 偏置区间随证据收窄 ----
    def test_bias_interval_narrows(self) -> None:
        ref = [0.0, 0.0]
        obs = [7.0, 9.0]
        result = find_alignments(obs, ref, 1.0)
        self.assertEqual(len(result), 1)
        # [6,8] ∩ [8,10] = {8}
        self.assertEqual(result[0].bias_interval, (8.0, 8.0))

        ref2 = random_ref(10, seed=99)
        obs2 = [v + 7.0 for v in ref2[3:7]]
        point = find_alignments(obs2, ref2, 0.0)
        self.assertEqual(len(point), 1)
        self.assertEqual(point[0].bias_interval, (7.0, 7.0))

    # ---- 10. 参数校验 ----
    def test_invalid_arguments(self) -> None:
        with self.assertRaises(ValueError):
            find_alignments([], [1.0, 2.0], 0.1)
        with self.assertRaises(ValueError):
            find_alignments([1.0], [], 0.1)
        with self.assertRaises(ValueError):
            find_alignments([1.0], [1.0], -0.1)
        with self.assertRaises(ValueError):
            find_alignments([1.0], [1.0], 0.0, min_gap=-1, max_gap=2)
        with self.assertRaises(ValueError):
            find_alignments([1.0], [1.0], 0.0, min_gap=5, max_gap=2)
        # 录音长于基准不算异常，只是没有可行候选
        self.assertEqual(find_alignments([1.0, 2.0], [1.0], 0.1), [])

    # ---- 11. 合成随机噪声，真实偏置始终落在候选区间内 ----
    def test_synthetic_noise_within_tolerance(self) -> None:
        rng = random.Random(42)
        m, n, start, bias, tol = 40, 10, 17, -0.37, 0.05
        ref = [50.0]
        for _ in range(m - 1):
            ref.append(ref[-1] + rng.uniform(-0.2, 0.2))
        obs = [
            ref[start + i] + bias + rng.uniform(-tol * 0.9, tol * 0.9)
            for i in range(n)
        ]
        result = find_alignments(obs, ref, tol)
        self.assertTrue(any(c.start == start for c in result))
        for c in result:
            self.assertLessEqual(c.bias_low - 1e-12, bias)
            self.assertLessEqual(bias, c.bias_high + 1e-12)

    # ---- 12. 数据类行为 ----
    def test_candidate_is_frozen_and_sorted(self) -> None:
        ref = [50.0] * 8
        obs = [50.0] * 3
        result = find_alignments(obs, ref, 0.0, min_gap=1, max_gap=2)
        keys = [
            (
                c.start,
                c.splice_index if c.splice_index is not None else -1,
                c.skipped_seconds,
            )
            for c in result
        ]
        self.assertEqual(keys, sorted(keys))
        self.assertIsInstance(result[0], AlignmentCandidate)
        with self.assertRaises(FrozenInstanceError):
            result[0].start = 99  # type: ignore[misc]

    # ---- 13. 默认不枚举剪接 ----
    def test_splice_search_disabled_by_default(self) -> None:
        ref = random_ref(15, seed=55)
        obs = ref[2:7]
        result = find_alignments(obs, ref, 0.0)
        self.assertTrue(all(not c.is_spliced for c in result))
        self.assertTrue(any(c.start == 2 for c in result))

    # ---- 14. 回归：剪接后第一个观测点自身的约束不得被漏掉 ----
    def test_first_post_splice_point_is_constrained(self) -> None:
        # 前段 i=0,1 用随机值锚定；平坦区使 k=3 可行；
        # 但 k=2 时 i=2 是变化值却要对到平坦值，必须失败。
        ref = lcg_ref(20)
        for t in range(5, 15):
            ref[t] = 50.0
        start, gap, n = 2, 3, 6
        obs = [
            ref[start + i] if i < 3 else ref[start + i + gap]
            for i in range(n)
        ]
        result = find_alignments(obs, ref, 0.0, min_gap=gap, max_gap=gap)
        ks = sorted(
            c.splice_index
            for c in result
            if c.start == start and c.skipped_seconds == gap
        )
        self.assertEqual(ks, [3, 4, 5])
        # 同一场景带容差时，k=2 也只有偏置区间能容纳全部配对才可行；
        # 这里 4.4 的差距远超 tol，依然必须被拒绝。
        result_tol = find_alignments(obs, ref, 0.5, min_gap=gap, max_gap=gap)
        ks_tol = sorted(
            c.splice_index
            for c in result_tol
            if c.start == start and c.skipped_seconds == gap
        )
        self.assertEqual(ks_tol, [3, 4, 5])


if __name__ == "__main__":
    unittest.main()
