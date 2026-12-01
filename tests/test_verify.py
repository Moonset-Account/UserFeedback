"""端到端签认测试：全局变换共选、阈值判定、超限定位、逐笔诊断。

几何约定：``Transform(angle, tx, ty).apply(p) = R(angle)*p + (tx, ty)``，
它表示把采样点"校正"回模板坐标系的变换。因此构造物理上被扰动的采样时，
对模板点施加该校正变换的逆 :func:`inverse_apply`，二者在身份候选下精确抵消。
"""

import math
import unittest

from signature_verify import (
    Packet,
    Point,
    Transform,
    reassemble,
    verify_signature,
)


def pts(coords):
    return tuple(Point(x, y) for x, y in coords)


def inverse_apply(transform: Transform, point) -> Point:
    """校正变换 T = R p + t 的逆：R^-1 (p - t)。"""
    p = Point.coerce(point)
    a = -transform.angle_rad
    c, s = math.cos(a), math.sin(a)
    dx, dy = p.x - transform.tx, p.y - transform.ty
    return Point(dx * c - dy * s, dx * s + dy * c)


def perturb(transform: Transform, stroke):
    return tuple(inverse_apply(transform, p) for p in stroke)


IDENTITY = Transform(0.0, 0.0, 0.0, name="identity")
PLUS90 = Transform(math.pi / 2, 0.0, 0.0, name="+90")
MINUS90 = Transform(-math.pi / 2, 0.0, 0.0, name="-90")
SHIFT = Transform(0.0, 10.0, -3.0, name="shift(10,-3)")


class TestVerifyHappyPath(unittest.TestCase):
    def setUp(self):
        # 两笔模板：一横、一竖，形状不同，交叉配对在小阈值下无法通过。
        self.template = [
            pts([(0, 0), (5, 0), (10, 0)]),
            pts([(0, 0), (0, 5), (0, 10)]),
        ]
        self.transforms = [IDENTITY, SHIFT]

    def test_exact_template_passes(self):
        result = verify_signature(
            self.template, self.template, self.transforms,
            threshold_sq=1.0,
        )
        self.assertTrue(result.accepted, result.reason)
        self.assertTrue(result.below_threshold)
        self.assertEqual(result.transform.name, "identity")
        self.assertEqual(
            [m.sample_index for m in result.correspondence], [0, 1]
        )
        for m in result.correspondence:
            self.assertEqual(m.bottleneck, 0.0)
            self.assertTrue(m.passed)
            self.assertEqual(m.point_pairs[0], (0, 0))
            self.assertEqual(m.point_pairs[-1], (2, 2))
        self.assertEqual(result.failed_template_indices, ())

    def test_translated_sample_uses_shared_transform(self):
        # 采样物理上被平移 -(10,-3)，用 SHIFT 候选校正后与模板重合。
        sample = [perturb(SHIFT, s) for s in self.template]
        result = verify_signature(
            self.template, sample, self.transforms, threshold_sq=1.0
        )
        self.assertTrue(result.accepted, result.reason)
        self.assertEqual(result.transform.name, "shift(10,-3)")
        self.assertEqual(result.overall_bottleneck, 0.0)

    def test_swap_independent_strokes_accepted(self):
        # 没有先写约束：两笔书写顺序交换，库应通过对应搜索重新配对。
        sample = [self.template[1], self.template[0]]
        result = verify_signature(
            self.template, sample, [IDENTITY], threshold_sq=100.0
        )
        self.assertTrue(result.accepted, result.reason)
        self.assertEqual(
            [m.sample_index for m in result.correspondence], [1, 0]
        )

    def test_precedence_blocks_swap(self):
        # 交换的采样 + 先写约束：唯一保持先后的同序对应又是错配，
        # 小阈值下两笔均超限；而去掉约束后交换对应即可通过，
        # 从而证明拦截来自先写约束而非数据本身。
        sample = [self.template[1], self.template[0]]
        blocked = verify_signature(
            self.template, sample, [IDENTITY],
            threshold_sq=1.0, precedence_pairs=[(0, 1)],
        )
        self.assertFalse(blocked.accepted)
        # 约束下对应仍是同序双射，错配导致两笔都超限。
        self.assertEqual(blocked.failed_template_indices, (0, 1))
        self.assertEqual(
            [m.sample_index for m in blocked.correspondence], [0, 1]
        )

        unblocked = verify_signature(
            self.template, sample, [IDENTITY],
            threshold_sq=1.0, precedence_pairs=(),
        )
        self.assertTrue(unblocked.accepted, unblocked.reason)
        self.assertEqual(
            [m.sample_index for m in unblocked.correspondence], [1, 0]
        )

    def test_infeasible_correspondence_reason(self):
        # 构造真正无可行双射的情形：3 笔上的循环先写约束。
        strokes = [
            pts([(0, 0), (1, 0)]),
            pts([(0, 0), (0, 1)]),
            pts([(2, 2), (3, 3)]),
        ]
        result = verify_signature(
            strokes, strokes, [IDENTITY], threshold_sq=1.0,
            precedence_pairs=[(0, 1), (1, 2), (2, 0)],
        )
        self.assertFalse(result.accepted)
        self.assertIn("先写", result.reason)

    def test_threshold_equality_is_not_below(self):
        # 采样整体横向偏移 1：每点平方距离恰为 1，阈值也取 1，
        # "低于"是严格小于，故不通过。
        shifted = [
            pts([(1, 0), (6, 0), (11, 0)]),
            pts([(1, 0), (1, 5), (1, 10)]),
        ]
        equal = verify_signature(
            self.template, shifted, [IDENTITY], threshold_sq=1.0
        )
        self.assertFalse(equal.below_threshold)
        self.assertEqual(equal.failed_template_indices, (0, 1))

        below = verify_signature(
            self.template, shifted, [IDENTITY], threshold_sq=1.0001
        )
        self.assertTrue(below.below_threshold)

    def test_stroke_count_mismatch(self):
        result = verify_signature(
            self.template, [self.template[0]], [IDENTITY],
            threshold_sq=1.0,
        )
        self.assertFalse(result.accepted)
        self.assertIn("笔划数不一致", result.reason)

    def test_no_transforms_rejected(self):
        with self.assertRaises(ValueError):
            verify_signature(
                self.template, self.template, [], threshold_sq=1.0
            )

    def test_single_point_strokes(self):
        t = [pts([(0, 0)])]
        s = [pts([(3, 4)])]  # 平方距离 25
        ok = verify_signature(t, s, [IDENTITY], threshold_sq=26.0)
        self.assertTrue(ok.accepted)
        no = verify_signature(t, s, [IDENTITY], threshold_sq=25.0)
        self.assertFalse(no.accepted)
        self.assertEqual(no.correspondence[0].bottleneck, 25.0)

    def test_empty_template_rejected(self):
        with self.assertRaises(ValueError):
            verify_signature([], [], [IDENTITY], threshold_sq=1.0)

    def test_intra_stroke_repeated_adjacent_samples(self):
        # 采样在中间多采了一个重复位置；首末点仍分别对应，
        # 库应允许同一模板点重复对应相邻样点并精确通过。
        template = [pts([(0, 0), (5, 0), (10, 0)])]
        sample = [pts([(0, 0), (5, 0), (5, 0), (10, 0)])]
        result = verify_signature(
            template, sample, [IDENTITY], threshold_sq=1.0
        )
        self.assertTrue(result.accepted, result.reason)
        match = result.correspondence[0]
        self.assertEqual(match.bottleneck, 0.0)
        self.assertEqual(match.point_pairs[0], (0, 0))
        self.assertEqual(match.point_pairs[-1], (2, 3))
        self.assertIn((1, 1), match.point_pairs)
        self.assertIn((1, 2), match.point_pairs)


class TestOppositeRotationDiagnosis(unittest.TestCase):
    """题面重点：两笔各自能过，但需要相反的旋转；全局只能共选一次。"""

    def setUp(self):
        # 一横一竖，并声明横必须先写：对应被锁定为同序双射，
        # 排除"横竖互换"这条退路，使两个候选旋转各自只能救一笔。
        self.template = [
            pts([(0, 0), (4, 0)]),
            pts([(0, 0), (0, 4)]),
        ]
        # 采样按书写顺序：笔0物理上被 +90 旋转，笔1物理上被 -90 旋转；
        # 用各校正的逆（即反向旋转）施加到模板点上构造。
        self.sample = [
            perturb(PLUS90, self.template[0]),
            perturb(MINUS90, self.template[1]),
        ]
        self.transforms = [PLUS90, MINUS90]
        self.precedence = [(0, 1)]

    def test_two_strokes_need_opposite_rotations(self):
        result = verify_signature(
            self.template, self.sample, self.transforms,
            threshold_sq=1.0, precedence_pairs=self.precedence,
        )
        # 全局变换无论选哪个，都有一笔对不齐 -> 整次签认不通过。
        self.assertFalse(result.accepted)
        self.assertFalse(result.below_threshold)
        self.assertEqual(len(result.failed_template_indices), 1)

        # 诊断：每支笔单独看都存在能让它通过的变换，且方向相反。
        solo0_t, solo0_b = result.solo_best[0]
        solo1_t, solo1_b = result.solo_best[1]
        self.assertEqual(solo0_t.name, "+90")
        self.assertEqual(solo1_t.name, "-90")
        self.assertEqual(solo0_b, 0.0)
        self.assertEqual(solo1_b, 0.0)

        # 选中的全局变换下，能明确指出是哪一支模板笔超限及其瓶颈。
        failed = result.failed_template_indices[0]
        match = result.correspondence[failed]
        self.assertFalse(match.passed)
        self.assertGreaterEqual(match.bottleneck, 1.0)
        self.assertIn(str(failed), result.reason)

    def test_global_transform_is_shared_not_per_stroke(self):
        # 若错误地允许逐笔自选变换则会通过；正确实现下必须失败，
        # 且两个候选变换下都恰好只有一笔超限。
        result = verify_signature(
            self.template, self.sample, self.transforms,
            threshold_sq=0.5, precedence_pairs=self.precedence,
        )
        self.assertFalse(result.below_threshold)
        self.assertEqual(len(result.failed_template_indices), 1)

    def test_each_transform_rescues_exactly_one_stroke(self):
        # 分别只用单一候选变换评估：+90 救笔0、-90 救笔1。
        plus = verify_signature(
            self.template, self.sample, [PLUS90],
            threshold_sq=1.0, precedence_pairs=self.precedence,
        )
        minus = verify_signature(
            self.template, self.sample, [MINUS90],
            threshold_sq=1.0, precedence_pairs=self.precedence,
        )
        self.assertEqual(plus.failed_template_indices, (1,))
        self.assertEqual(minus.failed_template_indices, (0,))


class TestEndToEndWithReassembly(unittest.TestCase):
    def test_packets_to_verification_full_pipeline(self):
        template = [
            pts([(0, 0), (5, 0)]),
            pts([(1, 1), (1, 6)]),
        ]
        # 乱序 + 重传的分包，抬笔切两笔；采样物理上被同一平移扰动。
        shifted0 = perturb(SHIFT, template[0])
        shifted1 = perturb(SHIFT, template[1])
        packets = [
            Packet("sess", 3, [shifted1[1]], pen_up=True),
            Packet("sess", 0, [shifted0[0]]),
            Packet("sess", 1, [shifted0[1]], pen_up=True),
            Packet("sess", 2, [shifted1[0]]),
            Packet("sess", 0, [shifted0[0]]),  # 重传
        ]
        reassembled = reassemble(packets)
        self.assertTrue(reassembled.complete, reassembled.reason)

        result = verify_signature(
            template, reassembled.strokes, [IDENTITY, SHIFT],
            threshold_sq=1.0,
        )
        self.assertTrue(result.accepted, result.reason)
        self.assertEqual(result.transform.name, "shift(10,-3)")

    def test_incomplete_sampling_short_circuits(self):
        packets = [
            Packet("s", 0, [(0, 0)]),
            Packet("s", 2, [(1, 1)], pen_up=True),  # 缺 seq=1
        ]
        reassembled = reassemble(packets)
        self.assertFalse(reassembled.complete)
        # 采样不完整时不应继续比对：调用方据此直接拒绝。
        self.assertEqual(reassembled.strokes, ())

    def test_conflicting_retransmission_is_incomplete(self):
        packets = [
            Packet("s", 0, [(0, 0), (1, 1)]),
            Packet("s", 0, [(0, 0), (2, 2)]),  # 重号异文
            Packet("s", 1, [(3, 3)], pen_up=True),
        ]
        reassembled = reassemble(packets)
        self.assertFalse(reassembled.complete)
        self.assertIn("重号异文", reassembled.reason)


if __name__ == "__main__":
    unittest.main()
