"""rebase_kv 的单元测试：正常场景、边界与多会话交错情况。

全部使用本地合成数据，仅标准库，离线运行：
    python3 -m unittest discover -s tests -v
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rebase_kv import (  # noqa: E402
    KeyCache,
    SessionView,
    dot,
    max_abs_diff,
    max_score_error,
    rebase_session,
    rotate_key,
)

DIM = 8          # 键维度
PAIRS = 3        # 参与旋转的通道对数（通道 6、7 不参与旋转）
N_POS = 6        # 逻辑位置数
TOL = 1e-6


def make_angles(scale, n, pairs=PAIRS):
    """合成角度表：angles[i][p] = scale * (i + 1) * 0.5 ** p。"""
    return [[scale * (i + 1) * (0.5 ** p) for p in range(pairs)] for i in range(n)]


def make_raw_keys(n, dim=DIM, seed=20261206):
    rng = random.Random(seed)
    return [[rng.uniform(-1.0, 1.0) for _ in range(dim)] for _ in range(n)]


class RebaseTestBase(unittest.TestCase):
    """构造一份共享的合成缓存：raw -> 按旧角度旋转 -> 写入缓存页。"""

    def setUp(self):
        self.cache = KeyCache(page_size=4)
        self.raw_keys = make_raw_keys(N_POS)
        self.old_angles = make_angles(scale=1.0, n=N_POS)
        self.refs = [
            self.cache.append_row(rotate_key(k, self.old_angles[i], PAIRS))
            for i, k in enumerate(self.raw_keys)
        ]
        self.view = SessionView(session_id="s0", refs=list(self.refs), version=0)
        # 目标：缩放表切换（如 2 倍位置重标定），位置映射 i -> i（等长映射）。
        self.new_angles = make_angles(scale=2.0, n=N_POS)
        self.target_positions = list(range(N_POS))

    def run_rebase(self, view, new_angles, target_version, target_positions=None,
                   old_angles=None, tol=TOL):
        return rebase_session(
            self.cache,
            view,
            self.old_angles if old_angles is None else old_angles,
            self.target_positions if target_positions is None else target_positions,
            new_angles,
            target_version,
            tol=tol,
            pair_count=PAIRS,
        )


class TestBasicRebase(RebaseTestBase):
    def test_rebased_rows_match_fresh_rotation(self):
        """正常场景：换基后的行与从原始未旋转键按新角度重算的行一致。"""
        result = self.run_rebase(self.view, self.new_angles, target_version=1)
        self.assertFalse(result.skipped)
        self.assertEqual(result.view.version, 1)
        self.assertEqual(len(result.rewritten), N_POS)
        self.assertEqual(result.shared, [])
        for i, rw in enumerate(result.rewritten):
            self.assertEqual(rw.logical_index, i)
            self.assertEqual(rw.old_ref, self.refs[i])
            fresh = rotate_key(self.raw_keys[i], self.new_angles[i], PAIRS)
            got = self.cache.read_row(rw.new_ref)
            self.assertLessEqual(max_abs_diff(got, fresh), 1e-9)

    def test_unrotated_channels_preserved(self):
        """未参与旋转的通道（>= 2*PAIRS）在换基后原样保留。"""
        result = self.run_rebase(self.view, self.new_angles, target_version=1)
        for i, rw in enumerate(result.rewritten):
            got = self.cache.read_row(rw.new_ref)
            for ch in range(2 * PAIRS, DIM):
                self.assertEqual(got[ch], self.raw_keys[i][ch])

    def test_query_dot_product_matches_recompute(self):
        """题面要求的校验：查询向量点积对照从原始未旋转键重算的结果。"""
        result = self.run_rebase(self.view, self.new_angles, target_version=1)
        rng = random.Random(7)
        query = [rng.uniform(-1.0, 1.0) for _ in range(DIM)]
        err = max_score_error(
            self.cache, result.view, self.raw_keys,
            self.target_positions, self.new_angles, query, pair_count=PAIRS,
        )
        self.assertLessEqual(err, 1e-9)

    def test_old_rows_untouched_after_rebase(self):
        """写时复制：旧物理行内容在换基后保持不变。"""
        before = [self.cache.read_row(ref) for ref in self.refs]
        self.run_rebase(self.view, self.new_angles, target_version=1)
        after = [self.cache.read_row(ref) for ref in self.refs]
        self.assertEqual(before, after)


class TestIdempotency(RebaseTestBase):
    def test_repeated_switch_to_same_version_does_not_rotate(self):
        """重复切换到同一版本不会再次旋转：无改写、引用表不变、缓存行数不变。"""
        first = self.run_rebase(self.view, self.new_angles, target_version=1)
        rows_after_first = self.cache.row_count()
        second = self.run_rebase(first.view, self.new_angles, target_version=1)
        self.assertTrue(second.skipped)
        self.assertEqual(second.rewritten, [])
        self.assertIs(second.view, first.view)
        self.assertEqual(second.view.refs, first.view.refs)
        self.assertEqual(self.cache.row_count(), rows_after_first)

    def test_initial_view_already_at_target_version(self):
        """初始视图版本即目标版本时直接跳过。"""
        view = SessionView(session_id="sX", refs=list(self.refs), version=3)
        result = self.run_rebase(view, self.new_angles, target_version=3)
        self.assertTrue(result.skipped)
        self.assertEqual(result.shared, list(range(N_POS)))


class TestBoundary(RebaseTestBase):
    def test_delta_within_tol_shares_row(self):
        """边界：差角在浮点误差容忍内 -> 复用旧行，不改写，但版本仍推进。"""
        eps = TOL / 4
        near_angles = [[a + eps for a in row] for row in self.old_angles]
        rows_before = self.cache.row_count()
        result = self.run_rebase(self.view, near_angles, target_version=1)
        self.assertFalse(result.skipped)
        self.assertEqual(result.rewritten, [])
        self.assertEqual(result.shared, list(range(N_POS)))
        self.assertEqual(result.view.refs, self.refs)
        self.assertEqual(result.view.version, 1)
        self.assertEqual(self.cache.row_count(), rows_before)

    def test_delta_just_above_tol_rotates(self):
        """边界：差角刚超过容忍 -> 必须改写。"""
        eps = TOL * 4
        far_angles = [[a + eps for a in row] for row in self.old_angles]
        result = self.run_rebase(self.view, far_angles, target_version=1)
        self.assertEqual(len(result.rewritten), N_POS)

    def test_empty_session(self):
        """边界：空会话（无逻辑位置）换基不产生任何改写。"""
        empty = SessionView(session_id="empty", refs=[], version=0)
        result = rebase_session(
            self.cache, empty, [], [], self.new_angles,
            target_version=1, tol=TOL, pair_count=PAIRS,
        )
        self.assertFalse(result.skipped)
        self.assertEqual(result.view.refs, [])
        self.assertEqual(result.view.version, 1)
        self.assertEqual(result.rewritten, [])

    def test_all_channels_rotated_when_pairs_cover_dim(self):
        """边界：pair_count 覆盖全部通道时无保留通道。"""
        dim = 6
        pairs = 3
        cache = KeyCache(page_size=2)
        raw = make_raw_keys(3, dim=dim, seed=1)
        old = make_angles(1.0, 3, pairs=pairs)
        new = make_angles(1.5, 3, pairs=pairs)
        refs = [cache.append_row(rotate_key(k, old[i], pairs)) for i, k in enumerate(raw)]
        view = SessionView(session_id="full", refs=refs, version=0)
        result = rebase_session(
            cache, view, old, [0, 1, 2], new,
            target_version=1, tol=TOL, pair_count=pairs,
        )
        for i, rw in enumerate(result.rewritten):
            fresh = rotate_key(raw[i], new[i], pairs)
            self.assertLessEqual(max_abs_diff(cache.read_row(rw.new_ref), fresh), 1e-9)

    def test_odd_dim_leftover_channel_preserved(self):
        """边界：奇数维度时末尾通道不参与旋转且原样保留。"""
        dim = 5
        pairs = 2
        cache = KeyCache(page_size=2)
        raw = make_raw_keys(2, dim=dim, seed=2)
        old = make_angles(1.0, 2, pairs=pairs)
        new = make_angles(3.0, 2, pairs=pairs)
        refs = [cache.append_row(rotate_key(k, old[i], pairs)) for i, k in enumerate(raw)]
        view = SessionView(session_id="odd", refs=refs, version=0)
        result = rebase_session(
            cache, view, old, [0, 1], new,
            target_version=1, tol=TOL, pair_count=pairs,
        )
        for i, rw in enumerate(result.rewritten):
            got = cache.read_row(rw.new_ref)
            self.assertEqual(got[4], raw[i][4])
            fresh = rotate_key(raw[i], new[i], pairs)
            self.assertLessEqual(max_abs_diff(got, fresh), 1e-9)

    def test_zero_tol_still_rotates_on_any_difference(self):
        """边界：tol=0 时任何非零差角都触发改写。"""
        tiny = [[a + 1e-12 for a in row] for row in self.old_angles]
        result = self.run_rebase(self.view, tiny, target_version=1, tol=0.0)
        self.assertEqual(len(result.rewritten), N_POS)

    def test_validation_errors(self):
        """边界：长度不一致、非法目标位置、非法参数必须报错。"""
        with self.assertRaises(ValueError):
            rebase_session(
                self.cache, self.view, self.old_angles[:-1],
                self.target_positions, self.new_angles, 1, pair_count=PAIRS,
            )
        with self.assertRaises(ValueError):
            rebase_session(
                self.cache, self.view, self.old_angles,
                self.target_positions[:-1], self.new_angles, 1, pair_count=PAIRS,
            )
        with self.assertRaises(ValueError):
            rebase_session(
                self.cache, self.view, self.old_angles,
                [0] * (N_POS - 1) + [len(self.new_angles)], self.new_angles, 1,
                pair_count=PAIRS,
            )
        with self.assertRaises(ValueError):
            rebase_session(
                self.cache, self.view, self.old_angles,
                self.target_positions, self.new_angles, 1, tol=-1.0, pair_count=PAIRS,
            )
        with self.assertRaises(ValueError):
            KeyCache(page_size=0)


class TestInterleavedSessions(RebaseTestBase):
    def test_shared_physical_row_divergent_targets(self):
        """交错：两会话引用同一物理行但映射到不同目标位置。

        会话 B 复用会话 A 的全部物理行；A 换基到版本 1（恒等位置映射），
        B 换基到版本 2（反向位置映射）。两边都必须读到各自正确的键，
        且旧物理行保持可读。
        """
        view_b = SessionView(session_id="s1", refs=list(self.refs), version=0)
        rows_before = self.cache.row_count()

        res_a = self.run_rebase(self.view, self.new_angles, target_version=1)
        reversed_map = list(reversed(range(N_POS)))
        res_b = self.run_rebase(
            view_b, self.new_angles, target_version=2, target_positions=reversed_map,
        )

        # 旧会话仍可通过旧引用读到旧键（旧物理行未被改写）。
        for i, ref in enumerate(self.refs):
            old_key = rotate_key(self.raw_keys[i], self.old_angles[i], PAIRS)
            self.assertEqual(self.cache.read_row(ref), old_key)

        # 两个会话的新行分别等于各自映射下从原始键重算的结果。
        for i in range(N_POS):
            fresh_a = rotate_key(self.raw_keys[i], self.new_angles[i], PAIRS)
            self.assertLessEqual(
                max_abs_diff(self.cache.read_row(res_a.view.refs[i]), fresh_a), 1e-9)
            fresh_b = rotate_key(self.raw_keys[i], self.new_angles[reversed_map[i]], PAIRS)
            self.assertLessEqual(
                max_abs_diff(self.cache.read_row(res_b.view.refs[i]), fresh_b), 1e-9)

        # 反向映射下 A、B 的引用表不同（验证映射确实生效）。
        self.assertNotEqual(res_a.view.refs, res_b.view.refs)
        # 写时复制：物理行数 = 旧行 + A 的新行 + B 的新行。
        self.assertEqual(self.cache.row_count(), rows_before + 2 * N_POS)

    def test_old_session_continues_serving_during_peer_rebase(self):
        """交错：会话 A 换基后，未换基的会话 B 点积结果不变。"""
        view_b = SessionView(session_id="s1", refs=list(self.refs), version=0)
        rng = random.Random(11)
        query = [rng.uniform(-1.0, 1.0) for _ in range(DIM)]
        scores_before = [dot(query, self.cache.read_row(r)) for r in view_b.refs]

        self.run_rebase(self.view, self.new_angles, target_version=1)
        scores_after = [dot(query, self.cache.read_row(r)) for r in view_b.refs]
        self.assertEqual(scores_before, scores_after)

    def test_interleaved_version_ladder(self):
        """交错：同一会话逐级切换版本，每级结果都与从原始键重算一致。"""
        angles_v1 = make_angles(2.0, N_POS)
        angles_v2 = make_angles(0.5, N_POS)
        # v0 -> v1
        r1 = self.run_rebase(self.view, angles_v1, target_version=1)
        # v1 -> v2：old_angles 为上一级换基后缓存坐标对应的角度表。
        r2 = self.run_rebase(
            r1.view, angles_v2, target_version=2, old_angles=angles_v1,
        )
        query = [0.3 * (i + 1) for i in range(DIM)]
        err = max_score_error(
            self.cache, r2.view, self.raw_keys,
            self.target_positions, angles_v2, query, pair_count=PAIRS,
        )
        self.assertLessEqual(err, 1e-9)
        # 幂等：v2 再切 v2 不旋转。
        r3 = self.run_rebase(r2.view, angles_v2, target_version=2, old_angles=angles_v2)
        self.assertTrue(r3.skipped)


class TestHelpers(unittest.TestCase):
    def test_rotate_key_composes(self):
        """R(b)·R(a) = R(a+b)：分步旋转与一次性旋转等价（换基正确性的数学基础）。"""
        rng = random.Random(3)
        raw = [rng.uniform(-1, 1) for _ in range(DIM)]
        a = [0.7, -1.2, 2.0]
        b = [1.1, 0.3, -0.9]
        step = rotate_key(rotate_key(raw, a, PAIRS), b, PAIRS)
        once = rotate_key(raw, [x + y for x, y in zip(a, b)], PAIRS)
        self.assertLessEqual(max_abs_diff(step, once), 1e-9)

    def test_dot_and_max_abs_diff_validation(self):
        with self.assertRaises(ValueError):
            dot([1.0], [1.0, 2.0])
        with self.assertRaises(ValueError):
            max_abs_diff([1.0], [])
        self.assertEqual(dot([1.0, 2.0], [3.0, 4.0]), 11.0)
        self.assertEqual(max_abs_diff([], []), 0.0)


if __name__ == "__main__":
    unittest.main()
