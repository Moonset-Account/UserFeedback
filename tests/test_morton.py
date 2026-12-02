"""Morton 交错编码与四叉单元测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quadkey_planner.morton import (  # noqa: E402
    cell_at,
    child_cells,
    compact,
    decode,
    encode,
    spread,
)


class TestMorton(unittest.TestCase):
    def test_known_interleaving(self):
        # x=01, y=10 -> 高位到低位 x1,y1,x0,y0 = 0,1,1,0 = 0b0110 = 6
        self.assertEqual(encode(1, 2), 0b0110)
        self.assertEqual(decode(6), (1, 2))
        self.assertEqual(encode(0, 0), 0)
        self.assertEqual(encode(3, 3), 0b1111)
        # x=101, y=011 -> 1,0 0,1 1,1 = 100111 = 39
        self.assertEqual(encode(5, 3), 0b100111)
        self.assertEqual(decode(0b100111), (5, 3))

    def test_roundtrip_small(self):
        for bits in range(1, 7):
            n = 1 << bits
            for x in range(n):
                for y in range(n):
                    z = encode(x, y)
                    self.assertEqual(decode(z), (x, y))
                    self.assertLess(z, 1 << (2 * bits))

    def test_spread_compact_inverse(self):
        for v in range(1 << 12):
            self.assertEqual(compact(spread(v)), v)
        # y 通道在偶数位、x 通道在奇数位
        self.assertEqual(spread(1), 1)  # 位 0
        self.assertEqual(spread(2), 4)  # 位 2
        self.assertEqual((spread(1) << 1), 2)  # x 的位 0 到位 1

    def test_64bit_inputs(self):
        big_x = (1 << 64) - 1
        big_y = 0xAAAAAAAAAAAAAAAA
        z = encode(big_x, big_y)
        self.assertEqual(decode(z), (big_x, big_y))
        self.assertEqual(z.bit_length(), 128)

    def test_cell_ranges_partition_space(self):
        for bits in range(1, 6):
            root = cell_at(bits, 0, 0)
            self.assertEqual(root.span, 1 << (2 * bits))
            children = child_cells(bits, root)
            self.assertEqual(len(children), 4)
            # 子单元首尾相接、覆盖整个父单元
            self.assertEqual(children[0].lo, root.lo)
            self.assertEqual(children[-1].hi, root.hi)
            for a, b in zip(children, children[1:]):
                self.assertEqual(a.hi + 1, b.lo)
            for ch in children:
                self.assertEqual(ch.span, root.span // 4)

    def test_prefix_bit_length_even(self):
        # 完整四叉层前缀位长恒为偶数
        for bits in (3, 8, 16):
            for level in range(1, bits + 1):
                cell = cell_at(bits, level, (1 << (2 * level)) - 1)
                self.assertEqual(cell.span, 1 << (2 * (bits - level)))

    def test_invalid_cell(self):
        with self.assertRaises(ValueError):
            cell_at(2, 3, 0)
        with self.assertRaises(ValueError):
            cell_at(2, 1, 4)
        with self.assertRaises(ValueError):
            cell_at(2, 0, 1)


if __name__ == "__main__":
    unittest.main()
