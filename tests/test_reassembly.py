"""分包还原测试：乱序、重送、重号异文、缺包、抬笔切笔、多会话。"""

import unittest

from signature_verify import Packet, Point, reassemble


def pk(session, seq, points, pen_up=False):
    return Packet(session_id=session, seq=seq, points=points, pen_up=pen_up)


class TestReassembly(unittest.TestCase):
    def test_in_order_two_strokes(self):
        packets = [
            pk("s1", 0, [(0, 0), (1, 0)]),
            pk("s1", 1, [(2, 0)], pen_up=True),
            pk("s1", 2, [(5, 5), (6, 6)], pen_up=True),
        ]
        result = reassemble(packets)
        self.assertTrue(result.complete, result.reason)
        self.assertEqual(result.session_id, "s1")
        self.assertEqual(
            result.strokes,
            (
                (Point(0, 0), Point(1, 0), Point(2, 0)),
                (Point(5, 5), Point(6, 6)),
            ),
        )

    def test_shuffled_and_retransmitted(self):
        # 乱序到达，seq=1 重送且载荷完全一致。
        packets = [
            pk("s", 2, [(9, 9)], pen_up=True),
            pk("s", 0, [(0, 0)]),
            pk("s", 1, [(1, 1)]),
            pk("s", 1, [(1, 1)]),  # 重传
            pk("s", 0, [(0, 0)]),  # 重传
        ]
        result = reassemble(packets)
        self.assertTrue(result.complete, result.reason)
        self.assertEqual(
            result.strokes,
            ((Point(0, 0), Point(1, 1), Point(9, 9)),),
        )

    def test_duplicate_seq_conflicting_points(self):
        packets = [
            pk("s", 0, [(0, 0)]),
            pk("s", 0, [(0, 0.5)]),  # 同序号异文
        ]
        result = reassemble(packets)
        self.assertFalse(result.complete)
        self.assertIn("重号异文", result.reason)

    def test_duplicate_seq_conflicting_pen_up(self):
        packets = [
            pk("s", 0, [(0, 0)], pen_up=True),
            pk("s", 0, [(0, 0)], pen_up=False),
        ]
        result = reassemble(packets)
        self.assertFalse(result.complete)
        self.assertIn("重号异文", result.reason)

    def test_missing_packet(self):
        packets = [
            pk("s", 0, [(0, 0)]),
            pk("s", 2, [(2, 2)], pen_up=True),  # 缺 seq=1
        ]
        result = reassemble(packets)
        self.assertFalse(result.complete)
        self.assertIn("缺包", result.reason)

    def test_non_contiguous_does_not_assume_zero_start(self):
        # 序号从 5 开始但内部连续，不应误报缺包。
        packets = [
            pk("s", 5, [(0, 0)]),
            pk("s", 6, [(1, 1)], pen_up=True),
        ]
        result = reassemble(packets)
        self.assertTrue(result.complete, result.reason)

    def test_mixed_sessions_rejected(self):
        packets = [
            pk("a", 0, [(0, 0)]),
            pk("b", 0, [(1, 1)]),
        ]
        result = reassemble(packets)
        self.assertFalse(result.complete)
        self.assertIn("多个会话", result.reason)

    def test_unterminated_last_stroke(self):
        packets = [
            pk("s", 0, [(0, 0)], pen_up=True),
            pk("s", 1, [(2, 2)]),  # 最后没有抬笔
        ]
        result = reassemble(packets)
        self.assertFalse(result.complete)
        self.assertIn("抬笔", result.reason)
        # 已闭合的第一笔仍然保留（strokes 是笔划元组的元组）。
        self.assertEqual(result.strokes, (((Point(0.0, 0.0)),),))

    def test_empty_pen_up_is_ignored(self):
        packets = [
            pk("s", 0, [], pen_up=True),  # 空抬笔不产生空笔
            pk("s", 1, [(1, 1)], pen_up=True),
        ]
        result = reassemble(packets)
        self.assertTrue(result.complete, result.reason)
        self.assertEqual(len(result.strokes), 1)

    def test_no_packets(self):
        self.assertFalse(reassemble([]).complete)

    def test_packet_accepts_point_objects_and_tuples(self):
        p = Packet("s", 0, [Point(1, 2), (3, 4)])
        self.assertEqual(p.points, (Point(1, 2), Point(3, 4)))

    def test_long_stroke_spans_many_shuffled_packets(self):
        # 一笔的点分散在 4 个包、乱序到达、夹有重传，抬笔只在最后一个包。
        ordered = [
            Packet("z", 10, [(3, 3)]),
            Packet("z", 11, [(4, 4)]),
            Packet("z", 12, [(5, 5)], pen_up=True),
        ]
        shuffled = [
            ordered[2],
            Packet("z", 9, [(2, 2)]),
            ordered[0],
            ordered[1],
            Packet("z", 9, [(2, 2)]),  # 重传
        ]
        result = reassemble(shuffled)
        self.assertTrue(result.complete, result.reason)
        self.assertEqual(len(result.strokes), 1)
        self.assertEqual(
            result.strokes[0],
            tuple(Point(v, v) for v in range(2, 6)),
        )

    def test_interleaved_pen_up_marks_stroke_boundaries(self):
        packets = [
            pk("s", 0, [(0, 0)]),
            pk("s", 1, [(1, 1)], pen_up=True),   # 第一笔结束
            pk("s", 2, [(2, 2)]),
            pk("s", 3, []),                       # 空包不影响
            pk("s", 4, [(4, 4)], pen_up=True),   # 第二笔结束
        ]
        result = reassemble(packets)
        self.assertTrue(result.complete, result.reason)
        self.assertEqual(
            result.strokes,
            (
                (Point(0, 0), Point(1, 1)),
                (Point(2, 2), Point(4, 4)),
            ),
        )


if __name__ == "__main__":
    unittest.main()
